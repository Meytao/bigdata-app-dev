"""api.task_manager 单元测试(队列模式 + 状态机 + cancel + 日志)。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch, mock_open

import pytest

# 让 import 能找到 api 包
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import api.task_manager as tm  # noqa: E402


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    """每个测试前清空模块全局状态(避免测试间污染) + 把 DB 写函数替换为 no-op(避免连真 MySQL)。"""
    monkeypatch.setattr(tm, "_tasks", {})
    monkeypatch.setattr(tm, "_queue", __import__("collections").deque())
    monkeypatch.setattr(tm, "_procs", {})
    monkeypatch.setattr(tm, "_currently_running_id", None)
    monkeypatch.setattr(tm, "_worker_started", False)
    # 把 DB 写函数 patch 为 no-op,避免单测连真 MySQL
    # 这些函数在 Task 3 才定义,所以用 raising=False
    monkeypatch.setattr(tm, "_save_task_insert", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(tm, "_save_task_update", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(tm, "_load_all_tasks",   lambda *a, **kw: None, raising=False)
    yield


# ============================================================
# 基础: 任务创建与查询
# ============================================================

def test_create_task_returns_task_with_id():
    """create_task 返回带 task_id 的 TaskInfo。"""
    task = tm.create_task("深度学习", max_videos=3)
    assert task.task_id
    assert task.keyword == "深度学习"
    assert task.max_videos == 3
    assert task.status == "queued"
    assert tm.get_task(task.task_id) is task


def test_create_task_returns_unique_ids():
    """多次创建得到不同 ID。"""
    t1 = tm.create_task("A")
    t2 = tm.create_task("B")
    t3 = tm.create_task("C")
    ids = {t1.task_id, t2.task_id, t3.task_id}
    assert len(ids) == 3


def test_get_task_returns_none_for_unknown():
    assert tm.get_task("nonexistent_id") is None


def test_list_tasks_returns_all():
    """list_tasks 返回所有创建过的任务。"""
    tm.create_task("A")
    tm.create_task("B")
    tasks = tm.list_tasks()
    assert len(tasks) == 2


# ============================================================
# 队列: queue_position
# ============================================================

def test_create_task_initial_queue_position():
    """第 1 个任务 queue_position=1(队列空,无正在跑)。"""
    t1 = tm.create_task("A")
    assert t1.queue_position == 1


def test_create_task_second_queue_position_2():
    """第 2 个任务 queue_position=2(前一个在队头)。"""
    tm.create_task("A")
    t2 = tm.create_task("B")
    assert t2.queue_position == 2


def test_create_task_third_queue_position_3():
    """第 3 个任务 queue_position=3。"""
    tm.create_task("A")
    tm.create_task("B")
    t3 = tm.create_task("C")
    assert t3.queue_position == 3


def test_cancel_queued_task_removes_from_queue():
    """取消排队的任务从队列移除,status=cancelled。"""
    t1 = tm.create_task("A")
    t2 = tm.create_task("B")
    t3 = tm.create_task("C")

    result = tm.cancel_task(t2.task_id)
    assert result is True
    assert t2.status == "cancelled"
    assert t2.cancelled is True
    assert t2.queue_position == 0

    # 队列里只剩 t1, t3
    assert [t.task_id for t in tm.get_queued_tasks()] == [t1.task_id, t3.task_id]


def test_cancel_queued_task_recomputes_positions():
    """取消排队中任务后,后续任务 queue_position 自动前移。"""
    t1 = tm.create_task("A")  # pos=1
    t2 = tm.create_task("B")  # pos=2
    t3 = tm.create_task("C")  # pos=3
    assert t3.queue_position == 3

    tm.cancel_task(t2.task_id)
    # t3 应该 pos=2
    assert t3.queue_position == 2


def test_cancel_unknown_task_returns_false():
    """取消不存在的任务返 False。"""
    assert tm.cancel_task("nonexistent") is False


def test_cancel_done_task_returns_false():
    """已 done 的任务不能取消。"""
    task = tm.create_task("A")
    task.status = "done"
    assert tm.cancel_task(task.task_id) is False


# ============================================================
# 状态机
# ============================================================

def test_initial_status_is_queued():
    """队列模式下,创建后立即 status=queued。"""
    task = tm.create_task("test")
    assert task.status == "queued"


def test_terminal_statuses_set():
    """终态常量包含 done/error/cancelled。"""
    assert tm.TERMINAL_STATUSES == {"done", "error", "cancelled"}


def test_running_statuses_set():
    """运行中状态常量包含 searching/crawling/processing。"""
    assert "searching" in tm.RUNNING_STATUSES
    assert "crawling" in tm.RUNNING_STATUSES
    assert "processing" in tm.RUNNING_STATUSES


# ============================================================
# emit-result JSON 读取
# ============================================================

def test_read_emit_result_success(tmp_path):
    """_read_emit_result 正确解析合法 JSON。"""
    result_file = tmp_path / "result.json"
    result_file.write_text(json.dumps({
        "keyword": "深度学习",
        "video_ids": [101, 102, 103],
        "n_videos": 3,
        "n_danmaku": 5000,
    }), encoding="utf-8")
    vids, dm = tm._read_emit_result(str(result_file))
    assert vids == [101, 102, 103]
    assert dm == 5000


def test_read_emit_result_missing_file():
    """_read_emit_result 文件不存在返 ([], 0),不抛异常。"""
    vids, dm = tm._read_emit_result("/nonexistent/path/xxx.json")
    assert vids == []
    assert dm == 0


def test_read_emit_result_malformed_json(tmp_path):
    """_read_emit_result 遇到坏 JSON 也返 ([], 0),不抛。"""
    bad = tmp_path / "bad.json"
    bad.write_text("not json {{{", encoding="utf-8")
    vids, dm = tm._read_emit_result(str(bad))
    assert vids == []
    assert dm == 0


def test_read_emit_result_empty_data(tmp_path):
    """_read_emit_result 空 data 段也安全。"""
    f = tmp_path / "empty.json"
    f.write_text("{}", encoding="utf-8")
    vids, dm = tm._read_emit_result(str(f))
    assert vids == []
    assert dm == 0


# ============================================================
# ETA 计算
# ============================================================

def test_compute_eta_no_durations():
    """无完成步骤时 ETA=0。"""
    task = tm.create_task("A")
    assert tm._compute_eta(task) == 0


def test_compute_eta_with_durations():
    """有步骤耗时后,ETA = 平均 * 未完成步骤数。"""
    task = tm.create_task("A")
    task.step_durations = {"cleaner": 30, "word_freq": 60, "wordcloud": 90}
    task.step_index = 3  # 完成了 3 步
    # 平均 = 60,未完成 = 9 - 3 = 6
    # ETA = 360
    assert tm._compute_eta(task) == 360


def test_compute_eta_zero_when_all_done():
    """全部完成时 ETA=0。"""
    task = tm.create_task("A")
    task.step_durations = {f"step{i}": 10 for i in range(9)}
    task.step_index = 9
    assert tm._compute_eta(task) == 0


# ============================================================
# 取消 running 任务(子进程 terminate)
# ============================================================

def test_cancel_running_task_terminates_proc():
    """取消运行中任务时调 proc.terminate()。"""
    task = tm.create_task("A")
    # 模拟 running 状态
    task.status = "processing"

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None  # 进程还活着
    tm._procs[task.task_id] = mock_proc

    result = tm.cancel_task(task.task_id)
    assert result is True
    mock_proc.terminate.assert_called_once()
    mock_proc.wait.assert_called()  # 等了 5s


def test_cancel_running_task_force_kill_after_timeout():
    """terminate 5s 超时后强制 kill。"""
    import subprocess as sp
    task = tm.create_task("A")
    task.status = "processing"

    mock_proc = MagicMock()
    mock_proc.poll.return_value = None
    # 第一次 wait 超时,第二次正常返回
    mock_proc.wait.side_effect = [sp.TimeoutExpired("cmd", 5), 0]
    tm._procs[task.task_id] = mock_proc

    tm.cancel_task(task.task_id)
    mock_proc.terminate.assert_called_once()
    mock_proc.kill.assert_called_once()


def test_cancel_running_task_no_proc_still_succeeds():
    """运行中但 proc 还没注册(竞态)时,cancel 仍返 True(标记 cancelled)。"""
    task = tm.create_task("A")
    task.status = "processing"
    # _procs 中没有此 task_id

    result = tm.cancel_task(task.task_id)
    assert result is True
    assert task.cancelled is True


# ============================================================
# TaskInfo 字段
# ============================================================

def test_taskinfo_default_fields():
    """TaskInfo 默认字段。"""
    t = tm.TaskInfo(task_id="x", keyword="k", max_videos=1)
    assert t.status == "queued"
    assert t.cancelled is False
    assert t.queue_position == 0
    assert t.videos_found == []
    assert t.danmaku_total == 0
    assert t.step_index == 0
    assert t.total_steps == tm.TOTAL_STEPS
    # 新增字段
    assert isinstance(t.logs, type(__import__("collections").deque()))
    assert t.step_durations == {}
    assert t.step_started_at == 0.0
    assert t.eta_seconds == 0


def test_taskinfo_logs_capped_at_200():
    """TaskInfo.logs 是 deque(maxlen=200),超过自动丢弃老的。"""
    t = tm.TaskInfo(task_id="x", keyword="k", max_videos=1)
    for i in range(250):
        t.logs.append(f"line {i}")
    assert len(t.logs) == 200
    # 最早的元素应该是 "line 50"(前 50 被丢弃)
    assert t.logs[0] == "line 50"
    assert t.logs[-1] == "line 249"


# ============================================================
# Pipeline steps 定义
# ============================================================

def test_pipeline_steps_count():
    """PIPELINE_STEPS 共 9 步。"""
    assert len(tm.PIPELINE_STEPS) == 9
    assert tm.TOTAL_STEPS == 9


def test_pipeline_steps_have_required_keys():
    """每个步骤都有 step 和 label。"""
    for step_def in tm.PIPELINE_STEPS:
        assert "step" in step_def
        assert "label" in step_def
        assert step_def["step"]  # 非空
        assert step_def["label"]  # 非空


# ============================================================
# 日志流式收集(_run_step 用 Popen)
# ============================================================

def test_run_step_collects_logs_from_popen(monkeypatch):
    """_run_step 从 Popen.stdout 收集日志到 task.logs。"""
    import subprocess as sp
    from io import StringIO

    # 准备一个有 3 行输出的假 Popen
    fake_output = "[INFO] step1\n[INFO] step2\n[ERROR] failed\n"
    fake_stdout = StringIO(fake_output)
    fake_proc = MagicMock()
    fake_proc.stdout = fake_stdout
    fake_proc.wait.return_value = 0  # rc=0
    fake_proc.returncode = 0
    monkeypatch.setattr(tm.subprocess, "Popen", MagicMock(return_value=fake_proc))

    task = tm.create_task("A")
    ok = tm._run_step(["fake-cmd"], "test_step", {}, task.task_id)

    assert ok is True
    # 3 行应被收集到 logs
    assert len(task.logs) == 3
    assert task.logs[0] == "[INFO] step1"
    assert task.logs[1] == "[INFO] step2"
    assert task.logs[2] == "[ERROR] failed"


def test_run_step_returns_false_on_nonzero_rc(monkeypatch):
    """Popen.wait 返回非 0 时 _run_step 返 False。"""
    from io import StringIO

    fake_proc = MagicMock()
    fake_proc.stdout = StringIO("[ERROR] bad\n")
    fake_proc.wait.return_value = 1
    fake_proc.returncode = 1
    monkeypatch.setattr(tm.subprocess, "Popen", MagicMock(return_value=fake_proc))

    task = tm.create_task("A")
    ok = tm._run_step(["fake"], "test", {}, task.task_id)
    assert ok is False


def test_run_step_cleans_up_procs_dict(monkeypatch):
    """_run_step 完成后从 _procs 移除(task_id 不可见)。"""
    from io import StringIO

    fake_proc = MagicMock()
    fake_proc.stdout = StringIO("")
    fake_proc.wait.return_value = 0
    fake_proc.returncode = 0
    monkeypatch.setattr(tm.subprocess, "Popen", MagicMock(return_value=fake_proc))

    task = tm.create_task("A")
    tm._run_step(["fake"], "test", {}, task.task_id)
    # 完成后 _procs 中不应有该 task
    assert task.task_id not in tm._procs


def test_run_step_timeout_returns_false(monkeypatch):
    """Popen.wait 超时时 _run_step 返 False(terminate 兜底)。"""
    import subprocess as sp
    from io import StringIO

    fake_proc = MagicMock()
    fake_proc.stdout = StringIO("")
    fake_proc.wait.side_effect = sp.TimeoutExpired("cmd", 600)
    monkeypatch.setattr(tm.subprocess, "Popen", MagicMock(return_value=fake_proc))

    task = tm.create_task("A")
    ok = tm._run_step(["fake"], "test", {}, task.task_id)
    assert ok is False
    fake_proc.terminate.assert_called_once()


# ============================================================
# 集成:run_pipeline_background 路径(只测关键状态变化)
# ============================================================

def test_run_pipeline_marks_error_on_crawler_failure(monkeypatch, tmp_path):
    """阶段 0+1 失败时 status=error。"""
    monkeypatch.setattr(tm, "_read_emit_result", lambda p: ([], 0))
    monkeypatch.setattr(tm, "_run_step", lambda cmd, lbl, env, tid: False)

    task = tm.create_task("test_kw")
    task.status = "searching"  # worker 已经把状态改了
    task.started_at = time.time()

    tm.run_pipeline_background(task.task_id)

    assert task.status == "error"
    assert "搜索/爬取失败" in (task.error or "")


def test_run_pipeline_marks_cancelled_when_cancelled_flag(monkeypatch, tmp_path):
    """cancel_task 标志位被设置后,run_pipeline_background 立即返回 cancelled。"""
    monkeypatch.setattr(tm, "_read_emit_result", lambda p: ([], 0))

    # mock _run_step: 第一次调用时把 cancelled 标志设上(模拟用户在 worker 跑阶段 0 时取消)
    def mock_run_step(cmd, lbl, env, tid):
        tm._tasks[tid].cancelled = True
        return True

    monkeypatch.setattr(tm, "_run_step", mock_run_step)

    task = tm.create_task("test")
    task.status = "searching"
    task.cancelled = True  # 预设已取消

    tm.run_pipeline_background(task.task_id)
    assert task.status == "cancelled"


# ============================================================
# 队列并发:50 个任务都入队,无 409
# ============================================================

def test_50_concurrent_tasks_all_accepted():
    """50 个任务全部入队,无拒绝。"""
    for i in range(50):
        task = tm.create_task(f"kw_{i}", max_videos=1)
        assert task.task_id
        # queue_position 严格递增
        assert task.queue_position == i + 1

    # 队列长度 = 50(没 worker 抢占)
    assert len(tm._queue) == 50
    assert len(tm._tasks) == 50


# ============================================================
# 持久化(MySQL.search_task)
# ============================================================
class TestPersistence:
    def test_create_task_calls_save_insert(self, monkeypatch):
        """create_task 应触发 _save_task_insert。"""
        called = []
        monkeypatch.setattr(tm, "_save_task_insert",
                            lambda task: called.append(task.task_id))
        task = tm.create_task("kw1", max_videos=3)
        assert called == [task.task_id]

    def test_update_task_calls_save_on_persist_fields(self, monkeypatch):
        """_update_task 改 status 时,_save_task_update 被调。"""
        called = []
        monkeypatch.setattr(tm, "_save_task_update",
                            lambda tid: called.append(tid))
        task = tm.create_task("kw")
        tm._update_task(task.task_id, status="searching", started_at=time.time())
        assert task.task_id in called

    def test_update_task_skips_save_on_runtime_fields(self, monkeypatch):
        """_update_task 仅改 runtime 字段(step / step_index)时,不应调 _save_task_update。"""
        called = []
        monkeypatch.setattr(tm, "_save_task_update",
                            lambda tid: called.append(tid))
        task = tm.create_task("kw")
        tm._update_task(task.task_id, step="cleaner", step_index=2)
        assert called == []  # step / step_index 不在 _PERSIST_FIELDS

    def test_load_all_tasks_marks_running_as_error(self, monkeypatch):
        """模拟 MySQL 返回 2 行(1 done + 1 running),
        running 的应被改为 error + UPDATE 写回。"""
        from datetime import datetime

        # 准备假 MySQL 返回数据
        fake_rows = [
            {
                "task_id": "tid-done", "keyword": "kw1", "max_videos": 5,
                "status": "done", "videos_found": "[123,456]",
                "danmaku_total": 100, "error": None,
                "created_at": datetime.fromtimestamp(1_700_000_000),
                "started_at": datetime.fromtimestamp(1_700_000_010),
                "finished_at": datetime.fromtimestamp(1_700_000_100),
            },
            {
                "task_id": "tid-run", "keyword": "kw2", "max_videos": 3,
                "status": "crawling", "videos_found": None,
                "danmaku_total": 0, "error": None,
                "created_at": datetime.fromtimestamp(1_700_000_200),
                "started_at": datetime.fromtimestamp(1_700_000_210),
                "finished_at": None,
            },
        ]

        # patch DB cursor 返回 fake_rows
        from contextlib import contextmanager
        @contextmanager
        def _fake_cur():
            mock = MagicMock()
            mock.fetchall.return_value = fake_rows
            yield mock

        import api.db as db_mod
        monkeypatch.setattr(db_mod, "mysql_cursor", _fake_cur)

        # 还要把 _save_task_update 设为 no-op 计数(running 任务被改 error 后会 UPDATE)
        updated = []
        monkeypatch.setattr(tm, "_save_task_update",
                            lambda tid: updated.append(tid))

        # 真正调被测函数(取消 reset_state 的 no-op patch)
        monkeypatch.setattr(tm, "_load_all_tasks",
                            tm.__dict__.get("_load_all_tasks_real")
                            or tm._load_all_tasks)

        tm._load_all_tasks()

        # 验证: done 任务原样恢复
        done_t = tm.get_task("tid-done")
        assert done_t is not None
        assert done_t.status == "done"
        assert done_t.videos_found == [123, 456]
        assert done_t.danmaku_total == 100

        # 验证: running 任务被改为 error
        run_t = tm.get_task("tid-run")
        assert run_t is not None
        assert run_t.status == "error"
        assert "restart" in (run_t.error or "")
        # 而且 _save_task_update 被调写回 error
        assert "tid-run" in updated
