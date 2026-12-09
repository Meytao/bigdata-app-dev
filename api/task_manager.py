"""异步任务管理:关键词搜索 + 爬取 + 全量流水线(FIFO 队列模式)。

用法(在 FastAPI 端点中):
    from api.task_manager import (
        create_task, get_task, list_tasks, get_active_task,
        get_queued_tasks, cancel_task, run_pipeline_background,
    )

    task = create_task("深度学习", max_videos=5)
    # worker 已在模块导入时启动;create_task 立即返回,不阻塞
    return SearchCrawlResponse(task_id=task.task_id, status=task.status, ...)

状态机:
    queued → searching → crawling → processing → done
                                          ↘ error
                          ↘ cancelled (queued/running 都可取消)
"""
from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

# 确保项目根在 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

log = logging.getLogger("api.task_manager")

# ---- Python 解释器路径 ----
_CONDA_PYTHON = "/opt/conda/envs/bigsys/bin/python"
_PROJECT_ROOT = config.PROJECT_ROOT

# ---- 处理流水线步骤定义 ----
PIPELINE_STEPS = [
    {"step": "cleaner",          "label": "数据清洗"},
    {"step": "word_freq",        "label": "词频统计"},
    {"step": "wordcloud",        "label": "词云生成"},
    {"step": "keyword_extract",  "label": "TF-IDF 关键词"},
    {"step": "textrank",         "label": "TextRank 关键词"},
    {"step": "danmaku_trend",    "label": "弹幕趋势"},
    {"step": "ner_sentiment",    "label": "NER + 情感分析"},
    {"step": "cooccurrence",     "label": "实体共现"},
    {"step": "neo4j",            "label": "知识图谱装载"},
]

TOTAL_STEPS = len(PIPELINE_STEPS)

# 状态常量
TERMINAL_STATUSES = {"done", "error", "cancelled"}
RUNNING_STATUSES = {"searching", "crawling", "processing"}

# ---- 全局状态 ----
_tasks: dict[str, "TaskInfo"] = {}
_lock = threading.Lock()
_queue: deque[str] = deque()                       # FIFO 队列,存 task_id
_procs: dict[str, subprocess.Popen] = {}           # 当前在跑的子进程
_currently_running_id: str | None = None
_worker_started = False

# 持久化到 MySQL.search_task 的字段(其他字段是 runtime,不存)
_PERSIST_FIELDS = ("status", "videos_found", "danmaku_total", "error",
                   "started_at", "finished_at")


@dataclass
class TaskInfo:
    task_id: str
    keyword: str
    max_videos: int
    status: str = "queued"           # queued | searching | crawling | processing | done | error | cancelled
    step: str = ""
    step_index: int = 0
    total_steps: int = TOTAL_STEPS
    videos_found: list[int] = field(default_factory=list)
    danmaku_total: int = 0
    queue_position: int = 0          # 0 = 在跑/完成;>0 = 排队中
    cancelled: bool = False
    error: str | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    # 进度可视化字段
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=200))
    step_durations: dict[str, float] = field(default_factory=dict)
    step_started_at: float = 0.0
    eta_seconds: int = 0


# ============================================================
# 任务管理 API
# ============================================================

# ============================================================
# MySQL.search_task 持久化(spec §3.1 §5)
# 失败 → log warning 不抛(避免 worker 死循环)
# ============================================================

def _datetime_or_none(epoch: float):
    """epoch float → datetime;0 → None。"""
    if not epoch:
        return None
    from datetime import datetime
    return datetime.fromtimestamp(epoch)


def _save_task_insert(task: "TaskInfo") -> None:
    """INSERT 一行(在 create_task 末尾调)。"""
    try:
        from api.db import mysql_cursor
        with mysql_cursor() as cur:
            cur.execute(
                """
                INSERT INTO search_task
                    (task_id, keyword, max_videos, status,
                     videos_found, danmaku_total, error,
                     created_at, started_at, finished_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    task.task_id, task.keyword, task.max_videos, task.status,
                    json.dumps(list(task.videos_found)) if task.videos_found else None,
                    task.danmaku_total, task.error,
                    _datetime_or_none(task.created_at),
                    _datetime_or_none(task.started_at),
                    _datetime_or_none(task.finished_at),
                ),
            )
    except Exception as e:
        log.warning("[persist] INSERT 失败 task_id=%s: %s", task.task_id, e)


def _save_task_update(task_id: str) -> None:
    """UPDATE 当前 task 的持久化字段(_update_task 在改 _PERSIST_FIELDS 字段时调)。"""
    task = _tasks.get(task_id)
    if task is None:
        return
    try:
        from api.db import mysql_cursor
        with mysql_cursor() as cur:
            cur.execute(
                """
                UPDATE search_task
                SET status = %s,
                    videos_found = %s,
                    danmaku_total = %s,
                    error = %s,
                    started_at = %s,
                    finished_at = %s
                WHERE task_id = %s
                """,
                (
                    task.status,
                    json.dumps(list(task.videos_found)) if task.videos_found else None,
                    task.danmaku_total, task.error,
                    _datetime_or_none(task.started_at),
                    _datetime_or_none(task.finished_at),
                    task_id,
                ),
            )
    except Exception as e:
        log.warning("[persist] UPDATE 失败 task_id=%s: %s", task_id, e)


def _load_all_tasks() -> None:
    """模块启动时调:从 MySQL.search_task 恢复历史任务。

    - 终态(done/error/cancelled): 原样填回 _tasks(只读,不重跑)
    - 在飞态(queued/searching/crawling/processing): 标为 error,UPDATE 写回
      原因: uvicorn 重启时子进程已死,队列上下文也丢

    失败 → log warning 不抛(模块仍可启动,只是无历史)。
    """
    try:
        from api.db import mysql_cursor
        with mysql_cursor() as cur:
            cur.execute(
                """
                SELECT task_id, keyword, max_videos, status, videos_found,
                       danmaku_total, error, created_at, started_at, finished_at
                FROM search_task
                ORDER BY created_at DESC
                LIMIT 100
                """
            )
            rows = cur.fetchall()
    except Exception as e:
        log.warning("[persist] _load_all_tasks 失败(可能表不存在): %s", e)
        return

    n_restored = 0
    n_marked_err = 0
    for row in rows:
        vids = []
        raw_vids = row.get("videos_found")
        if raw_vids:
            try:
                vids = json.loads(raw_vids) if isinstance(raw_vids, str) else raw_vids
            except Exception:
                vids = []

        task = TaskInfo(
            task_id=row["task_id"],
            keyword=row["keyword"],
            max_videos=int(row["max_videos"]),
            status=row["status"],
            videos_found=list(vids),
            danmaku_total=int(row["danmaku_total"] or 0),
            error=row.get("error"),
            created_at=row["created_at"].timestamp() if row.get("created_at") else 0.0,
            started_at=row["started_at"].timestamp() if row.get("started_at") else 0.0,
            finished_at=row["finished_at"].timestamp() if row.get("finished_at") else 0.0,
        )

        # 非终态 → 标 error
        if task.status not in TERMINAL_STATUSES:
            task.status = "error"
            task.error = "uvicorn restart 时丢失(子进程已退出/队列重排)"
            task.finished_at = time.time()
            with _lock:
                _tasks[task.task_id] = task
            _save_task_update(task.task_id)
            n_marked_err += 1
        else:
            with _lock:
                _tasks[task.task_id] = task
            n_restored += 1

    log.info("[persist] 恢复 %d 个历史任务(其中 %d 个在飞被标为 error)",
             n_restored + n_marked_err, n_marked_err)


# 保留真实实现的引用,供测试取消 reset_state 的 no-op patch 后使用
_load_all_tasks_real = _load_all_tasks


def _recompute_queue_positions() -> None:
    """重新计算所有任务的 queue_position(从 1 开始,正在跑的算 0)。"""
    # 队列中的任务 queue_position 从 1 开始递增
    for idx, tid in enumerate(_queue, start=1):
        t = _tasks.get(tid)
        if t and t.status not in TERMINAL_STATUSES:
            t.queue_position = idx
    # 正在跑的任务 queue_position = 0(已经在跑了,不再算排队)
    if _currently_running_id:
        t = _tasks.get(_currently_running_id)
        if t:
            t.queue_position = 0


def create_task(keyword: str, max_videos: int = 10) -> TaskInfo:
    """创建新任务并入队。FIFO 队列模式,永不拒绝。

    首次调用时启动单 worker 线程,后续任务依次出队执行。
    同时写一行到 MySQL.search_task(失败仅 log,不抛)。
    """
    global _worker_started
    if not _worker_started:
        _start_worker()
        _worker_started = True

    with _lock:
        task_id = uuid.uuid4().hex[:12]
        # 排队位置 = 当前在跑 1 + 队列长度
        base = 1 if _currently_running_id else 0
        pos = base + len(_queue) + 1
        task = TaskInfo(
            task_id=task_id,
            keyword=keyword,
            max_videos=max_videos,
            status="queued",
            queue_position=pos,
        )
        _tasks[task_id] = task
        _queue.append(task_id)
        log.info("[create] 任务 %s 入队(位置 %d,关键词=%s)", task_id, pos, keyword)
    # 释放锁后再写 MySQL(可能慢)
    _save_task_insert(task)
    return task


def get_task(task_id: str) -> TaskInfo | None:
    return _tasks.get(task_id)


def list_tasks() -> list[TaskInfo]:
    """返回所有任务的列表(用于 /api/search/active 端点)。"""
    with _lock:
        return list(_tasks.values())


def get_active_task() -> TaskInfo | None:
    """返回当前正在跑的任务(若无则 None)。"""
    with _lock:
        if _currently_running_id:
            return _tasks.get(_currently_running_id)
        return None


def get_queued_tasks() -> list[TaskInfo]:
    """返回队列中所有任务(状态非终态)。"""
    with _lock:
        result = []
        for tid in _queue:
            t = _tasks.get(tid)
            if t and t.status not in TERMINAL_STATUSES:
                result.append(t)
        return result


def _update_task(task_id: str, **kwargs) -> None:
    """线程安全更新 TaskInfo 字段。若改了持久化字段则同步 MySQL。"""
    with _lock:
        task = _tasks.get(task_id)
        if task is not None:
            for k, v in kwargs.items():
                setattr(task, k, v)
    # 锁外写 MySQL(可能慢);仅在改了持久化字段时写
    if task is not None and set(kwargs) & set(_PERSIST_FIELDS):
        _save_task_update(task_id)


def cancel_task(task_id: str) -> bool:
    """取消任务。返回 True 表示成功发起取消。

    - queued 状态:直接从队列移除,标 cancelled(不杀子进程)
    - running 状态:terminate 子进程;run_pipeline_background 会在下个检查点
      检测 cancelled 标志后退出
    """
    with _lock:
        task = _tasks.get(task_id)
        if task is None or task.status in TERMINAL_STATUSES:
            return False

        if task.status == "queued":
            # 排队中:直接从队列移除
            try:
                _queue.remove(task_id)
            except ValueError:
                pass
            task.status = "cancelled"
            task.cancelled = True
            task.finished_at = time.time()
            task.queue_position = 0
            _recompute_queue_positions()
            log.info("[cancel] 任务 %s 从队列移除(关键词=%s)", task_id, task.keyword)
            return True

        # running 状态:terminate 子进程
        task.cancelled = True
        proc = _procs.get(task_id)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=2)
                log.info("[cancel] 任务 %s 子进程已终止", task_id)
            except Exception as e:
                log.error("[cancel] 终止失败: %s", e)
        # status 会在 run_pipeline_background 的下一次检查点设 cancelled
        return True


# ============================================================
# Worker 线程
# ============================================================

def _start_worker() -> None:
    """启动单 worker 线程(模块级,只调一次)。"""
    t = threading.Thread(target=_worker_loop, daemon=True, name="task-worker")
    t.start()
    log.info("[task_manager] worker 线程启动")


def _worker_loop() -> None:
    """单 worker 循环:popleft → run_pipeline_background → 循环。"""
    global _currently_running_id
    while True:
        with _lock:
            if not _queue:
                # 队列空,短暂 sleep 避免忙等
                pass
            else:
                task_id = _queue.popleft()
                _currently_running_id = task_id
                task = _tasks.get(task_id)
                if task and task.status == "queued":
                    task.status = "searching"
                    task.started_at = time.time()
                _recompute_queue_positions()

        if _currently_running_id is None and not _queue:
            time.sleep(0.5)
            continue

        # 取出任务后释放锁,跑 pipeline
        if _currently_running_id is None:
            continue

        task_id = _currently_running_id
        try:
            run_pipeline_background(task_id)
        except Exception as e:
            log.exception("[worker] 任务 %s 异常: %s", task_id, e)
            _update_task(task_id, status="error", error=str(e),
                         finished_at=time.time())
        finally:
            with _lock:
                _currently_running_id = None
            _recompute_queue_positions()


# ============================================================
# 流水线执行
# ============================================================

def _run_step(cmd: list[str], step_label: str, env: dict, task_id: str) -> bool:
    """用 Popen 跑子进程,实时收集日志到 task.logs。

    返回 True 表示成功(rc=0)。
    """
    log.info("[pipeline] 开始: %s → %s", step_label, " ".join(cmd))

    proc = subprocess.Popen(
        cmd,
        cwd=_PROJECT_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,  # 合并到 stdout
        text=True,
        bufsize=1,
    )
    _procs[task_id] = proc

    def _read_logs() -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                line = line.rstrip()
                if not line:
                    continue
                with _lock:
                    task = _tasks.get(task_id)
                    if task is not None and not task.cancelled:
                        task.logs.append(line)
        except Exception:
            pass
        finally:
            try:
                if proc.stdout:
                    proc.stdout.close()
            except Exception:
                pass

    t_reader = threading.Thread(target=_read_logs, daemon=True)
    t_reader.start()

    try:
        try:
            rc = proc.wait(timeout=600)
        except subprocess.TimeoutExpired:
            proc.terminate()
            log.error("[pipeline] %s 超时 (600s)", step_label)
            return False
    finally:
        t_reader.join(timeout=2)
        _procs.pop(task_id, None)

    if proc.returncode != 0:
        log.error("[pipeline] %s 失败 (rc=%d)", step_label, proc.returncode)
        return False
    log.info("[pipeline] %s 完成", step_label)
    return True


def _compute_eta(task: TaskInfo) -> int:
    """估算剩余秒数 = 已完成步骤平均耗时 × 未完成步骤数。"""
    completed = list(task.step_durations.values())
    if not completed:
        return 0
    avg = sum(completed) / len(completed)
    remaining = TOTAL_STEPS - task.step_index
    return max(0, int(avg * remaining))


def _read_emit_result(path: str) -> tuple[list[int], int]:
    """读 emit-result JSON。失败返 ([], 0)。"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        vids = [int(x) for x in data.get("video_ids", [])]
        dm = int(data.get("n_danmaku", 0))
        return vids, dm
    except Exception as e:
        log.warning("[emit-result] 读取 %s 失败: %s", path, e)
        return [], 0


def run_pipeline_background(task_id: str) -> None:
    """后台执行:搜索 + 爬弹幕 + 9 步处理流水线。

    由 worker 线程调用,不阻塞。
    """
    task = get_task(task_id)
    if task is None:
        return

    env = os.environ.copy()
    env["PYSPARK_DRIVER_PYTHON"] = _CONDA_PYTHON
    env["PYSPARK_PYTHON"] = _CONDA_PYTHON

    keyword = task.keyword
    max_videos = task.max_videos

    # emit-result 临时文件
    result_path = Path(tempfile.gettempdir()) / f"bigsys-search-{task_id}.json"
    if result_path.exists():
        try:
            result_path.unlink()
        except Exception:
            pass

    try:
        # 阶段 0+1: 搜索 + 爬弹幕
        _update_task(task_id, status="crawling", step="search_crawl",
                     step_index=0, step_started_at=time.time())

        pipeline_cmd = [
            _CONDA_PYTHON, "-m", "crawler.pipeline",
            "--keyword", keyword,
            "--max-results", str(max_videos),
            "--limit", str(max_videos),
            "--workers", "3",
            "--no-filter",
            "--emit-result", str(result_path),
        ]

        step_start = time.time()
        ok = _run_step(pipeline_cmd, "搜索 & 爬取弹幕", env, task_id)
        duration = time.time() - step_start

        if task.cancelled:
            _update_task(task_id, status="cancelled", finished_at=time.time())
            return

        if not ok:
            # 检查日志判断是否是风控
            with _lock:
                task = _tasks.get(task_id)
                recent_logs = list(task.logs)[-20:] if task else []
            log_text = "\n".join(recent_logs)
            if "风控" in log_text or "DOCTYPE" in log_text or "非 JSON" in log_text:
                error_msg = (
                    "B 站搜索 API 触发风控(返回 HTML 而非 JSON)。\n"
                    "可能原因:cookie 限流 / SESSDATA 失效 / IP 风控。\n"
                    "建议:1) 等待 5-10 分钟重试  2) 刷新 .env 里的 SESSDATA  3) 换网络"
                )
            else:
                error_msg = "搜索/爬取失败,请查看后端日志"
            _update_task(task_id, status="error",
                         error=error_msg,
                         finished_at=time.time())
            return

        # 读 emit-result
        video_ids, danmaku_total = _read_emit_result(str(result_path))
        _update_task(task_id, videos_found=video_ids, danmaku_total=danmaku_total,
                     step_durations={"search_crawl": duration})

        # 阶段 2-10: 9 步处理流水线
        _update_task(task_id, status="processing")

        steps = [
            ([_CONDA_PYTHON, "-m", "flink_jobs.cleaner", "--mode", "batch"], "cleaner"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.word_freq"], "word_freq"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.wordcloud"], "wordcloud"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.keyword_extract"], "keyword_extract"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.textrank_keywords"], "textrank"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.danmaku_trend"], "danmaku_trend"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.ner_sentiment", "--mode", "full"], "ner_sentiment"),
            ([_CONDA_PYTHON, "-m", "spark_jobs.cooccurrence"], "cooccurrence"),
            ([_CONDA_PYTHON, "scripts/neo4j_incremental.py"], "neo4j"),
        ]

        for i, (cmd, step_key) in enumerate(steps):
            if task.cancelled:
                _update_task(task_id, status="cancelled", finished_at=time.time())
                return

            step_def = PIPELINE_STEPS[i]
            step_start = time.time()
            _update_task(task_id, step=step_def["step"],
                         step_index=i + 1, step_started_at=step_start)

            if not _run_step(cmd, step_def["label"], env, task_id):
                if task.cancelled:
                    _update_task(task_id, status="cancelled",
                                 finished_at=time.time())
                else:
                    _update_task(task_id, status="error",
                                 error=f"步骤 '{step_def['label']}' 失败,请查看后端日志",
                                 finished_at=time.time())
                return

            # 记录步骤耗时 + 计算 ETA
            duration = time.time() - step_start
            with _lock:
                task.step_durations[step_def["step"]] = duration
                eta = _compute_eta(task)
            _update_task(task_id, eta_seconds=eta)

        # 全部完成
        _update_task(task_id, status="done", step="完成",
                     step_index=TOTAL_STEPS, eta_seconds=0,
                     finished_at=time.time())
        log.info("[pipeline] 任务 %s 全部完成!", task_id)

    except Exception as e:
        log.exception("[pipeline] 任务 %s 异常", task_id)
        _update_task(task_id, status="error", error=str(e),
                     finished_at=time.time())
    finally:
        # 清理临时文件
        if result_path.exists():
            try:
                result_path.unlink()
            except Exception:
                pass


# ============================================================
# 模块启动时:从 MySQL 恢复历史任务
# ============================================================
# 注意:测试通过 reset_state fixture 已 patch 为 no-op,这里直接调安全
_load_all_tasks()
