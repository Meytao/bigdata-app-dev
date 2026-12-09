"""弹幕爬虫：MySQL videos → B站 XML → Kafka raw_danmaku。

流程：
  1. 从 MySQL videos 拉取 N 个视频
  2. 每个视频调 /x/web-interface/view?bvid=X 拿 cid
  3. 拉 comment.bilibili.com/{cid}.xml 解析
  4. 每条弹幕作为 JSON 发到 Kafka topic raw_danmaku

用法：
    python -m crawler.danmaku_crawler            # 默认前 20 个视频
    python -m crawler.danmaku_crawler --limit 50 # 前 50 个
    python -m crawler.danmaku_crawler --bvid BV1xxx  # 指定单个视频
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Iterator

import pymysql
from kafka import KafkaProducer
from kafka.errors import KafkaError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from crawler.bilibili_session import BiliSession  # noqa: E402

log = logging.getLogger("crawler.danmaku")


# ---------- MySQL ----------
def fetch_videos(limit: int = 20, bvid: str | None = None,
                 video_ids: list[int] | None = None) -> list[dict]:
    """从 videos 拉取要爬的视频列表。

    优先级:
        1. bvid 指定 → 精确匹配
        2. video_ids 列表 → 按 IN 过滤(用于「搜索-再-爬」场景,只爬本次新增的)
        3. 默认 → 按 danmaku_count DESC top limit(用于「popular-再-爬」场景)
    """
    conn = pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB, charset="utf8mb4",
    )
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            if bvid:
                cur.execute(
                    "SELECT video_id, bvid, title FROM videos WHERE bvid=%s", (bvid,)
                )
            elif video_ids:
                # 关键词搜索路径:只爬本次新增的视频(防止与历史 top 弹幕视频混淆)
                placeholders = ",".join(["%s"] * len(video_ids))
                cur.execute(
                    f"SELECT video_id, bvid, title FROM videos "
                    f"WHERE video_id IN ({placeholders})",
                    tuple(video_ids),
                )
            else:
                cur.execute(
                    "SELECT video_id, bvid, title FROM videos "
                    "WHERE danmaku_count > 0 ORDER BY danmaku_count DESC LIMIT %s",
                    (limit,),
                )
            return cur.fetchall()
    finally:
        conn.close()


# ---------- B 站 API ----------
def get_cid(sess: BiliSession, bvid: str) -> tuple[int, int, str]:
    """/x/web-interface/view → (aid, cid, title)。"""
    data = sess.get_json(config.BILIBILI_VIEW_API, params={"bvid": bvid})
    return int(data["aid"]), int(data["cid"]), data.get("title", "")


def fetch_danmaku_xml(sess: BiliSession, cid: int) -> list[dict]:
    """comment.bilibili.com/{cid}.xml → 解析为 list[dict]。"""
    url = config.BILIBILI_DANMAKU_XML.format(cid=cid)
    resp = sess.get(url, signed=False, timeout=15)
    resp.encoding = "utf-8"
    return parse_danmaku_xml(resp.content)


def parse_danmaku_xml(content: bytes) -> list[dict]:
    """解析 B 站弹幕 XML。d/@p 形如 'time,type,size,color,date,pool,user,id'。"""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as e:
        log.warning("XML 解析失败: %s", e)
        return []
    out: list[dict] = []
    for d in root.findall(".//d"):
        text = (d.text or "").strip()
        if not text:
            continue
        p = (d.get("p", "") or "").split(",")
        try:
            progress = float(p[0]) if p else 0.0      # 视频内秒数
            mode = int(p[1]) if len(p) > 1 else 1
            font_size = int(p[2]) if len(p) > 2 else 25
            color_int = int(p[3]) if len(p) > 3 else 0xFFFFFF
            send_time = int(p[4]) if len(p) > 4 else 0
            pool = int(p[5]) if len(p) > 5 else 0
            user_hash = p[6] if len(p) > 6 else ""
            dmid = p[7] if len(p) > 7 else "0"
        except (ValueError, IndexError):
            continue
        r = color_int & 0xFF
        g = (color_int >> 8) & 0xFF
        b = (color_int >> 16) & 0xFF
        out.append({
            "dmid": dmid,
            "content": text,
            "video_ts": progress,        # 视频内时间（秒）
            "type": mode,                # 1 滚动 4 底部 5 顶部 7 高级
            "font_size": font_size,
            "color_hex": f"#{r:02x}{g:02x}{b:02x}",
            "send_time": send_time,      # unix 时间戳
            "pool": pool,
            "user_hash": user_hash,
        })
    return out


# ---------- Kafka ----------
def make_producer() -> KafkaProducer:
    return KafkaProducer(
        bootstrap_servers=config.KAFKA_BOOTSTRAP,
        value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
        key_serializer=lambda k: str(k).encode("utf-8") if k is not None else None,
        acks="all",
        linger_ms=50,
        retries=3,
        max_in_flight_requests_per_connection=1,  # 严格保序
    )


def produce_one(producer: KafkaProducer, video_id: int, danmaku: dict) -> None:
    msg = {"video_id": video_id, **danmaku, "ingest_ts": int(time.time() * 1000)}
    future = producer.send(
        config.KAFKA_TOPIC_RAW_DANMAKU,
        key=video_id,
        value=msg,
    )
    # 不每条都等；让 linger 缓冲，但失败时记录
    future.add_errback(lambda exc: log.error("Kafka 发送失败: %s msg=%s", exc, msg))


# ---------- 单视频全流程 ----------
def process_video(sess: BiliSession, producer: KafkaProducer, video: dict) -> dict:
    """一个视频：拿 cid → 拉 XML → 入 Kafka，返回统计。"""
    bvid = video["bvid"]
    video_id = video["video_id"]
    try:
        aid, cid, title = get_cid(sess, bvid)
        log.info("[%s] cid=%d aid=%d title=%s", bvid, cid, aid, title[:30])
    except Exception as e:
        log.error("[%s] 拿 cid 失败: %s", bvid, e)
        return {"bvid": bvid, "ok": False, "err": f"cid: {e}", "n": 0}

    try:
        danmaku_list = fetch_danmaku_xml(sess, cid)
    except Exception as e:
        log.error("[%s] 拉 XML 失败: %s", bvid, e)
        return {"bvid": bvid, "ok": False, "err": f"xml: {e}", "n": 0}

    for d in danmaku_list:
        produce_one(producer, video_id, d)

    log.info("[%s] 入队 %d 条弹幕", bvid, len(danmaku_list))
    return {"bvid": bvid, "ok": True, "n": len(danmaku_list)}


# ---------- main ----------
def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int, default=20, help="爬前 N 个视频")
    p.add_argument("--bvid", type=str, default=None, help="指定单个 bvid")
    p.add_argument("--workers", type=int, default=3, help="并发视频数（<=5）")
    p.add_argument("--flush-every", type=int, default=5, help="每 N 个视频 flush 一次")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    videos = fetch_videos(limit=args.limit, bvid=args.bvid)
    log.info("待爬视频: %d 个", len(videos))
    if not videos:
        return 0

    producer = make_producer()
    n_ok, n_total_dm = 0, 0
    try:
        with BiliSession(rps=2.0) as sess:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = {
                    pool.submit(process_video, sess, producer, v): v
                    for v in videos
                }
                done_count = 0
                for fut in as_completed(futures):
                    res = fut.result()
                    done_count += 1
                    if res["ok"]:
                        n_ok += 1
                        n_total_dm += res["n"]
                    if done_count % args.flush_every == 0:
                        producer.flush()
                        log.info("进度: %d/%d, 累计弹幕=%d", done_count, len(videos), n_total_dm)
        producer.flush()
    finally:
        producer.close()

    log.info("完成: 成功 %d/%d 个视频, 共 %d 条弹幕",
             n_ok, len(videos), n_total_dm)
    return 0


if __name__ == "__main__":
    sys.exit(main())
