"""热门视频爬虫：B站 /popular → MySQL bigsys.videos（幂等 upsert）。

用法：
    python -m crawler.popular_crawler            # 默认爬 5 页（250 条）
    python -m crawler.popular_crawler --pages 10 # 爬 10 页
    python -m crawler.popular_crawler --no-filter # 不过滤阈值
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

import pymysql

# 让脚本能直接 python -m crawler.xxx 运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from crawler.bilibili_session import BiliSession  # noqa: E402

log = logging.getLogger("crawler.popular")

# B 站搜索 API 在命中关键词上加 <em class="keyword">...</em> 标签;入库前剥掉
_EM_TAG_RE = re.compile(r"</?em[^>]*>", re.IGNORECASE)


def _strip_em_tags(text: str) -> str:
    """剥掉搜索 API 加的 <em class="keyword">...</em> 高亮标签,保留文本内容。"""
    if not text:
        return text
    return _EM_TAG_RE.sub("", text)


def _normalize_cover_url(url: str) -> str:
    """B 站搜索 API 当前返回的 pic 字段可能是协议相对 URL('//i1.hdslb.com/...')。
    直接存进数据库会导致下游 httpx(GET cover_url)抛 UnsupportedProtocol。
    统一补成 https://。空串 / 完整 URL 透传。

    Bug 修复 (Bug #2 — 2026-06-11):搜索爬取的视频前端封面空白,根因。
    """
    if not url:
        return url
    if url.startswith("//"):
        return "https:" + url
    return url


def fetch_page(sess: BiliSession, pn: int, ps: int = 50) -> list[dict]:
    """拉一页热门，返回原始 list。"""
    data = sess.get_json(
        config.BILIBILI_POPULAR_API,
        params={"ps": ps, "pn": pn, "platform": "pc"},
        signed=True,
    )
    return data.get("list", []) or []


def transform(raw: dict) -> dict | None:
    """B 站原始字段 → MySQL videos 表行;必填字段缺失返 None 表示跳过。

    必填字段(DDL:sql/01_mysql_create.sql:videos 表 NOT NULL 约束):
      - video_id  ←  B 站 aid,必须能转 int
      - bvid      ←  非空字符串(UNIQUE 约束)
      - title     ←  非空字符串(剥 <em> 后)

    可选字段(可为 None / 0):
      - author / category / cover_url / pub_date / duration
      - play_count / danmaku_count(默认 0)

    兼容两种 API 响应:
      - popular API: `stat.view` / `stat.danmaku` / `owner.name` / `tname`(顶层)
      - search API: `play` / `danmaku` / `author` / `typename`(顶层),无 stat/owner

    Returns:
        dict: 合法行,字段已规范化(cover_url 协议相对 URL 已补 https://)。
        None: 缺 video_id / bvid / title 之一(已 log warning,调用方应跳过不入库)。
    """
    # ---- 必填字段校验(Bug #3 修复:避免写入空 bvid/title 触发 UNIQUE 冲突或前端空白) ----
    try:
        video_id = int(raw["aid"])
    except (KeyError, TypeError, ValueError):
        log.warning("[transform] 跳过: 缺或非整 aid=%r bvid=%r",
                    raw.get("aid"), raw.get("bvid"))
        return None
    bvid = (raw.get("bvid") or "").strip()
    if not bvid:
        log.warning("[transform] 跳过 video_id=%s: bvid 为空", video_id)
        return None
    title = _strip_em_tags(raw.get("title") or "").strip()
    if not title:
        log.warning("[transform] 跳过 video_id=%s bvid=%s: title 为空",
                    video_id, bvid)
        return None

    # ---- 可选字段(两种 API 兼容) ----
    stat = raw.get("stat", {}) or {}
    owner = raw.get("owner", {}) or {}
    pubdate = raw.get("pubdate", 0)
    # category: popular 用 tname,search 用 typename
    cat_raw = (raw.get("tname") or raw.get("typename") or "").strip()
    tname = cat_raw[:64] or None
    # 播放数: popular 在 stat.view,search 在顶层 play
    play = int(stat.get("view") or raw.get("play") or 0)
    # 弹幕数: popular 在 stat.danmaku,search 在顶层 danmaku
    danmaku = int(stat.get("danmaku") or raw.get("danmaku") or 0)
    # UP 主名: popular 在 owner.name,search 在顶层 author
    author = (owner.get("name") or raw.get("author") or "")
    return {
        "video_id":      video_id,
        "bvid":          bvid,
        "title":         title[:255],
        "author":        _strip_em_tags(author)[:100],
        "category":      tname,
        "play_count":    play,
        "danmaku_count": danmaku,
        "pub_date":      datetime.fromtimestamp(pubdate).date() if pubdate else None,
        "cover_url":     _normalize_cover_url(raw.get("pic", "") or "")[:512],
        "duration":      _parse_duration(raw.get("duration", 0)),
    }


def _parse_duration(value) -> int:
    """B 站 duration 字段可能是 int(秒)或 "mm:ss" / "h:mm:ss" 字符串。

    全部归一为秒;解析失败返 0。
    """
    if isinstance(value, (int, float)):
        return int(value)
    if not value:
        return 0
    s = str(value).strip()
    # 纯数字
    if s.isdigit():
        return int(s)
    # "h:mm:ss" 或 "mm:ss"
    if ":" in s:
        try:
            parts = [int(p) for p in s.split(":")]
            if len(parts) == 3:
                return parts[0] * 3600 + parts[1] * 60 + parts[2]
            if len(parts) == 2:
                return parts[0] * 60 + parts[1]
        except (ValueError, TypeError):
            pass
    return 0


def filter_videos(videos: Iterable[dict],
                  min_play: int, min_danmaku: int) -> list[dict]:
    """过滤阈值：play_count & danmaku_count。"""
    out = []
    for v in videos:
        if v["play_count"] < min_play:
            continue
        if v["danmaku_count"] < min_danmaku:
            continue
        out.append(v)
    return out


def upsert_videos(rows: list[dict]) -> tuple[int, int]:
    """批量 upsert 到 MySQL videos，返回 (inserted_or_updated, total)。"""
    if not rows:
        return 0, 0
    sql = """
    INSERT INTO videos
        (video_id, bvid, title, author, category, play_count, danmaku_count,
         pub_date, cover_url, duration)
    VALUES
        (%(video_id)s, %(bvid)s, %(title)s, %(author)s, %(category)s,
         %(play_count)s, %(danmaku_count)s,
         %(pub_date)s, %(cover_url)s, %(duration)s)
    ON DUPLICATE KEY UPDATE
        bvid          = VALUES(bvid),
        title         = VALUES(title),
        author        = VALUES(author),
        category      = VALUES(category),
        play_count    = VALUES(play_count),
        danmaku_count = VALUES(danmaku_count),
        pub_date      = VALUES(pub_date),
        cover_url     = VALUES(cover_url),
        duration      = VALUES(duration)
    """
    conn = pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB, charset="utf8mb4", autocommit=False,
    )
    affected = 0
    try:
        with conn.cursor() as cur:
            cur.executemany(sql, rows)
            affected = cur.rowcount
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return affected, len(rows)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--pages", type=int, default=5, help="爬取的页数（每页 50 条）")
    p.add_argument("--ps", type=int, default=50, help="每页条数（<=50）")
    p.add_argument("--no-filter", action="store_true", help="不过滤 play/danmaku 阈值")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    raw_all: list[dict] = []
    with BiliSession(rps=2.0) as sess:
        for pn in range(1, args.pages + 1):
            try:
                page = fetch_page(sess, pn=pn, ps=args.ps)
                log.info("第 %d/%d 页拿到 %d 条", pn, args.pages, len(page))
                raw_all.extend(page)
            except Exception as e:
                log.error("第 %d 页失败: %s", pn, e)

    log.info("原始总数: %d", len(raw_all))
    # Bug #3 修复:transform() 必填字段缺失返 None,跳过不入库
    rows = []
    n_skipped = 0
    for r in raw_all:
        t = transform(r)
        if t is None:
            n_skipped += 1
        else:
            rows.append(t)
    if n_skipped:
        log.warning("[popular] %d 条记录因缺必填字段(aid/bvid/title)被跳过", n_skipped)
    if not args.no_filter:
        before = len(rows)
        rows = filter_videos(rows, config.MIN_PLAY_COUNT, config.MIN_DANMAKU_COUNT)
        log.info("过滤 (play>=%d & danmaku>=%d): %d → %d",
                 config.MIN_PLAY_COUNT, config.MIN_DANMAKU_COUNT, before, len(rows))

    if not rows:
        log.warning("无数据可写")
        return 0

    affected, total = upsert_videos(rows)
    log.info("MySQL upsert 完成: rows=%d, affected=%d (含 insert+update)",
             total, affected)

    # 抽样打印
    log.info("Top 5 by play_count:")
    for r in sorted(rows, key=lambda x: -x["play_count"])[:5]:
        log.info("  [%s] %s  play=%d danmaku=%d",
                 r["bvid"], r["title"][:40], r["play_count"], r["danmaku_count"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
