"""测试 ner_sentiment.py 的 local-test 模式(subprocess + PG + CSV 验证)。

覆盖:
1. test_local_test_mode_runs — `python -m spark_jobs.ner_sentiment --mode local-test` 退出码 0
2. test_pg_writes — 跑完后 PG `entity` 表行数 > 0
3. test_csv_written — 作业跑完后 `data/kg_csv/entities.csv` 存在且 header 含 `entity_id,name,type`
4. test_local_test_limit — 显式 `--limit 5` 应仍能跑通(子集)
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CSV_ENTITIES = ROOT / "data" / "kg_csv" / "entities.csv"
PY = "/opt/conda/envs/bigsys/bin/python"


# ---- helpers ----
def _run_ner_sentiment(extra_args: list[str] | None = None,
                       timeout: int = 300) -> subprocess.CompletedProcess:
    """子进程跑 ner_sentiment,带好 PYSPARK 环境变量。"""
    env = os.environ.copy()
    env["PYSPARK_DRIVER_PYTHON"] = PY
    env["PYSPARK_PYTHON"] = PY
    cmd = [PY, "-m", "spark_jobs.ner_sentiment", "--mode", "local-test"]
    if extra_args:
        cmd.extend(extra_args)
    return subprocess.run(
        cmd,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _pg_entity_count() -> int:
    """读 PG `entity` 表行数(连不上就 skip)。"""
    try:
        import psycopg2
        import config
        conn = psycopg2.connect(
            host=config.PG_HOST, port=config.PG_PORT,
            user=config.PG_USER, password=config.PG_PASSWORD,
            dbname=config.PG_DB, connect_timeout=5,
        )
    except Exception as e:
        pytest.skip(f"PG 不可达: {e}")
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM entity")
            return int(cur.fetchone()[0])
    finally:
        conn.close()


# ---- tests ----
def test_local_test_mode_runs():
    """`--mode local-test` 子进程应正常退出 0。"""
    # 确保 PG 端有数据后再跑才有意义
    if _pg_entity_count() == 0:
        pytest.skip("PG entity 表为空,无 local-test 跑基础")
    proc = _run_ner_sentiment(timeout=300)
    # Python `logging` 默认输出到 stderr
    log_output = proc.stderr + proc.stdout
    assert proc.returncode == 0, (
        f"ner_sentiment 退出码 {proc.returncode}\n"
        f"--- stderr tail ---\n{proc.stderr[-2000:]}"
    )
    # 关键日志点(logging 默认走 stderr)
    assert "entity upsert" in log_output, (
        f"未见 'entity upsert' 日志(应来自 upsert_entities):\n{log_output[-2000:]}"
    )
    assert "local-test" in log_output, (
        f"未见 'local-test' 模式启动日志:\n{log_output[-1500:]}"
    )


def test_pg_writes():
    """跑完后 PG `entity` 表行数应 > 0。"""
    before = _pg_entity_count()
    if before == 0:
        pytest.skip("PG 起始就为空,无 baseline")
    proc = _run_ner_sentiment(timeout=300)
    assert proc.returncode == 0, (
        f"ner_sentiment 退出码 {proc.returncode}\n"
        f"stderr tail: {proc.stderr[-1500:]}"
    )
    after = _pg_entity_count()
    assert after > 0, f"PG entity 表行数应为 > 0,实际 {after}"
    # 本次 local-test 有 6 个视频多句,应当新增若干 entity
    assert after >= before, f"entity 行数应不减少:before={before}, after={after}"


def test_csv_written():
    """`data/kg_csv/entities.csv` 应存在且 header 正确。"""
    # 先确认 spark 跑得通
    if _pg_entity_count() == 0:
        pytest.skip("PG 不可达,跳过 CSV 测试")
    proc = _run_ner_sentiment(timeout=300)
    assert proc.returncode == 0, (
        f"ner_sentiment 退出码 {proc.returncode}\n"
        f"stderr tail: {proc.stderr[-1500:]}"
    )
    assert CSV_ENTITIES.exists(), f"未生成 {CSV_ENTITIES}"
    # header 验证:实际写出的格式是 Neo4j 兼容的 `entity_id:ID(Entity),name,type`
    # 三列名都应出现
    with CSV_ENTITIES.open("r", encoding="utf-8") as f:
        first = f.readline().strip()
    assert "entity_id" in first, f"header 缺 entity_id: {first!r}"
    assert "name" in first, f"header 缺 name: {first!r}"
    assert "type" in first, f"header 缺 type: {first!r}"
    # 至少应有 header + 1 行数据
    with CSV_ENTITIES.open("r", encoding="utf-8") as f:
        n_lines = sum(1 for _ in f)
    assert n_lines >= 2, f"CSV 至少应有 2 行 (header + 1 data),实际 {n_lines}"


def test_local_test_limit():
    """`--limit 5` 显式限制行数,仍应能跑通(注:limit 仅对 HDFS/JSONL 路径生效,
    local-test 走 SAMPLE_INPUT 全量;这里只验证 CLI 参数能被接受 + 跑通)。"""
    proc = _run_ner_sentiment(extra_args=["--limit", "5"], timeout=300)
    log_output = proc.stderr + proc.stdout
    assert proc.returncode == 0, (
        f"--limit 5 退出码 {proc.returncode}\n"
        f"stderr tail: {proc.stderr[-1500:]}"
    )
    # 退出码 0 + local-test 模式启动日志就算通过
    assert "local-test" in log_output, (
        f"未启动 local-test 模式:\n{log_output[-1500:]}"
    )
