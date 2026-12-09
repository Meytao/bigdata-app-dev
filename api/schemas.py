"""Pydantic models：API 响应结构。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Video(BaseModel):
    video_id: int
    bvid: str
    title: str
    author: str | None = None
    category: str | None = None            # B 站 tname 分区
    play_count: int = 0
    danmaku_count: int = 0
    pub_date: str | None = None
    cover_url: str | None = None
    duration: int = 0


class VideoList(BaseModel):
    items: list[Video]
    total: int
    limit: int
    offset: int


class WordFreqEntry(BaseModel):
    word: str
    freq: int


class WordCloudEntry(BaseModel):
    name: str
    value: int


class DanmakuStats(BaseModel):
    video_id: int
    summary: dict = Field(default_factory=dict)
    word_freq: list[WordFreqEntry] = []
    wordcloud: list[WordCloudEntry] = []


class Topic(BaseModel):
    topic_id: int
    words: list[str]
    weights: list[float]
    scope: str | None = None              # 'global' | 'category'
    category: str | None = None           # 仅 scope='category' 时填


class TopicList(BaseModel):
    video_id: int
    topics: list[Topic]


class TrendPoint(BaseModel):
    ts: str
    cnt: int


class TrendSeries(BaseModel):
    video_id: int
    points: list[TrendPoint]


class TrendResponse(BaseModel):
    granularity: Literal["hour", "day"]
    series: list[TrendSeries]


# ---- 分类聚合（新增） ----
class CategoryInfo(BaseModel):
    category: str
    video_count: int
    total_danmaku: int
    avg_danmaku: float
    top_video_id: int | None = None        # 该分类下弹幕量最高的视频
    top_video_title: str | None = None     # 同上的标题(方便前端展示)


class CategoryList(BaseModel):
    items: list[CategoryInfo]
    total: int


# ---- 关键词（TF-IDF / TextRank） ----
class VideoKeyword(BaseModel):
    method: Literal["tfidf", "textrank"]
    word: str
    score: float
    rank: int


class VideoKeywordList(BaseModel):
    video_id: int
    items: list[VideoKeyword]


# ---- 知识图谱（Phase 7） ----
class SentimentDist(BaseModel):
    """单视频情感分布（来自 PG video_sentiment 表）。"""
    video_id: int
    positive: int
    neutral: int
    negative: int
    total: int


class KGNode(BaseModel):
    """知识图谱节点。

    id: 节点唯一 id（Video=BV 号，Entity=entity_id, Keyword=word, Uploader=author, Sentiment=name）
    label: 显示名
    group: 节点类型（决定前端颜色/图标）
    properties: 节点上其他属性（如 Video.title、Entity.type、Sentiment.count）
    """
    id: str
    label: str
    group: Literal["video", "keyword", "entity", "uploader", "sentiment"]
    properties: dict = Field(default_factory=dict)


class KGEdge(BaseModel):
    """知识图谱边。"""
    source: str
    target: str
    label: str                                # 关系类型 (HAS_KEYWORD / MENTIONS / CO_OCCUR / BELONGS_TO / CREATED)
    properties: dict = Field(default_factory=dict)


class KGSubgraph(BaseModel):
    """知识图谱子图（前端 G6 渲染）。"""
    nodes: list[KGNode]
    edges: list[KGEdge]
    truncated: bool = False                   # 超 KG_MAX_NODES 时置 true
    node_count: int = 0                       # 实际节点数


class EntityTop(BaseModel):
    """高频实体（来自 PG entity_mention JOIN entity）。"""
    entity_id: int
    name: str
    type: str                                 # nr / ns / nt / nz
    count: int                                # 跨多少视频被提及的次数（sum of entity_mention.count）


class EntityTopList(BaseModel):
    items: list[EntityTop]
    total: int


# ---- 关键词搜索爬取（队列模式） ----
class SearchCrawlRequest(BaseModel):
    """POST /api/search/crawl 请求体。"""
    keyword: str = Field(..., min_length=1, max_length=100,
                         description="B 站搜索关键词")
    max_videos: int = Field(10, ge=1, le=30,
                            description="最多爬取视频数")


class SearchCrawlResponse(BaseModel):
    """POST /api/search/crawl 响应。"""
    task_id: str
    status: str                              # queued | searching
    keyword: str
    queue_position: int = 0                 # 0 = 立即开始;>0 = 排队中


class SearchStatusResponse(BaseModel):
    """GET /api/search/status/{task_id} 响应。

    包含状态机、当前步骤、ETA、最近 50 行日志、每步耗时。
    """
    task_id: str
    status: str                              # queued | searching | crawling | processing | done | error | cancelled
    step: str = ""
    step_index: int = 0
    total_steps: int = 0
    videos_found: list[int] = []
    danmaku_total: int = 0
    queue_position: int = 0                 # 0 = 在跑/完成;>0 = 排队中
    logs: list[str] = []                    # 最近 50 行子进程输出
    step_durations: dict[str, float] = {}   # 已完成步骤耗时(秒)
    eta_seconds: int = 0                    # 估算剩余秒数
    error: str | None = None


class SearchResultsResponse(BaseModel):
    """GET /api/search/results/{task_id} 响应。"""
    task_id: str
    status: str
    keyword: str
    videos: list[Video] = []


class CancelSearchResponse(BaseModel):
    """DELETE /api/search/crawl/{task_id} 响应。"""
    task_id: str
    status: str = "cancelled"


class ActiveSearchResponse(BaseModel):
    """GET /api/search/active 响应(用于前端刷新恢复)。

    running/queue 字段是 TaskInfo 的全字段(给前端展示用),
    Pydantic 通过 model_config 允许任意 dict 字段。
    """
    running: dict | None = None
    queue: list[dict] = []


ActiveSearchResponse.model_config = {"arbitrary_types_allowed": True}
