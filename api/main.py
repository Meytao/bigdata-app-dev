"""FastAPI 后端：B 站弹幕分析系统 REST API。

端点（按任务书 §5.6 + Phase 7 知识图谱）：
    GET  /api/videos                      视频列表（分页、按弹幕量倒序）
    GET  /api/danmaku_stats/{video_id}    单视频词频 + 词云 + 汇总
    GET  /api/topics/{video_id}           主题词（video_id=0 取全局）
    GET  /api/trend                       趋势时序（支持多视频对比）
    GET  /api/cover/{video_id}            视频封面代理（B 站 CDN 拒外站 referer）
    --- Phase 7: 知识图谱 + 情感 + 实体 ---
    GET  /api/videos/{video_id}/sentiment                  单视频情感分布
    GET  /api/knowledge_graph/search?q=&limit=             全文索引查节点+1跳邻域
    GET  /api/knowledge_graph/expand?id=&depth=            指定节点 N 跳邻域
    GET  /api/knowledge_graph/full?max_nodes=              按度数降序 Top N 节点
    GET  /api/entities/top?limit=&type=                    高频实体

启动：
    conda activate bigsys
    uvicorn api.main:app --reload --port 8000
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from api.cache import cache_get_or_set  # noqa: E402
from api.db import mysql_cursor, pg_cursor  # noqa: E402
from api.neo4j_client import run_cypher  # noqa: E402
from api.schemas import (  # noqa: E402
    ActiveSearchResponse, CancelSearchResponse, CategoryInfo, CategoryList,
    DanmakuStats, EntityTop, EntityTopList, KGEdge, KGNode, KGSubgraph,
    SearchCrawlRequest, SearchCrawlResponse, SearchResultsResponse,
    SearchStatusResponse, SentimentDist, Topic, TopicList, TrendPoint,
    TrendResponse, TrendSeries, Video, VideoKeyword, VideoKeywordList,
    VideoList, WordCloudEntry, WordFreqEntry,
)
from api.task_manager import (  # noqa: E402
    cancel_task, create_task, get_active_task, get_queued_tasks, get_task,
    list_tasks,
)

log = logging.getLogger("api.main")

# ---------- 封面代理缓存 ----------
# B 站 CDN (hdslb.com) 拒绝外站 referer 403；这里后端带 bilibili.com referer 抓图缓存。
# 简单 LRU 内存缓存：{(video_id, etag): (bytes, content_type, ts)}；上限 ~200 张。
_COVER_CACHE: dict[int, tuple[bytes, str, float]] = {}
_COVER_CACHE_TTL = 3600           # 1h
_COVER_CACHE_MAX = 200
_BILI_REFERER = "https://www.bilibili.com"

app = FastAPI(
    title="B 站弹幕分析 API",
    description="为前端 Vue3 提供视频元数据、词频、词云、主题、趋势数据。",
    version="1.0.0",
)

# CORS：开发期允许 Vite (5173) / 任意端口
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# ---------- / ----------
@app.get("/")
def root():
    return {
        "name": "B 站弹幕分析 API",
        "endpoints": [
            "/api/videos",
            "/api/danmaku_stats/{video_id}",
            "/api/topics/{video_id}",
            "/api/trend",
            "/api/categories",
            "/api/categories/{name}/videos",
            "/api/categories/{name}/trend",
            "/api/videos/{video_id}/keywords",
            # Phase 7: 知识图谱 + 情感 + 实体
            "/api/videos/{video_id}/sentiment",
            "/api/knowledge_graph/search",
            "/api/knowledge_graph/expand",
            "/api/knowledge_graph/full",
            "/api/entities/top",
            # 关键词搜索爬取（新增）
            "/api/search/crawl (POST)",
            "/api/search/status/{task_id}",
            "/api/search/results/{task_id}",
        ],
        "docs": "/docs",
    }


# ---------- /api/videos ----------
@app.get("/api/videos", response_model=VideoList)
def list_videos(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    sort: str = Query("danmaku_count", pattern="^(danmaku_count|play_count|pub_date)$"),
    category: str | None = Query(None, description="按分类过滤（仅看有 category 的）"),
):
    """视频列表，默认按弹幕量倒序。只返回有 category 的视频(走完整 NLP 流水线)。"""
    allowed = {"danmaku_count", "play_count", "pub_date"}
    if sort not in allowed:
        raise HTTPException(400, f"sort 必须是 {allowed}")

    where = "category IS NOT NULL AND category <> ''"
    params: list = []
    if category is not None:
        where += " AND category = %s"
        params.append(category)

    with mysql_cursor() as cur:
        cur.execute(f"SELECT COUNT(*) AS n FROM videos WHERE {where}", params)
        total = cur.fetchone()["n"]
        cur.execute(
            f"""SELECT video_id, bvid, title, author, play_count,
                       danmaku_count, pub_date, cover_url, duration, category
                FROM videos
                WHERE {where}
                ORDER BY {sort} DESC
                LIMIT %s OFFSET %s""",
            (*params, limit, offset),
        )
        rows = cur.fetchall()
    items = [_mysql_video_to_model(r) for r in rows]
    return VideoList(items=items, total=total, limit=limit, offset=offset)


def _mysql_video_to_model(r: dict) -> Video:
    """把 MySQL 行 dict 转 Video；date 序列化为 str。"""
    pub = r.get("pub_date")
    return Video(
        video_id=int(r["video_id"]),
        bvid=r["bvid"],
        title=r["title"],
        author=r.get("author"),
        category=r.get("category"),
        play_count=int(r.get("play_count") or 0),
        danmaku_count=int(r.get("danmaku_count") or 0),
        pub_date=str(pub) if pub else None,
        cover_url=r.get("cover_url"),
        duration=int(r.get("duration") or 0),
    )


# ---------- /api/danmaku_stats/{video_id} ----------
@app.get("/api/danmaku_stats/{video_id}", response_model=DanmakuStats)
def danmaku_stats(
    video_id: int,
    top_n: int = Query(20, ge=1, le=200, description="词频返回前 N 个"),
):
    """单视频的词频 TopN + 词云 + 汇总。"""
    # 校验 video 是否存在
    with mysql_cursor() as cur:
        cur.execute("SELECT title FROM videos WHERE video_id=%s", (video_id,))
        v = cur.fetchone()
    if not v:
        raise HTTPException(404, f"video_id={video_id} 不存在")

    with pg_cursor() as cur:
        # TopN 词频
        cur.execute(
            """SELECT word, freq FROM word_freq
               WHERE video_id=%s ORDER BY freq DESC LIMIT %s""",
            (video_id, top_n),
        )
        wf = [WordFreqEntry(word=r["word"], freq=int(r["freq"])) for r in cur.fetchall()]

        # 词云
        cur.execute("SELECT data FROM wordcloud_data WHERE video_id=%s", (video_id,))
        wc_row = cur.fetchone()
        if wc_row and wc_row["data"]:
            wc_data = wc_row["data"]
            # psycopg2 自动把 JSONB 转 dict；如转成字符串则 json.loads
            if isinstance(wc_data, str):
                wc_data = json.loads(wc_data)
            wc = [WordCloudEntry(name=it["name"], value=int(it["value"])) for it in wc_data]
        else:
            wc = []

        # 汇总
        cur.execute(
            """SELECT COALESCE(SUM(freq), 0) AS total_tokens,
                       COUNT(*) AS unique_words
               FROM word_freq WHERE video_id=%s""",
            (video_id,),
        )
        summary_row = cur.fetchone() or {}
        cur.execute(
            "SELECT COALESCE(SUM(cnt), 0) AS total_danmaku FROM danmaku_trend WHERE video_id=%s",
            (video_id,),
        )
        summary_row["total_danmaku"] = int((cur.fetchone() or {}).get("total_danmaku") or 0)

    return DanmakuStats(
        video_id=video_id,
        summary={
            "title": v["title"],
            "total_danmaku": int(summary_row.get("total_danmaku") or 0),
            "unique_words": int(summary_row.get("unique_words") or 0),
            "total_tokens": int(summary_row.get("total_tokens") or 0),
        },
        word_freq=wf,
        wordcloud=wc,
    )


# ---------- /api/topics/{video_id} ----------
@app.get("/api/topics/{video_id}", response_model=TopicList)
def topics(
    video_id: int,
    scope: str = Query("auto", pattern="^(auto|global|category|video)$"),
    category: str | None = Query(None, description="scope=category 时指定分类名"),
):
    """主题词。

    优先级: video(此视频的弹幕) > category(同分类所有视频) > global(全部)

    scope=auto（默认）: 先试 video, 缺则 category, 缺则 global
    scope=video       : 只取本视频 LDA 主题
    scope=category    : 取 category 参数(可省,按 video_id 反查 MySQL)对应的分类主题
    scope=global      : 取全局 LDA 主题
    video_id=0        : 强制 global
    """
    # 反查 category(如果未显式传)
    if video_id != 0 and category is None and scope in ("auto", "category", "video"):
        with mysql_cursor() as mcur:
            mcur.execute("SELECT category FROM videos WHERE video_id=%s",
                         (video_id,))
            row = mcur.fetchone()
        if row and row.get("category"):
            category = row["category"]

    with pg_cursor() as cur:
        # 显式 scope: 直查
        if scope == "video":
            cur.execute(
                """SELECT topic_id, words, weights, scope, category
                   FROM topic_words
                   WHERE scope='video' AND video_id=%s
                   ORDER BY topic_id""",
                (video_id,),
            )
            rows = cur.fetchall()
        elif scope == "category":
            cur.execute(
                """SELECT topic_id, words, weights, scope, category
                   FROM topic_words
                   WHERE scope='category' AND category=%s
                   ORDER BY topic_id""",
                (category,),
            )
            rows = cur.fetchall()
        elif scope == "global" or video_id == 0:
            cur.execute(
                """SELECT topic_id, words, weights, scope, category
                   FROM topic_words WHERE scope='global' ORDER BY topic_id"""
            )
            rows = cur.fetchall()
        else:
            # auto: video > category > global
            cur.execute(
                """SELECT topic_id, words, weights, scope, category
                   FROM topic_words
                   WHERE scope='video' AND video_id=%s
                   ORDER BY topic_id""",
                (video_id,),
            )
            rows = cur.fetchall()
            if not rows and category:
                cur.execute(
                    """SELECT topic_id, words, weights, scope, category
                       FROM topic_words
                       WHERE scope='category' AND category=%s
                       ORDER BY topic_id""",
                    (category,),
                )
                rows = cur.fetchall()
            if not rows:
                cur.execute(
                    """SELECT topic_id, words, weights, scope, category
                       FROM topic_words WHERE scope='global' ORDER BY topic_id"""
                )
                rows = cur.fetchall()
    topics_list = [
        Topic(
            topic_id=int(r["topic_id"]),
            words=list(r["words"]),
            weights=[float(w) for w in r["weights"]],
            scope=r.get("scope"),
            category=r.get("category"),
        )
        for r in rows
    ]
    return TopicList(video_id=video_id, topics=topics_list)


# ---------- /api/trend ----------
@app.get("/api/trend", response_model=TrendResponse)
def trend(
    video_ids: str = Query(..., description="逗号分隔，如 1,2,3"),
    granularity: str = Query("hour", pattern="^(hour|day)$"),
):
    """多视频弹幕量时序对比。"""
    try:
        ids = [int(x) for x in video_ids.split(",") if x.strip()]
    except ValueError:
        raise HTTPException(400, "video_ids 必须是逗号分隔的整数")
    if not ids or len(ids) > 20:
        raise HTTPException(400, "video_ids 数量必须在 1~20 之间")

    # 用 ANY(%s) 走 PG 数组
    with pg_cursor() as cur:
        cur.execute(
            """SELECT video_id, bucket_ts, cnt FROM danmaku_trend
               WHERE video_id = ANY(%s)
               ORDER BY video_id, bucket_ts""",
            (ids,),
        )
        rows = cur.fetchall()

    by_vid: dict[int, list[TrendPoint]] = {vid: [] for vid in ids}
    for r in rows:
        vid = int(r["video_id"])
        by_vid.setdefault(vid, []).append(
            TrendPoint(ts=r["bucket_ts"].isoformat(), cnt=int(r["cnt"]))
        )

    series = [TrendSeries(video_id=vid, points=pts) for vid, pts in by_vid.items()]
    return TrendResponse(granularity=granularity, series=series)


# ---------- /api/health ----------
@app.get("/api/health")
def health():
    """端点连通性自检。"""
    out = {"api": "ok", "mysql": False, "pg": False}
    try:
        with mysql_cursor() as cur:
            cur.execute("SELECT 1")
            out["mysql"] = cur.fetchone() is not None
    except Exception as e:
        out["mysql"] = False
        out["mysql_err"] = str(e)
    try:
        with pg_cursor() as cur:
            cur.execute("SELECT 1")
            out["pg"] = cur.fetchone() is not None
    except Exception as e:
        out["pg"] = False
        out["pg_err"] = str(e)
    return out


# ---------- /api/categories ----------
@app.get("/api/categories", response_model=CategoryList)
def list_categories():
    """按 MySQL videos.category 分组聚合。"""
    with mysql_cursor() as cur:
        cur.execute("""
            SELECT category, COUNT(*) AS video_count,
                   SUM(danmaku_count) AS total_danmaku,
                   AVG(danmaku_count) AS avg_danmaku
            FROM videos
            WHERE category IS NOT NULL AND category <> ''
            GROUP BY category
            ORDER BY total_danmaku DESC
        """)
        rows = cur.fetchall()
    items: list[CategoryInfo] = []
    for r in rows:
        with mysql_cursor() as cur:
            cur.execute(
                """SELECT video_id, title FROM videos
                   WHERE category=%s ORDER BY danmaku_count DESC LIMIT 1""",
                (r["category"],),
            )
            top = cur.fetchone()
        items.append(CategoryInfo(
            category=r["category"],
            video_count=int(r["video_count"]),
            total_danmaku=int(r["total_danmaku"] or 0),
            avg_danmaku=float(r["avg_danmaku"] or 0),
            top_video_id=int(top["video_id"]) if top else None,
            top_video_title=top["title"] if top else None,
        ))
    return CategoryList(items=items, total=len(items))


# ---------- /api/categories/{name}/videos ----------
@app.get("/api/categories/{name}/videos", response_model=VideoList)
def category_videos(
    name: str,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    """该分类下的视频列表(按弹幕量倒序)。"""
    with mysql_cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM videos WHERE category=%s", (name,)
        )
        total = cur.fetchone()["n"]
        cur.execute(
            """SELECT video_id, bvid, title, author, category, play_count,
                      danmaku_count, pub_date, cover_url, duration
               FROM videos WHERE category=%s
               ORDER BY danmaku_count DESC LIMIT %s OFFSET %s""",
            (name, limit, offset),
        )
        rows = cur.fetchall()
    items = [_mysql_video_to_model(r) for r in rows]
    return VideoList(items=items, total=total, limit=limit, offset=offset)


# ---------- /api/categories/{name}/trend ----------
@app.get("/api/categories/{name}/trend", response_model=TrendResponse)
def category_trend(
    name: str,
    granularity: str = Query("hour", pattern="^(hour|day)$"),
):
    """该分类下所有视频的弹幕量时序(每 video 一条 series)。

    完全复用 /api/trend 的 TrendResponse schema,前端 TrendChart 零改动。
    """
    with mysql_cursor() as cur:
        cur.execute(
            "SELECT video_id FROM videos WHERE category=%s", (name,)
        )
        ids = [int(r["video_id"]) for r in cur.fetchall()]
    if not ids:
        return TrendResponse(granularity=granularity, series=[])
    with pg_cursor() as cur:
        cur.execute(
            """SELECT video_id, bucket_ts, cnt FROM danmaku_trend
               WHERE video_id = ANY(%s) ORDER BY video_id, bucket_ts""",
            (ids,),
        )
        rows = cur.fetchall()
    by_vid: dict[int, list[TrendPoint]] = {vid: [] for vid in ids}
    for r in rows:
        by_vid.setdefault(int(r["video_id"]), []).append(
            TrendPoint(ts=r["bucket_ts"].isoformat(), cnt=int(r["cnt"]))
        )
    series = [TrendSeries(video_id=v, points=p) for v, p in by_vid.items()]
    return TrendResponse(granularity=granularity, series=series)


# ---------- /api/videos/{video_id}/keywords ----------
@app.get("/api/videos/{video_id}/keywords", response_model=VideoKeywordList)
def video_keywords(
    video_id: int,
    method: str = Query("tfidf", pattern="^(tfidf|textrank)$"),
    top_n: int = Query(20, ge=1, le=100),
):
    """单视频的关键词(从 video_keywords 表读)。"""
    with pg_cursor() as cur:
        cur.execute(
            """SELECT method, word, score, rank FROM video_keywords
               WHERE video_id=%s AND method=%s
               ORDER BY rank LIMIT %s""",
            (video_id, method, top_n),
        )
        rows = cur.fetchall()
    items = [
        VideoKeyword(
            method=r["method"],
            word=r["word"],
            score=float(r["score"]),
            rank=int(r["rank"]),
        )
        for r in rows
    ]
    return VideoKeywordList(video_id=video_id, items=items)


# ---------- /api/cover/{video_id} ----------
@app.get("/api/cover/{video_id}")
def cover(video_id: int):
    """视频封面代理：B 站 CDN 拒外站 referer → 403；后端带正确 referer 抓图。

    流程：
      1. 查 MySQL 拿 cover_url
      2. 内存缓存命中直接返回
      3. 未命中：httpx 带 Referer 抓图 → 写缓存 → 返回二进制

    失败返回 404（前端 fallback 用）。
    """
    # 查 URL
    with mysql_cursor() as cur:
        cur.execute("SELECT cover_url FROM videos WHERE video_id=%s", (video_id,))
        row = cur.fetchone()
    if not row or not row.get("cover_url"):
        raise HTTPException(404, "no cover")
    cover_url = row["cover_url"]
    # 防御性补全:B 站搜索 API 当前返协议相对 URL (//i1.hdslb.com/...),
    # 旧数据可能漏过 transform 的 _normalize_cover_url。
    # 主修复在 crawler/popular_crawler.py:_normalize_cover_url,这里是兜底。
    if cover_url.startswith("//"):
        cover_url = "https:" + cover_url

    # 缓存命中
    now = time.time()
    hit = _COVER_CACHE.get(video_id)
    if hit and now - hit[2] < _COVER_CACHE_TTL:
        data, ctype, _ = hit
        return Response(content=data, media_type=ctype,
                        headers={"Cache-Control": "public, max-age=3600",
                                 "X-Cover-Cache": "HIT"})

    # 抓图
    try:
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            r = client.get(cover_url, headers={"Referer": _BILI_REFERER,
                                               "User-Agent": config.BILIBILI_USER_AGENT})
        if r.status_code != 200 or not r.content:
            log.warning("封面抓取失败 v=%d status=%d", video_id, r.status_code)
            raise HTTPException(502, f"upstream {r.status_code}")
        data = r.content
        ctype = r.headers.get("content-type", "image/jpeg")

        # 写缓存（简单 FIFO，超额清空最旧）
        if len(_COVER_CACHE) >= _COVER_CACHE_MAX:
            oldest = min(_COVER_CACHE, key=lambda k: _COVER_CACHE[k][2])
            _COVER_CACHE.pop(oldest, None)
        _COVER_CACHE[video_id] = (data, ctype, now)

        return Response(content=data, media_type=ctype,
                        headers={"Cache-Control": "public, max-age=3600",
                                 "X-Cover-Cache": "MISS"})
    except httpx.HTTPError as e:
        log.warning("封面抓取异常 v=%d: %s", video_id, e)
        raise HTTPException(502, f"fetch error: {e}")


# ============================================================
# Phase 7: 知识图谱 + 情感 + 实体（Neo4j + Redis 5min 缓存）
# ============================================================

def _kg_unavailable() -> JSONResponse:
    """Neo4j 不可达时返 503。"""
    return JSONResponse(
        status_code=503,
        content={"detail": "graph backend unavailable"},
    )


# ---------- /api/videos/{video_id}/sentiment ----------
@app.get("/api/videos/{video_id}/sentiment", response_model=SentimentDist)
def video_sentiment(video_id: int):
    """单视频情感分布（读 PG video_sentiment 表）。

    视频不在 MySQL 或 PG 无情感数据时 404。
    """
    # 先校验视频存在（MySQL videos 表）
    with mysql_cursor() as cur:
        cur.execute("SELECT 1 FROM videos WHERE video_id=%s", (video_id,))
        if cur.fetchone() is None:
            raise HTTPException(404, f"video_id={video_id} 不存在")
    # 读 PG video_sentiment
    with pg_cursor() as cur:
        cur.execute(
            """SELECT video_id, positive, neutral, negative, total
               FROM video_sentiment WHERE video_id=%s""",
            (video_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(404, f"video_id={video_id} 无情感数据")
    return SentimentDist(
        video_id=int(row["video_id"]),
        positive=int(row["positive"]),
        neutral=int(row["neutral"]),
        negative=int(row["negative"]),
        total=int(row["total"]),
    )


# ---------- /api/knowledge_graph/search ----------
@app.get("/api/knowledge_graph/search", response_model=KGSubgraph)
def kg_search(
    q: str = Query(..., min_length=1, description="搜索关键词（中文/英文）"),
    limit: int = Query(20, ge=1, le=100),
    force: bool = Query(False, description="True 时绕过 Redis 5min cache"),
):
    """Neo4j 全文索引查 Entity/Keyword + 1 跳邻域。

    - 先用 `db.index.fulltext.queryNodes` 搜节点(命中 name)
    - 再 MATCH 出 1 跳邻域（任意方向）
    - 节点上限 config.KG_MAX_NODES（默认 150）
    - force=True 时绕过 Redis(数据探索 done 后前端用)
    """
    cache_key = f"kg:search:{q}:{limit}"

    def _compute() -> KGSubgraph:
        try:
            # 第一步：搜 seed 节点（取 limit 个）
            seeds = run_cypher(
                """
                MATCH (n)
                WHERE (n:Entity OR n:Keyword) AND n.name CONTAINS $q
                RETURN n, labels(n) AS n_labels LIMIT $limit
                """,
                {"q": q, "limit": limit},
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")
        if not seeds:
            return KGSubgraph(nodes=[], edges=[], truncated=False, node_count=0)

        # 第二步：拉 1 跳邻域
        try:
            rows = run_cypher(
                """
                MATCH (n)-[r]-(m)
                WHERE (n:Entity OR n:Keyword) AND n.name CONTAINS $q
                RETURN n, labels(n) AS n_labels,
                       type(r) AS t,
                       m, labels(m) AS m_labels, r
                LIMIT 500
                """,
                {"q": q, "limit": limit},
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")

        return _rows_to_subgraph(rows, max_nodes=config.KG_MAX_NODES)


    value, status = cache_get_or_set(cache_key, config.REDIS_TTL_SECONDS, _compute, force=force)
    return _kg_to_response(value, status)


def _kg_to_response(value: Any, status: str) -> JSONResponse:
    """把 Pydantic model / dict 转 JSONResponse + X-Cache header。"""
    if hasattr(value, "model_dump"):
        content = value.model_dump()
    elif isinstance(value, dict):
        content = value
    else:
        content = dict(value) if value else {}
    return JSONResponse(content=content, headers={"X-Cache": status})


# ---------- /api/knowledge_graph/expand ----------
@app.get("/api/knowledge_graph/expand", response_model=KGSubgraph)
def kg_expand(
    id: str = Query(..., min_length=1, description="节点 id（同 KGNode.id）"),
    depth: int = Query(2, ge=1, le=3),
    force: bool = Query(False, description="True 时绕过 Redis 5min cache"),
):
    """展开指定节点 N 跳邻域（默认 2 跳）。

    - 节点 id 格式：
        Video=BV 号，Entity=数字 id, Keyword=词, Uploader=作者名, Sentiment=情感名
    - Cypher 用 `MATCH p=(n)-[*1..depth]-(m)` 拉变长路径
    - LIMIT 200 边，超限置 truncated=true
    """
    cache_key = f"kg:expand:{id}:{depth}"

    def _compute() -> KGSubgraph:
        try:
            # 第一步：找中心节点
            center_rows = run_cypher(
                """
                MATCH (n)
                WHERE (n:Video  AND n.id = $id)
                   OR (n:Entity  AND toString(n.id) = $id)
                   OR (n:Keyword AND n.name = $id)
                   OR (n:Uploader AND (n.id = $id OR n.name = $id))
                   OR (n:Sentiment AND n.name = $id)
                RETURN n, labels(n) AS n_labels LIMIT 1
                """,
                {"id": id},
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")
        if not center_rows:
            return KGSubgraph(nodes=[], edges=[], truncated=False, node_count=0)

        nodes_seen: dict[str, KGNode] = {}
        center = _neo4j_node_to_kg(center_rows[0].get("n"), labels=center_rows[0].get("n_labels"))
        if center:
            nodes_seen[center.id] = center

        # 第二步：拉 1..depth 跳邻居
        try:
            neigh_rows = run_cypher(
                f"""
                MATCH (n)
                WHERE (n:Video  AND n.id = $id)
                   OR (n:Entity  AND toString(n.id) = $id)
                   OR (n:Keyword AND n.name = $id)
                   OR (n:Uploader AND (n.id = $id OR n.name = $id))
                   OR (n:Sentiment AND n.name = $id)
                WITH n LIMIT 1
                MATCH (n)-[r*1..{depth}]-(m)
                RETURN DISTINCT m AS m, labels(m) AS m_labels
                LIMIT 300
                """,
                {"id": id},
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")

        for r in neigh_rows:
            m = _neo4j_node_to_kg(r.get("m"), labels=r.get("m_labels"))
            if m and m.id not in nodes_seen:
                nodes_seen[m.id] = m

        # 第三步：拉中心 + 邻居之间的边
        all_ids = list(nodes_seen.keys())
        edges: list[KGEdge] = []
        if all_ids:
            try:
                edge_rows = run_cypher(
                    """
                    MATCH (a)-[r]->(b)
                    WHERE (a:Video  AND a.id IN $ids)
                       OR (a:Entity  AND toString(a.id) IN $ids)
                       OR (a:Keyword AND a.name IN $ids)
                       OR (a:Uploader AND (a.id IN $ids OR a.name IN $ids))
                       OR (a:Sentiment AND a.name IN $ids)
                    RETURN a, type(r) AS t, b, r
                    LIMIT 500
                    """,
                    {"ids": all_ids},
                )
            except RuntimeError:
                raise HTTPException(503, "graph backend unavailable")
            for r in edge_rows:
                # 简化：边端点用 id 字符串，不重建节点（避免大量 dict 构造）
                a_id, b_id = None, None
                a_node = r.get("a")
                b_node = r.get("b")
                if isinstance(a_node, dict):
                    a_id = str(a_node.get("id") or a_node.get("name") or "")
                if isinstance(b_node, dict):
                    b_id = str(b_node.get("id") or b_node.get("name") or "")
                if a_id and b_id and a_id in nodes_seen and b_id in nodes_seen:
                    edges.append(KGEdge(source=a_id, target=b_id, label=r.get("t", "RELATED")))

        truncated = len(nodes_seen) > config.KG_MAX_NODES
        if truncated:
            kept_ids = sorted(nodes_seen.keys())[:config.KG_MAX_NODES]
            nodes_seen = {k: nodes_seen[k] for k in kept_ids}
            edges = [e for e in edges if e.source in nodes_seen and e.target in nodes_seen]

        return KGSubgraph(
            nodes=list(nodes_seen.values()),
            edges=edges,
            truncated=truncated,
            node_count=len(nodes_seen),
        )

    value, status = cache_get_or_set(cache_key, config.REDIS_TTL_SECONDS, _compute, force=force)
    return _kg_to_response(value, status)


# ---------- /api/knowledge_graph/full ----------
@app.get("/api/knowledge_graph/full", response_model=KGSubgraph)
def kg_full(
    max_nodes: int = Query(300, ge=1, le=1000, description="节点数上限"),
    force: bool = Query(False, description="True 时绕过 Redis 5min cache"),
):
    """初始页加载：按度数降序 Top N 节点 + 它们之间的边。

    用于前端打开 /knowledge-graph 时首屏展示。
    """
    cache_key = f"kg:full:{max_nodes}"

    def _compute() -> KGSubgraph:
        # 1) 按度数（出+入）取 Top max_nodes
        try:
            top_rows = run_cypher(
                """
                MATCH (n)
                OPTIONAL MATCH (n)-[r]-()
                WITH n, count(r) AS deg
                ORDER BY deg DESC
                LIMIT $limit
                RETURN n, labels(n) AS n_labels, deg
                """,
                {"limit": max_nodes},
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")

        nodes_seen: dict[str, KGNode] = {}
        for r in top_rows:
            n = _neo4j_node_to_kg(r.get("n"), labels=r.get("n_labels"))
            if n:
                nodes_seen[n.id] = n
        if not nodes_seen:
            return KGSubgraph(nodes=[], edges=[], truncated=False, node_count=0)

        # 2) 拉这些节点之间的边
        try:
            edge_rows = run_cypher(
                """
                MATCH (a)-[r]->(b)
                WHERE a.id  IN $ids OR a.name IN $names
                  OR b.id  IN $ids OR b.name IN $names
                RETURN a, labels(a) AS a_labels, type(r) AS t, b, labels(b) AS b_labels, r
                LIMIT 1000
                """,
                {
                    "ids": [k for k in nodes_seen.keys()],
                    "names": [n.label for n in nodes_seen.values()],
                },
            )
        except RuntimeError:
            raise HTTPException(503, "graph backend unavailable")

        edges: list[KGEdge] = []
        for r in edge_rows:
            a = _neo4j_node_to_kg(r.get("a"), labels=r.get("a_labels"))
            b = _neo4j_node_to_kg(r.get("b"), labels=r.get("b_labels"))
            if a and b and a.id in nodes_seen and b.id in nodes_seen:
                edges.append(KGEdge(
                    source=a.id, target=b.id, label=r.get("t", "RELATED"),
                ))

        return KGSubgraph(
            nodes=list(nodes_seen.values()),
            edges=edges,
            truncated=False,
            node_count=len(nodes_seen),
        )

    value, status = cache_get_or_set(cache_key, config.REDIS_TTL_SECONDS, _compute, force=force)
    return _kg_to_response(value, status)


def _neo4j_node_to_kg(n: Any, labels: list[str] | None = None) -> KGNode | None:
    """Neo4j Node 对象 → KGNode。

    兼容传入 dict（来自 run_cypher 的 records）的情况。
    `labels` 可显式传入（推荐：Cypher 端用 labels(n) 返回），避免从 Node 对象
    反查不到的情况。
    """
    if n is None:
        return None
    if isinstance(n, dict):
        # 已是 dict: {id, name, ...} 或 {'n': {...}}
        if "n" in n and isinstance(n["n"], dict):
            props = dict(n["n"])
        else:
            props = dict(n)
    else:
        # 真正的 neo4j Node 对象
        try:
            props = dict(n)
        except Exception:
            return None
    # 提取标签
    if labels is None:
        labels = []
        if hasattr(n, "labels") and callable(n.labels):
            try:
                labels = list(n.labels)
            except Exception:
                labels = []
        elif isinstance(n, dict) and "labels" in props:
            labels = list(props.pop("labels") or [])
    # 优先 group 取自标签
    group = "entity"
    for lbl in labels:
        l = lbl.lower()
        if l in ("video", "keyword", "entity", "uploader", "sentiment"):
            group = l
            break
    # id 提取
    nid = props.get("id") or props.get("name")
    if nid is None:
        return None
    nid = str(nid)
    full_label = str(props.get("name") or props.get("title") or nid)
    # 展示层截断(2026-06-11 Fix B):Video 节点的 title 通常是完整 B 站视频标题
    # (>20 字符常见),展示在图上占大量横向空间。截断到 22 + "…",完整 title
    # 仍保留在 properties.title,前端可读 properties 显示 tooltip。
    if labels and "Video" in labels and len(full_label) > 24:
        label = full_label[:22] + "…"
    else:
        label = full_label
    # 净化 properties（去掉已在顶层用过的字段）
    rest = {k: v for k, v in props.items() if k not in ("id", "name", "title")}
    return KGNode(id=nid, label=label, group=group, properties=rest)


def _rows_to_subgraph(rows: list[dict], max_nodes: int) -> KGSubgraph:
    """把 [{n, n_labels, t, m, m_labels, r}, ...] 形式的查询结果转 KGSubgraph。"""
    nodes_seen: dict[str, KGNode] = {}
    edges: list[KGEdge] = []
    for r in rows:
        a = _neo4j_node_to_kg(r.get("n"), labels=r.get("n_labels"))
        b = _neo4j_node_to_kg(r.get("m"), labels=r.get("m_labels"))
        if a and b:
            if a.id not in nodes_seen:
                nodes_seen[a.id] = a
            if b.id not in nodes_seen:
                nodes_seen[b.id] = b
            edges.append(KGEdge(
                source=a.id, target=b.id, label=r.get("t", "RELATED"),
            ))
    truncated = len(nodes_seen) > max_nodes
    if truncated:
        kept_ids = sorted(nodes_seen.keys())[:max_nodes]
        nodes_seen = {k: nodes_seen[k] for k in kept_ids}
        edges = [e for e in edges if e.source in nodes_seen and e.target in nodes_seen]
    return KGSubgraph(
        nodes=list(nodes_seen.values()),
        edges=edges,
        truncated=truncated,
        node_count=len(nodes_seen),
    )


# ---------- /api/entities/top ----------
@app.get("/api/entities/top", response_model=EntityTopList)
def entities_top(
    limit: int = Query(20, ge=1, le=100),
    type: str | None = Query(None, description="实体类型 nr/ns/nt/nz"),
):
    """高频实体：PG entity_mention JOIN entity GROUP BY。

    - 统计每个实体的总提及次数 (SUM entity_mention.count)
    - 默认跨所有视频；可选按 type 过滤
    """
    cache_key = f"entities:top:{type or 'all'}:{limit}"

    def _compute() -> EntityTopList:
        sql = """
            SELECT e.entity_id, e.name, e.type,
                   COALESCE(SUM(em.count), 0) AS total_count
            FROM entity e
            LEFT JOIN entity_mention em ON em.entity_id = e.entity_id
            {type_filter}
            GROUP BY e.entity_id, e.name, e.type
            ORDER BY total_count DESC, e.entity_id
            LIMIT %s
        """
        type_filter = ""
        params: list = []
        if type:
            type_filter = "WHERE e.type = %s"
            params.append(type)
        params.append(limit)
        with pg_cursor() as cur:
            cur.execute(sql.format(type_filter=type_filter), params)
            rows = cur.fetchall()
        items = [
            EntityTop(
                entity_id=int(r["entity_id"]),
                name=r["name"],
                type=r["type"],
                count=int(r["total_count"] or 0),
            )
            for r in rows
        ]
        return EntityTopList(items=items, total=len(items))

    value, status = cache_get_or_set(cache_key, config.REDIS_TTL_SECONDS, _compute)
    return _kg_to_response(value, status)


# ============================================================
# 关键词搜索爬取（队列模式）
# ============================================================


@app.post("/api/search/crawl", response_model=SearchCrawlResponse,
          status_code=201)
def search_crawl(req: SearchCrawlRequest):
    """提交关键词搜索爬取任务(队列模式:永不拒绝)。

    任务进入 FIFO 队列,单 worker 串行执行。
    返回 201 + task_id + queue_position(>0 表示排队中;=1 表示立即开始)。
    """
    task = create_task(req.keyword, max_videos=req.max_videos)
    return SearchCrawlResponse(
        task_id=task.task_id,
        status=task.status,             # "queued" 或 "searching"
        keyword=req.keyword,
        queue_position=task.queue_position,
    )


@app.delete("/api/search/crawl/{task_id}",
            response_model=CancelSearchResponse)
def cancel_search(task_id: str):
    """取消搜索爬取任务(排队中或运行中均可取消)。

    - 排队中:立即从队列移除,status=cancelled
    - 运行中:terminate 当前子进程,5s 后 kill 兜底
    - 终态任务(done/error/cancelled):409
    """
    task = get_task(task_id)
    if task is None:
        raise HTTPException(404, f"task_id={task_id} 不存在")
    if task.status in ("done", "error", "cancelled"):
        raise HTTPException(
            409, f"任务已结束(status={task.status}),无需取消")
    if not cancel_task(task_id):
        raise HTTPException(500, "取消失败")
    return CancelSearchResponse(task_id=task_id, status="cancelled")


@app.get("/api/search/active", response_model=ActiveSearchResponse)
def get_active_search():
    """查询当前活跃任务 + 队列摘要(用于前端刷新恢复)。

    返回:
      - running: 当前正在跑的任务(若无则 None)
      - queue: 队列中所有任务(FIFO 顺序,含 queue_position 字段)
    """
    running = get_active_task()
    queued = get_queued_tasks()
    return ActiveSearchResponse(
        running=_task_to_dict(running) if running else None,
        queue=[_task_to_dict(t) for t in queued],
    )


def _task_to_dict(task) -> dict:
    """TaskInfo dataclass → JSON 友好 dict(deque 转 list)。"""
    from dataclasses import asdict
    d = asdict(task)
    # asdict 会把 deque 保留为 deque;转成 list
    if "logs" in d and not isinstance(d["logs"], list):
        d["logs"] = list(d["logs"])
    return d


@app.get("/api/search/status/{task_id}",
         response_model=SearchStatusResponse)
def search_status(task_id: str):
    """查询搜索爬取任务的实时进度。

    包含状态机、当前步骤、ETA、最近 50 行日志、每步耗时。
    """
    task = get_task(task_id)
    if task is None:
        raise HTTPException(404, f"task_id={task_id} 不存在")
    return SearchStatusResponse(
        task_id=task.task_id,
        status=task.status,
        step=task.step,
        step_index=task.step_index,
        total_steps=task.total_steps,
        videos_found=task.videos_found,
        danmaku_total=task.danmaku_total,
        queue_position=task.queue_position,
        logs=list(task.logs)[-50:] if task.logs else [],
        step_durations=dict(task.step_durations),
        eta_seconds=task.eta_seconds,
        error=task.error,
    )


@app.get("/api/search/results/{task_id}",
         response_model=SearchResultsResponse)
def search_results(task_id: str):
    """查询搜索爬取任务的结果(仅在 status=done 时返回视频列表)。"""
    task = get_task(task_id)
    if task is None:
        raise HTTPException(404, f"task_id={task_id} 不存在")

    videos: list[Video] = []
    if task.status == "done" and task.videos_found:
        with mysql_cursor() as cur:
            # 用 IN 查这批 video_id
            placeholders = ",".join(["%s"] * len(task.videos_found))
            cur.execute(
                f"""SELECT video_id, bvid, title, author, play_count,
                           danmaku_count, pub_date, cover_url, duration, category
                    FROM videos
                    WHERE video_id IN ({placeholders})
                    ORDER BY danmaku_count DESC""",
                task.videos_found,
            )
            rows = cur.fetchall()
        videos = [_mysql_video_to_model(r) for r in rows]

    return SearchResultsResponse(
        task_id=task.task_id,
        status=task.status,
        keyword=task.keyword,
        videos=videos,
    )
