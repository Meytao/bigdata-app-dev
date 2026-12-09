"""端到端 pipeline：热门 / 关键词搜索 → MySQL → 弹幕 → Kafka，一条命令搞定。

用法：
    python -m crawler.pipeline --pages 10 --limit 20 --workers 5
    python -m crawler.pipeline --keyword "深度学习" --max-results 10 --limit 10 --workers 5
    python -m crawler.pipeline --keyword "深度学习" --emit-result /tmp/result.json
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crawler.popular_crawler import (  # noqa: E402
    fetch_page, transform, filter_videos, upsert_videos,
)
from crawler.danmaku_crawler import (  # noqa: E402
    fetch_videos, process_video, make_producer,
)
from crawler.bilibili_session import BiliSession  # noqa: E402
import config  # noqa: E402

log = logging.getLogger("crawler.pipeline")


# ---------- 关键词搜索 ----------
def search_videos(sess: BiliSession, keyword: str,
                  max_results: int = 20) -> list[dict]:
    """B 站关键词搜索视频，返回原始 list（格式兼容 popular API）。

    调 /x/web-interface/search/type?search_type=video&keyword=XXX。
    需 WBI 签名；自动翻页直到拿够 max_results 或无更多结果。
    """
    all_videos: list[dict] = []
    page_size = 42  # B 站搜索单页上限
    max_pages = (max_results + page_size - 1) // page_size

    for pn in range(1, max_pages + 1):
        try:
            data = sess.get_json(
                config.BILIBILI_SEARCH_API,
                params={
                    "search_type": "video",
                    "keyword": keyword,
                    "page": pn,
                },
                signed=True,
                timeout=15.0,
            )
        except Exception as e:
            log.error("[search] 第 %d 页失败: %s", pn, e)
            break

        # 响应结构: data.result[] 每个元素 ≈ popular API 的 item
        results = data.get("result") or []
        if not results:
            log.info("[search] 第 %d 页无结果，停止翻页", pn)
            break

        log.info("[search] 第 %d 页拿到 %d 条", pn, len(results))
        all_videos.extend(results)

        if len(all_videos) >= max_results:
            break

    log.info("[search] 共 %d 条搜索结果（关键词=%s）", len(all_videos), keyword)
    return all_videos[:max_results]


def run_search(args) -> list[dict]:
    """阶段 0：关键词搜索 → 写 MySQL。返回通过阈值过滤的视频列表。

    B 站搜索 API 风控较严,降速到 0.3 rps;412 触发 5s/15s/60s 退避。
    """
    raw_all: list[dict] = []
    try:
        # 搜索 API 比 popular 严,降到 0.3 rps
        with BiliSession(rps=0.3) as sess:
            raw_all = search_videos(sess, args.keyword, max_results=args.max_results)
    except RuntimeError as e:
        msg = str(e)
        if "DOCTYPE" in msg or "非 JSON" in msg:
            log.error(
                "[search] 搜索接口被 B 站风控拦截(返回 HTML 而非 JSON)。\n"
                "        可能原因:cookie 限流 / SESSDATA 失效 / IP 风控。\n"
                "        建议:1) 等待 5-10 分钟重试  2) 换 SESSDATA  3) 换网络 IP"
            )
        raise

    if not raw_all:
        log.warning("[search] 关键词 '%s' 无搜索结果", args.keyword)
        return []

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
        log.warning("[search] %d 条记录因缺必填字段(aid/bvid/title)被跳过", n_skipped)
    if not args.no_filter:
        rows = filter_videos(rows, config.MIN_PLAY_COUNT, config.MIN_DANMAKU_COUNT)
    log.info("[search] 过阈值后 %d 条", len(rows))

    if rows:
        affected, _ = upsert_videos(rows)
        log.info("[search] MySQL upsert: %d", affected)
    return rows


def run_popular(args) -> list[dict]:
    """阶段 1：爬热门 + 写 MySQL。返回通过阈值过滤的视频列表。"""
    raw_all: list[dict] = []
    with BiliSession(rps=2.0) as sess:
        for pn in range(1, args.pages + 1):
            try:
                page = fetch_page(sess, pn=pn, ps=50)
                log.info("[popular] 第 %d/%d 页 %d 条", pn, args.pages, len(page))
                raw_all.extend(page)
            except Exception as e:
                log.error("[popular] 第 %d 页失败: %s", pn, e)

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
        rows = filter_videos(rows, config.MIN_PLAY_COUNT, config.MIN_DANMAKU_COUNT)
    log.info("[popular] 过阈值后 %d 条", len(rows))

    if rows:
        affected, _ = upsert_videos(rows)
        log.info("[popular] MySQL upsert: %d", affected)
    return rows


def run_danmaku(limit: int, bvid: str | None, workers: int,
                video_ids: list[int] | None = None) -> dict:
    """阶段 2：从 MySQL 取视频 → 拉弹幕 → 入 Kafka。

    若传入 video_ids,只爬这些视频(关键词搜索场景);否则按 fetch_videos 默认逻辑。

    返回 {"n_ok": int, "n_total_dm": int, "video_ids": list[int]}。
    """
    videos = fetch_videos(limit=limit, bvid=bvid, video_ids=video_ids)
    if not videos:
        log.warning("[danmaku] 无视频可爬")
        return {"n_ok": 0, "n_total_dm": 0, "video_ids": []}

    crawled_video_ids = [v["video_id"] for v in videos]
    producer = make_producer()
    n_ok, n_total_dm = 0, 0
    try:
        with BiliSession(rps=2.0) as sess:
            from concurrent.futures import ThreadPoolExecutor, as_completed
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(process_video, sess, producer, v): v
                           for v in videos}
                for fut in as_completed(futures):
                    res = fut.result()
                    if res["ok"]:
                        n_ok += 1
                        n_total_dm += res["n"]
        producer.flush()
    finally:
        producer.close()
    log.info("[danmaku] 完成: %d/%d 视频, %d 条弹幕", n_ok, len(videos), n_total_dm)
    return {"n_ok": n_ok, "n_total_dm": n_total_dm, "video_ids": crawled_video_ids}


def _emit_result_file(path: str, keyword: str | None, video_ids: list[int],
                      n_videos: int, n_danmaku: int) -> None:
    """把本次任务结果写入 JSON 文件，供 task_manager 读取。"""
    result = {
        "keyword": keyword,
        "video_ids": video_ids,
        "n_videos": n_videos,
        "n_danmaku": n_danmaku,
    }
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        log.info("[emit-result] 写入 %s: %d 视频, %d 弹幕",
                 path, n_videos, n_danmaku)
    except Exception as e:
        log.error("[emit-result] 写文件失败: %s", e)


def main() -> int:
    p = argparse.ArgumentParser(description="B站弹幕 pipeline")
    p.add_argument("--pages", type=int, default=10, help="热门页数 (1页=50候选)")
    p.add_argument("--limit", type=int, default=20, help="弹幕爬前 N 个视频")
    p.add_argument("--workers", type=int, default=5, help="弹幕并发数")
    p.add_argument("--bvid", type=str, default=None, help="指定单个 bvid")
    p.add_argument("--no-filter", action="store_true", help="不按阈值过滤")
    p.add_argument("--skip-popular", action="store_true", help="跳过阶段 1")
    p.add_argument("--skip-danmaku", action="store_true", help="跳过阶段 2")
    p.add_argument("--keyword", "-k", type=str, default=None,
                   help="关键词搜索模式（替代热门爬取）")
    p.add_argument("--max-results", type=int, default=10,
                   help="关键词搜索最多返回视频数")
    p.add_argument("--emit-result", type=str, default=None,
                   help="任务结束时将结果写入此 JSON 文件路径（供 task_manager 读取）")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    t0 = time.time()
    search_rows: list[dict] = []
    danmaku_result: dict | None = None

    if not args.skip_popular:
        log.info("=" * 50)
        if args.keyword:
            log.info("阶段 0: 关键词搜索 → MySQL")
            log.info("=" * 50)
            search_rows = run_search(args)
            if not search_rows:
                log.warning("关键词搜索无结果，跳过弹幕爬取")
                if args.emit_result:
                    _emit_result_file(args.emit_result, args.keyword, [], 0, 0)
                return 1
        else:
            log.info("阶段 1: 热门视频 → MySQL")
            log.info("=" * 50)
            run_popular(args)

    if not args.skip_danmaku:
        log.info("=" * 50)
        log.info("阶段 2: 弹幕 → Kafka")
        log.info("=" * 50)
        # 若是关键词搜索路径,只爬本次搜索拿到的视频(不要混入历史 top 弹幕视频)
        search_video_ids: list[int] | None = None
        if args.keyword and search_rows:
            search_video_ids = [int(r["video_id"]) for r in search_rows]
        danmaku_result = run_danmaku(limit=args.limit, bvid=args.bvid,
                                     workers=args.workers,
                                     video_ids=search_video_ids)

    # 写结果文件（供 task_manager 读取真实 video_ids 和 danmaku_total）
    if args.emit_result:
        if args.keyword and search_rows:
            video_ids = [int(r["video_id"]) for r in search_rows]
        elif danmaku_result:
            video_ids = danmaku_result.get("video_ids", [])
        else:
            video_ids = []
        n_danmaku = danmaku_result.get("n_total_dm", 0) if danmaku_result else 0
        _emit_result_file(args.emit_result, args.keyword, video_ids,
                          len(video_ids), n_danmaku)

    log.info("总耗时: %.1fs", time.time() - t0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
