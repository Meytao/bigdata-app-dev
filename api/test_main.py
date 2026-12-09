"""api/main.py 单元测试（使用 FastAPI TestClient）。

要求 MySQL + PG 在线（与 spark_jobs 共用同一库）。
若需断开数据库的纯 mock 测试，可加 -m "not integration" 排除。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


class TestRoot:
    def test_root_returns_endpoints(self, client):
        r = client.get("/")
        assert r.status_code == 200
        body = r.json()
        assert body["name"]
        assert "/api/videos" in body["endpoints"]


class TestHealth:
    def test_health(self, client):
        r = client.get("/api/health")
        assert r.status_code == 200
        body = r.json()
        assert body["api"] == "ok"
        # 不强求 mysql/pg 必为 True（开发机可能只跑其中之一）
        assert "mysql" in body and "pg" in body


class TestVideos:
    def test_list_default(self, client):
        r = client.get("/api/videos")
        assert r.status_code == 200
        body = r.json()
        assert "items" in body
        assert "total" in body
        assert body["limit"] == 50
        assert body["offset"] == 0
        if body["items"]:
            v = body["items"][0]
            assert "video_id" in v and "title" in v and "danmaku_count" in v

    def test_list_pagination(self, client):
        r = client.get("/api/videos?limit=5&offset=0")
        assert r.status_code == 200
        assert len(r.json()["items"]) <= 5

    def test_list_invalid_sort(self, client):
        r = client.get("/api/videos?sort=invalid")
        assert r.status_code == 422  # FastAPI validation error


class TestDanmakuStats:
    def test_existing_video(self, client):
        # 找一个真实存在的 video_id
        r = client.get("/api/videos?limit=1")
        if r.json()["total"] == 0:
            pytest.skip("MySQL 中无视频")
        vid = r.json()["items"][0]["video_id"]
        r2 = client.get(f"/api/danmaku_stats/{vid}")
        assert r2.status_code == 200
        body = r2.json()
        assert body["video_id"] == vid
        assert "summary" in body
        assert "word_freq" in body
        assert "wordcloud" in body
        # 词频应按频次倒序
        freqs = [w["freq"] for w in body["word_freq"]]
        assert freqs == sorted(freqs, reverse=True)

    def test_nonexistent_video(self, client):
        r = client.get("/api/danmaku_stats/999999999999")
        assert r.status_code == 404


class TestTopics:
    def test_global_topics(self, client):
        r = client.get("/api/topics/0")
        assert r.status_code == 200
        body = r.json()
        assert body["video_id"] == 0
        assert isinstance(body["topics"], list)
        if body["topics"]:
            t = body["topics"][0]
            assert "topic_id" in t and "words" in t and "weights" in t
            assert len(t["words"]) == len(t["weights"])


class TestTrend:
    def test_single_video(self, client):
        r = client.get("/api/videos?limit=1")
        if r.json()["total"] == 0:
            pytest.skip("MySQL 中无视频")
        vid = r.json()["items"][0]["video_id"]
        r2 = client.get(f"/api/trend?video_ids={vid}&granularity=hour")
        assert r2.status_code == 200
        body = r2.json()
        assert body["granularity"] == "hour"
        assert len(body["series"]) == 1
        assert body["series"][0]["video_id"] == vid

    def test_invalid_granularity(self, client):
        r = client.get("/api/trend?video_ids=1&granularity=minute")
        assert r.status_code == 422

    def test_no_video_ids(self, client):
        r = client.get("/api/trend?video_ids=")
        assert r.status_code in (400, 422)


class TestCover:
    def test_existing_video_returns_jpeg(self, client):
        r = client.get("/api/videos?limit=1")
        if r.json()["total"] == 0:
            pytest.skip("MySQL 中无视频")
        vid = r.json()["items"][0]["video_id"]
        r2 = client.get(f"/api/cover/{vid}")
        assert r2.status_code == 200
        assert r2.headers["content-type"].startswith("image/")
        assert len(r2.content) > 1000  # 封面至少几 KB
        # 第二次必命中缓存
        r3 = client.get(f"/api/cover/{vid}")
        assert r3.status_code == 200
        assert r3.headers.get("x-cover-cache") == "HIT"

    def test_nonexistent_video_404(self, client):
        r = client.get("/api/cover/999999999999")
        assert r.status_code == 404


class TestCategories:
    """视频分类端点测试（要求 MySQL videos.category 已被回填）。"""

    def test_list_categories(self, client):
        r = client.get("/api/categories")
        assert r.status_code == 200
        body = r.json()
        assert "items" in body
        assert "total" in body
        # 若 category 全空, items=[] 也要能正常返回（前端展示空态）
        assert isinstance(body["items"], list)
        if body["items"]:
            c = body["items"][0]
            assert "category" in c
            assert "video_count" in c
            assert "total_danmaku" in c
            assert "avg_danmaku" in c

    def test_list_categories_skip_if_empty(self, client):
        """若 MySQL 中所有 video 的 category 都为 NULL,total=0,不能 500。"""
        r = client.get("/api/categories")
        assert r.status_code == 200
        assert r.json()["total"] == 0 or r.json()["total"] >= 1

    def test_category_videos(self, client):
        """拿一个真实 category,查它下面的视频。"""
        r = client.get("/api/categories")
        if not r.json()["items"]:
            pytest.skip("MySQL 中无 category 数据,需重跑爬虫")
        cat = r.json()["items"][0]["category"]
        r2 = client.get(f"/api/categories/{cat}/videos")
        assert r2.status_code == 200
        body = r2.json()
        assert "items" in body and "total" in body
        if body["items"]:
            v = body["items"][0]
            assert v["category"] == cat
            assert "video_id" in v

    def test_category_videos_unknown_category(self, client):
        """不存在的分类应返回 total=0 + 空 items(不 500)。"""
        r = client.get("/api/categories/不存在的分类XXX/videos")
        assert r.status_code == 200
        body = r.json()
        assert body["total"] == 0
        assert body["items"] == []

    def test_category_trend(self, client):
        """分类趋势端点: 复用 TrendResponse schema,空分类返回空 series。"""
        r = client.get("/api/categories")
        if not r.json()["items"]:
            pytest.skip("MySQL 中无 category 数据")
        cat = r.json()["items"][0]["category"]
        r2 = client.get(f"/api/categories/{cat}/trend?granularity=hour")
        assert r2.status_code == 200
        body = r2.json()
        assert body["granularity"] == "hour"
        assert "series" in body
        # series 是 list, 每项含 video_id + points
        for s in body["series"]:
            assert "video_id" in s
            assert "points" in s

    def test_category_trend_unknown_returns_empty(self, client):
        r = client.get("/api/categories/不存在的分类XXX/trend")
        assert r.status_code == 200
        body = r.json()
        assert body["series"] == []


class TestKeywords:
    """视频关键词端点（要求 video_keywords 表有数据）。"""

    def test_tfidf_keywords(self, client):
        """先确认有 video, 再查它的 TF-IDF 关键词。"""
        r = client.get("/api/videos?limit=1")
        if not r.json()["items"]:
            pytest.skip("MySQL 中无视频")
        vid = r.json()["items"][0]["video_id"]
        r2 = client.get(f"/api/videos/{vid}/keywords?method=tfidf&top_n=10")
        assert r2.status_code == 200
        body = r2.json()
        assert body["video_id"] == vid
        assert "items" in body
        if body["items"]:
            k = body["items"][0]
            assert k["method"] == "tfidf"
            assert "word" in k and "score" in k and "rank" in k

    def test_textrank_keywords(self, client):
        r = client.get("/api/videos?limit=1")
        if not r.json()["items"]:
            pytest.skip("MySQL 中无视频")
        vid = r.json()["items"][0]["video_id"]
        r2 = client.get(f"/api/videos/{vid}/keywords?method=textrank&top_n=10")
        assert r2.status_code == 200

    def test_keywords_bad_method(self, client):
        r = client.get("/api/videos/1/keywords?method=invalid")
        assert r.status_code == 422  # FastAPI pattern 校验
