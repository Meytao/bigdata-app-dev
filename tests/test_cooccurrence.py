"""spark_jobs/cooccurrence.py 集成测试。

跑真实的 Spark 作业,验证三个交付物:
  1. subprocess 跑 `python -m spark_jobs.cooccurrence --min-count 1` 退出 0
  2. 跑完后 PG entity_cooccurrence COUNT > 0
  3. /home/user/bigsys/data/kg_csv/edges_cooccur.csv 文件存在
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psycopg2
import pytest

ROOT = Path(__file__).resolve().parent.parent
PY = "/opt/conda/envs/bigsys/bin/python"


def _pg_connect():
    return psycopg2.connect(
        host=os.getenv("PG_HOST", "localhost"),
        port=int(os.getenv("PG_PORT", "5432")),
        user=os.getenv("PG_USER", "myuser"),
        password=os.getenv("PG_PASSWORD", "your_password"),
        dbname=os.getenv("PG_DB", "mydb"),
    )


class TestCooccurrence:
    """spark_jobs.cooccurrence 端到端集成测试。"""

    def test_run_subprocess(self):
        """subprocess 跑 `python -m spark_jobs.cooccurrence --min-count 1` 退出 0。"""
        env = os.environ.copy()
        # 共现作业只读 PG,不需 PySpark 环境变量(它走的是本地模式 + JDBC 读 PG)
        result = subprocess.run(
            [PY, "-m", "spark_jobs.cooccurrence", "--min-count", "1"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=600,
        )
        # 打印尾部方便排查(失败时尤其有用)
        if result.returncode != 0:
            print("---- stdout tail ----")
            print(result.stdout[-2000:])
            print("---- stderr tail ----")
            print(result.stderr[-2000:])
        assert result.returncode == 0, (
            f"cooccurrence exited {result.returncode}\n"
            f"stderr: {result.stderr[-1000:]}"
        )

    def test_pg_table(self):
        """跑完后查 PG entity_cooccurrence COUNT > 0。"""
        with _pg_connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM entity_cooccurrence")
                (n,) = cur.fetchone()
        assert n > 0, f"entity_cooccurrence 应有行,实际 {n}"

    def test_edges_csv(self):
        """/home/user/bigsys/data/kg_csv/edges_cooccur.csv 存在。"""
        csv_path = ROOT / "data" / "kg_csv" / "edges_cooccur.csv"
        assert csv_path.exists(), f"缺少 CSV: {csv_path}"
        # 至少要有表头
        assert csv_path.stat().st_size > 0, f"CSV 为空: {csv_path}"


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
