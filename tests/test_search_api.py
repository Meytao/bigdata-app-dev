"""关键词搜索 API 集成测试(用 FastAPI TestClient)。"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
from fastapi.testclient import TestClient

# 让 import 能找到 api 包
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def client_and_mocks(monkeypatch):
    """构造 TestClient + 重置 task_manager 状态。"""
    # 必须在 import main 之前 mock config(避免真实 DB/Neo4j 连接)
    import collections
    monkeypatch.setattr("api.task_manager._tasks", {})
    monkeypatch.setattr("api.task_manager._queue", collections.deque())
    monkeypatch.setattr("api.task_manager._procs", {})
    monkeypatch.setattr("api.task_manager._currently_running_id", None)
    monkeypatch.setattr("api.task_manager._worker_started", False)

    # 避免 worker 线程真的跑 Popen
    monkeypatch.setattr("api.task_manager._start_worker", lambda: None)

    # mock db 和 neo4j(避免真实连接)
    mock_cursor = MagicMock()
    mock_cursor.__enter__ = MagicMock(return_value=mock_cursor)
    mock_cursor.__exit__ = MagicMock(return_value=False)
    monkeypatch.setattr("api.db.mysql_cursor", lambda: mock_cursor)
    monkeypatch.setattr("api.db.pg_cursor", lambda: mock_cursor)

    from api.main import app
    client = TestClient(app)
    return client, monkeypatch


# ============================================================
# POST /api/search/crawl
# ============================================================

def test_post_search_crawl_returns_201_with_task_id(client_and_mocks):
    client, _ = client_and_mocks
    r = client.post("/api/search/crawl",
                    json={"keyword": "深度学习", "max_videos": 3})
    assert r.status_code == 201
    data = r.json()
    assert "task_id" in data
    assert data["status"] in ("queued", "searching")
    assert data["keyword"] == "深度学习"
    assert "queue_position" in data
    assert data["queue_position"] >= 0


def test_post_search_crawl_never_returns_409_in_queue_mode(client_and_mocks):
    """队列模式:连续 5 次提交都应返回 201(不拒绝)。"""
    client, _ = client_and_mocks
    for i in range(5):
        r = client.post("/api/search/crawl",
                        json={"keyword": f"test_{i}", "max_videos": 1})
        assert r.status_code == 201, f"第 {i+1} 个被拒: {r.status_code}"


def test_post_search_crawl_increments_queue_position(client_and_mocks):
    """连续提交,queue_position 应递增。"""
    client, _ = client_and_mocks
    positions = []
    for i in range(3):
        r = client.post("/api/search/crawl",
                        json={"keyword": f"test_{i}", "max_videos": 1})
        positions.append(r.json()["queue_position"])
    # 严格递增(1, 2, 3),无 worker 抢占
    assert positions == [1, 2, 3]


def test_post_search_crawl_validates_keyword_too_short(client_and_mocks):
    client, _ = client_and_mocks
    r = client.post("/api/search/crawl", json={"keyword": "", "max_videos": 3})
    assert r.status_code == 422  # Pydantic validation


def test_post_search_crawl_validates_max_videos_range(client_and_mocks):
    client, _ = client_and_mocks
    r = client.post("/api/search/crawl", json={"keyword": "ok", "max_videos": 100})
    assert r.status_code == 422  # max_videos 限制 1-30


# ============================================================
# GET /api/search/status/{task_id}
# ============================================================

def test_get_search_status_404_for_unknown_task(client_and_mocks):
    client, _ = client_and_mocks
    r = client.get("/api/search/status/nonexistent_id")
    assert r.status_code == 404


def test_get_search_status_returns_current_state(client_and_mocks):
    client, _ = client_and_mocks
    # 先创建一个任务
    r1 = client.post("/api/search/crawl",
                     json={"keyword": "test", "max_videos": 1})
    task_id = r1.json()["task_id"]

    # 查状态
    r2 = client.get(f"/api/search/status/{task_id}")
    assert r2.status_code == 200
    data = r2.json()
    assert data["task_id"] == task_id
    assert data["status"] in ("queued", "searching")
    assert "queue_position" in data
    assert "logs" in data
    assert "step_durations" in data
    assert "eta_seconds" in data


# ============================================================
# DELETE /api/search/crawl/{task_id}
# ============================================================

def test_delete_search_crawl_cancels_queued_task(client_and_mocks):
    client, _ = client_and_mocks
    # 创建一个任务(可能立即被 worker 取走,但 _start_worker 已被 mock)
    r1 = client.post("/api/search/crawl",
                     json={"keyword": "test", "max_videos": 1})
    task_id = r1.json()["task_id"]

    # 取消
    r2 = client.delete(f"/api/search/crawl/{task_id}")
    assert r2.status_code == 200
    assert r2.json()["status"] == "cancelled"

    # 状态应该变 cancelled
    r3 = client.get(f"/api/search/status/{task_id}")
    assert r3.json()["status"] == "cancelled"


def test_delete_search_crawl_404_for_unknown_task(client_and_mocks):
    client, _ = client_and_mocks
    r = client.delete("/api/search/crawl/nonexistent_id")
    assert r.status_code == 404


def test_delete_search_crawl_409_for_terminal_task(client_and_mocks):
    client, _ = client_and_mocks
    # 创建一个任务并手动标 done
    r1 = client.post("/api/search/crawl",
                     json={"keyword": "test", "max_videos": 1})
    task_id = r1.json()["task_id"]
    import api.task_manager as tm
    tm._update_task(task_id, status="done")

    r2 = client.delete(f"/api/search/crawl/{task_id}")
    assert r2.status_code == 409


# ============================================================
# GET /api/search/active
# ============================================================

def test_get_search_active_empty(client_and_mocks):
    """无任务时返 running=None, queue=[]。"""
    client, _ = client_and_mocks
    r = client.get("/api/search/active")
    assert r.status_code == 200
    data = r.json()
    assert data["running"] is None
    assert data["queue"] == []


def test_get_search_active_returns_queued_tasks(client_and_mocks):
    """有排队任务时返 queue 列表。"""
    client, _ = client_and_mocks
    # 创建 3 个任务
    for i in range(3):
        client.post("/api/search/crawl",
                    json={"keyword": f"test_{i}", "max_videos": 1})

    r = client.get("/api/search/active")
    assert r.status_code == 200
    data = r.json()
    assert len(data["queue"]) == 3
    keywords = [t["keyword"] for t in data["queue"]]
    assert keywords == ["test_0", "test_1", "test_2"]


# ============================================================
# GET /api/search/results/{task_id}
# ============================================================

def test_get_search_results_404_for_unknown_task(client_and_mocks):
    client, _ = client_and_mocks
    r = client.get("/api/search/results/nonexistent_id")
    assert r.status_code == 404


def test_get_search_results_running_returns_empty_videos(client_and_mocks):
    """进行中的任务返空 videos 列表。"""
    client, _ = client_and_mocks
    r1 = client.post("/api/search/crawl",
                     json={"keyword": "test", "max_videos": 1})
    task_id = r1.json()["task_id"]

    r2 = client.get(f"/api/search/results/{task_id}")
    assert r2.status_code == 200
    data = r2.json()
    assert data["status"] in ("queued", "searching")
    assert data["videos"] == []


def test_get_search_results_done_returns_videos_from_mysql(client_and_mocks):
    """完成的任务从 MySQL 查 videos(用 mock cursor 验证 IN 查询被调)。"""
    client, _ = client_and_mocks

    # 创建一个任务并标记 done,设置 videos_found
    r1 = client.post("/api/search/crawl",
                     json={"keyword": "test", "max_videos": 2})
    task_id = r1.json()["task_id"]
    import api.task_manager as tm
    tm._update_task(task_id, status="done", videos_found=[101, 102])

    # mock MySQL 返回 2 条视频
    import unittest.mock
    with unittest.mock.patch("api.main.mysql_cursor") as mock_ctx:
        mock_cur = mock_ctx.return_value.__enter__.return_value
        mock_cur.fetchall.return_value = [
            {"video_id": 101, "bvid": "BV1", "title": "t1",
             "author": "a", "play_count": 1, "danmaku_count": 100,
             "pub_date": "2024-01-01", "cover_url": "", "duration": 60, "category": "知识"},
            {"video_id": 102, "bvid": "BV2", "title": "t2",
             "author": "b", "play_count": 2, "danmaku_count": 200,
             "pub_date": "2024-01-02", "cover_url": "", "duration": 120, "category": "知识"},
        ]
        r2 = client.get(f"/api/search/results/{task_id}")
        assert r2.status_code == 200
        data = r2.json()
        assert data["status"] == "done"
        assert len(data["videos"]) == 2
        assert data["videos"][0]["video_id"] == 101
        # 验证 SQL 含 IN 子句
        sql_called = mock_cur.execute.call_args[0][0]
        assert "IN" in sql_called.upper()
        # 验证参数是 [101, 102]
        params = mock_cur.execute.call_args[0][1]
        assert list(params) == [101, 102]
