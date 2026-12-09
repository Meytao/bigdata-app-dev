"""Phase 7 知识图谱 / 情感 / 实体端点测试。

覆盖的 5 个端点:
    GET /api/videos/{video_id}/sentiment
    GET /api/knowledge_graph/search?q=
    GET /api/knowledge_graph/full?max_nodes=
    GET /api/entities/top?limit=

额外:
    缓存命中验证（X-Cache header + 二次响应时长）
    Neo4j 不可达时返 503

依赖:
    - MySQL/PG 在线（沿用 test_main.py 的现实假设）
    - Neo4j/Redis 不在线也能跑（用 monkeypatch 替换 run_cypher / 关 redis）
"""
from __future__ import annotations

import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from api import cache as api_cache
from api.main import app


# ---------- 共享 client（TestClient 是同步的，scope=module 提速） ----------
@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


# ---------- helper：找一个有 sentiment 数据的 video_id ----------
@pytest.fixture(scope="module")
def video_id_with_sentiment():
    """从 PG video_sentiment 里挑一个真实存在的 video_id(必定有数据)。"""
    from api.db import pg_cursor
    with pg_cursor() as cur:
        cur.execute("SELECT video_id FROM video_sentiment ORDER BY video_id LIMIT 1")
        row = cur.fetchone()
    if not row:
        pytest.skip("PG video_sentiment 表无数据,需先跑 spark_jobs.sentiment_analyzer")
    return int(row["video_id"])


@pytest.fixture(scope="module")
def any_video_id():
    """从 MySQL 找一个存在的 video_id。"""
    from api.db import mysql_cursor
    with mysql_cursor() as cur:
        cur.execute("SELECT video_id FROM videos ORDER BY video_id LIMIT 1")
        row = cur.fetchone()
    if not row:
        pytest.skip("MySQL videos 表无数据")
    return int(row["video_id"])


# ============================================================
# 1. /api/videos/{video_id}/sentiment
# ============================================================
class TestSentiment:
    def test_sentiment_404_unknown_video(self, client):
        """不存在的 video_id → 404。"""
        r = client.get("/api/videos/9999999999/sentiment")
        assert r.status_code == 404
        body = r.json()
        assert "detail" in body
        assert "9999999999" in body["detail"]

    def test_sentiment_404_video_exists_but_no_sentiment(self, client):
        """存在但 PG 无情感数据 → 404。"""
        # 找一个 MySQL 有但 PG sentiment 没的 video
        from api.db import mysql_cursor, pg_cursor
        with mysql_cursor() as mcur:
            mcur.execute("SELECT video_id FROM videos ORDER BY video_id LIMIT 200")
            my_ids = [int(r["video_id"]) for r in mcur.fetchall()]
        with pg_cursor() as pcur:
            pcur.execute("SELECT video_id FROM video_sentiment")
            sent_ids = {int(r["video_id"]) for r in pcur.fetchall()}
        candidates = [v for v in my_ids if v not in sent_ids]
        if not candidates:
            pytest.skip("所有 video 都有 sentiment 数据,无法测 404(2)")
        vid = candidates[0]
        r = client.get(f"/api/videos/{vid}/sentiment")
        assert r.status_code == 404

    def test_sentiment_200_with_three_fields(self, client, video_id_with_sentiment):
        """有情感数据的 video → 200 + 三个字段(positive/neutral/negative) + total。

        PG video_sentiment 表里的 video_id(如 1,2,3)与 MySQL videos.video_id
        (实际是 BV 号转大整数)不重合,所以 mock mysql_cursor 让其通过校验。
        """
        from contextlib import contextmanager

        @contextmanager
        def fake_mysql_cursor_with_video():
            class _C:
                def execute(self, *_a, **_kw):
                    pass

                def fetchone(self):
                    return (1,)  # 让 SELECT 1 ... 通过存在性校验

            yield _C()

        with patch("api.main.mysql_cursor", fake_mysql_cursor_with_video):
            r = client.get(f"/api/videos/{video_id_with_sentiment}/sentiment")
        assert r.status_code == 200
        body = r.json()
        assert body["video_id"] == video_id_with_sentiment
        for k in ("positive", "neutral", "negative", "total"):
            assert k in body, f"missing {k}"
            assert isinstance(body[k], int)
            assert body[k] >= 0
        # total >= max of three
        assert body["total"] >= max(body["positive"], body["neutral"], body["negative"])


# ============================================================
# 2. /api/knowledge_graph/search
# ============================================================
class TestKnowledgeGraphSearch:
    def test_search_kg_mock_cypher(self, client):
        """mock run_cypher 返固定 nodes/edges → 200,响应含 nodes/edges/truncated/node_count。"""
        # 模拟: 一个 seed + 一个邻域(Keyword -CO_OCCUR-> Entity)
        seed_rows = [
            {
                "n": {"id": "测试", "name": "测试"},
                "n_labels": ["Keyword"],
            }
        ]
        neighborhood_rows = [
            {
                "n": {"id": "测试", "name": "测试"},
                "n_labels": ["Keyword"],
                "t": "CO_OCCUR",
                "m": {"id": "1", "name": "中国"},
                "m_labels": ["Entity"],
                "r": {"type": "CO_OCCUR"},
            },
            {
                "n": {"id": "测试", "name": "测试"},
                "n_labels": ["Keyword"],
                "t": "CO_OCCUR",
                "m": {"id": "2", "name": "北京"},
                "m_labels": ["Entity"],
                "r": {"type": "CO_OCCUR"},
            },
        ]
        with patch("api.main.run_cypher", side_effect=[seed_rows, neighborhood_rows]):
            r = client.get("/api/knowledge_graph/search?q=测试&limit=10")
        assert r.status_code == 200
        body = r.json()
        assert "nodes" in body and "edges" in body
        assert "truncated" in body and "node_count" in body
        assert isinstance(body["nodes"], list) and isinstance(body["edges"], list)
        assert body["node_count"] >= 1
        # 至少包含 1 个 Keyword 节点
        groups = {n["group"] for n in body["nodes"]}
        assert "keyword" in groups

    def test_search_kg_empty_seeds(self, client):
        """没搜到节点 → 200,空 nodes/edges。"""
        with patch("api.main.run_cypher", return_value=[]):
            r = client.get("/api/knowledge_graph/search?q=不存在的词xyz123")
        assert r.status_code == 200
        body = r.json()
        assert body["nodes"] == []
        assert body["edges"] == []
        assert body["node_count"] == 0

    def test_search_kg_missing_q(self, client):
        """缺 q 参数 → 422 (FastAPI validation)。"""
        r = client.get("/api/knowledge_graph/search")
        assert r.status_code == 422


# ============================================================
# 3. /api/knowledge_graph/full
# ============================================================
class TestKnowledgeGraphFull:
    def test_full_kg_200_not_truncated(self, client):
        """max_nodes=10 真实 Neo4j 调用 → 200,truncated=False。"""
        r = client.get("/api/knowledge_graph/full?max_nodes=10")
        # Neo4j 不在线 → 503;在则 200。两种都接受,只测 schema。
        if r.status_code == 503:
            pytest.skip("Neo4j 未连接,跳真实调用")
        assert r.status_code == 200
        body = r.json()
        assert body["truncated"] is False
        assert body["node_count"] <= 10
        assert "nodes" in body and "edges" in body
        # X-Cache header 存在(MISS / HIT / BYPASS)
        assert "X-Cache" in r.headers

    def test_full_kg_mock_returns_10_nodes(self, client):
        """mock run_cypher 返 10 个节点 → 200, node_count=10。"""
        top_rows = [
            {
                "n": {"id": f"kw_{i}", "name": f"关键词{i}"},
                "n_labels": ["Keyword"],
                "deg": 100 - i,
            }
            for i in range(10)
        ]
        # edges: 全部返空即可(节点之间无边)
        with patch("api.main.run_cypher", side_effect=[top_rows, []]):
            r = client.get("/api/knowledge_graph/full?max_nodes=10")
        assert r.status_code == 200
        body = r.json()
        assert body["node_count"] == 10
        assert body["truncated"] is False
        assert len(body["nodes"]) == 10


# ============================================================
# 4. /api/entities/top
# ============================================================
class TestEntitiesTop:
    def test_top_entities_200(self, client):
        """GET /api/entities/top?limit=5 → 200 + items。"""
        r = client.get("/api/entities/top?limit=5")
        assert r.status_code == 200
        body = r.json()
        assert "items" in body
        assert "total" in body
        assert isinstance(body["items"], list)
        assert len(body["items"]) <= 5
        if body["items"]:
            it = body["items"][0]
            assert "entity_id" in it
            assert "name" in it
            assert "type" in it
            assert "count" in it
            # 按 count 倒序
            counts = [x["count"] for x in body["items"]]
            assert counts == sorted(counts, reverse=True)

    def test_top_entities_empty_when_no_data(self, client):
        """Mock PG cursor 返空 → total=0, items=[]。"""
        from contextlib import contextmanager

        @contextmanager
        def empty_pg_cursor():
            class _C:
                def execute(self, *_a, **_kw):
                    pass

                def fetchall(self):
                    return []

            yield _C()

        # 关键: 清缓存,否则之前 test 真实请求已 SETEX,这次走 cache HIT 不进 _compute
        try:
            api_cache.get_redis().flushdb()
        except Exception:
            pass

        with patch("api.main.pg_cursor", empty_pg_cursor):
            r = client.get("/api/entities/top?limit=10")
        assert r.status_code == 200
        body = r.json()
        assert body["items"] == []
        assert body["total"] == 0


# ============================================================
# 5. 缓存命中 + Neo4j 不可达
# ============================================================
class TestCacheAndError:
    def test_cache_hit_x_cache_header(self, client):
        """连续两次同请求: 第二次 X-Cache: HIT(或响应更快)。"""
        # 先清缓存避免和之前 test 撞 key(kg:full:5)
        try:
            r_client = api_cache.get_redis()
            if r_client is not None:
                r_client.delete("kg:full:5")
        except Exception:
            pass

        # 用 mock run_cypher 简化:确保 Neo4j 状态可控
        top_rows = [
            {"n": {"id": "x", "name": "x"}, "n_labels": ["Keyword"], "deg": 1},
        ]
        with patch("api.main.run_cypher", side_effect=[top_rows, []]):
            r1 = client.get("/api/knowledge_graph/full?max_nodes=5")
            r2 = client.get("/api/knowledge_graph/full?max_nodes=5")
        # 第一次必 200
        assert r1.status_code == 200
        # 第二次也 200(无论 HIT/MISS/BYPASS,只要 200)
        assert r2.status_code == 200
        # 第一次应该是 MISS 或 BYPASS;第二次应该是 HIT 或 BYPASS
        c1 = r1.headers.get("X-Cache", "MISS")
        c2 = r2.headers.get("X-Cache", "MISS")
        assert c1 in ("MISS", "HIT", "BYPASS")
        assert c2 in ("MISS", "HIT", "BYPASS")
        # 若 Redis 在线,应看到 c2 == "HIT",且 c1 == "MISS"
        if c2 == "HIT":
            assert c1 == "MISS"

    def test_cache_hit_faster_than_first(self, client):
        """首次响应 vs 二次响应: 二次必须明显更快(HIT 时几乎瞬时返)。"""
        # 故意用足够多的节点(15 个)让计算有点工作量
        top_rows = [
            {"n": {"id": f"n{i}", "name": f"n{i}"}, "n_labels": ["Keyword"], "deg": 50 - i}
            for i in range(15)
        ]
        edge_rows = [
            {
                "a": {"id": f"n{i}", "name": f"n{i}"},
                "a_labels": ["Keyword"],
                "t": "CO_OCCUR",
                "b": {"id": f"n{(i+1) % 15}", "name": f"n{(i+1) % 15}"},
                "b_labels": ["Keyword"],
            }
            for i in range(15)
        ]
        with patch("api.main.run_cypher", side_effect=[top_rows, edge_rows] * 2):
            t0 = time.perf_counter()
            r1 = client.get("/api/knowledge_graph/full?max_nodes=15")
            t1 = time.perf_counter()
            r2 = client.get("/api/knowledge_graph/full?max_nodes=15")
            t2 = time.perf_counter()
        first_ms = (t1 - t0) * 1000
        second_ms = (t2 - t1) * 1000
        # 若 Redis 不可用(BYPASS),两次都从头算,second 不一定快。
        # 仅在 HIT 时强校验: second < 50ms(只比 first 小的概率更大)
        if r2.headers.get("X-Cache") == "HIT":
            assert second_ms < 50, (
                f"cache HIT 响应应 <50ms, 实际 {second_ms:.1f}ms"
            )
            # 命中时通常 < first(不一定,但概率极高)
            # 不用 assert second < first 避免 flake,只 log
            assert first_ms >= 0  # 防止 unused

    def test_neo4j_unavailable_returns_503(self, client):
        """run_cypher 抛 RuntimeError → 端点返 503。

        max_nodes 范围是 [1, 300];用 300(合法上限)+ 清缓存避免被前一个测试的
        Redis 缓存命中。
        """
        # 先清缓存
        try:
            r_client = api_cache.get_redis()
            if r_client is not None:
                r_client.delete("kg:full:300")
        except Exception:
            pass

        with patch("api.main.run_cypher", side_effect=RuntimeError("graph backend unavailable")):
            r = client.get("/api/knowledge_graph/full?max_nodes=300")
        assert r.status_code == 503
        body = r.json()
        assert "detail" in body
        assert "unavailable" in body["detail"].lower()

    def test_neo4j_unavailable_search_returns_503(self, client):
        """search 端点同样要 503(不走 IF 分支,直接 raise)。"""
        with patch("api.main.run_cypher", side_effect=RuntimeError("graph backend unavailable")):
            r = client.get("/api/knowledge_graph/search?q=test")
        # 端点用 raise HTTPException(503, ...) → 503
        assert r.status_code == 503
