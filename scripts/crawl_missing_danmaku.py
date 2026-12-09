"""对 PG 中没有 word_freq 数据的视频补爬弹幕到 Kafka。

复用 crawler.danmaku_crawler 的内部函数,只把要爬的 video 集合换成
"MySQL.videos 减去 PG.word_freq distinct video_id" 的差集。

用法:
    python scripts/crawl_missing_danmaku.py             # 默认 workers=3
    python scripts/crawl_missing_danmaku.py --workers 5
    python scripts/crawl_missing_danmaku.py --dry-run   # 只列出,不爬
"""
from __future__ import annotations

import argparse
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import psycopg2
import pymysql

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from crawler.bilibili_session import BiliSession  # noqa: E402
from crawler.danmaku_crawler import make_producer, process_video  # noqa: E402

log = logging.getLogger("crawl_missing")


def missing_video_ids() -> set[int]:
    pc = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                          user=config.PG_USER, password=config.PG_PASSWORD,
                          dbname=config.PG_DB)
    with pc.cursor() as cur:
        cur.execute("SELECT DISTINCT video_id FROM word_freq")
        done = {r[0] for r in cur.fetchall()}
    pc.close()

    mc = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT,
                         user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
                         database=config.MYSQL_DB, charset="utf8mb4")
    with mc.cursor() as cur:
        cur.execute("SELECT video_id FROM videos")
        all_ids = {r[0] for r in cur.fetchall()}
    mc.close()

    return all_ids - done


def fetch_videos_by_ids(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    placeholders = ",".join(["%s"] * len(ids))
    mc = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT,
                         user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
                         database=config.MYSQL_DB, charset="utf8mb4")
    try:
        with mc.cursor(pymysql.cursors.DictCursor) as cur:
            cur.execute(
                f"SELECT video_id, bvid, title FROM videos "
                f"WHERE video_id IN ({placeholders}) AND danmaku_count > 0 "
                f"ORDER BY danmaku_count DESC",
                tuple(ids),
            )
            return cur.fetchall()
    finally:
        mc.close()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--workers", type=int, default=3, help="并发视频数(<=5)")
    p.add_argument("--flush-every", type=int, default=5)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    miss = missing_video_ids()
    log.info("缺词频的视频 video_id 数量: %d", len(miss))
    videos = fetch_videos_by_ids(list(miss))
    log.info("MySQL 中可爬(danmaku_count>0)的: %d", len(videos))

    if args.dry_run:
        for v in videos:
            log.info("  [DRY] vid=%s bvid=%s title=%s",
                     v["video_id"], v["bvid"], v["title"][:30])
        return 0

    if not videos:
        log.info("无视频需要爬。")
        return 0

    producer = make_producer()
    n_ok, n_total = 0, 0
    try:
        with BiliSession(rps=2.0) as sess:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futs = {pool.submit(process_video, sess, producer, v): v
                        for v in videos}
                done_count = 0
                for fut in as_completed(futs):
                    res = fut.result()
                    done_count += 1
                    if res["ok"]:
                        n_ok += 1
                        n_total += res["n"]
                    if done_count % args.flush_every == 0:
                        producer.flush()
                        log.info("进度: %d/%d, 累计弹幕=%d",
                                 done_count, len(videos), n_total)
        producer.flush()
    finally:
        producer.close()

    log.info("完成: 成功 %d/%d 视频, %d 条弹幕入 Kafka",
             n_ok, len(videos), n_total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
