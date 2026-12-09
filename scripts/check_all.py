"""一键连通性检查：Kafka / MySQL / PostgreSQL / HDFS / Spark / Flink。

用法：
    conda activate bigsys
    python scripts/check_all.py

返回 0 = 全部通过；非 0 = 至少一个失败。
"""
from __future__ import annotations

import sys
import socket
import urllib.request
import urllib.error
import json as _json
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable

# 让脚本可直接 `python scripts/check_all.py` 运行
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent.parent))
import config  # noqa: E402


GREEN = "\033[32m"
RED = "\033[31m"
YELLOW = "\033[33m"
BOLD = "\033[1m"
RESET = "\033[0m"


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str = ""
    extras: dict = field(default_factory=dict)


def _tcp_open(host: str, port: int, timeout: float = 3.0) -> tuple[bool, str]:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, f"TCP {host}:{port} reachable"
    except Exception as e:
        return False, f"TCP {host}:{port} failed: {e}"


# ---------- 6 个端点 ----------
def check_kafka() -> CheckResult:
    host, port = config.KAFKA_BOOTSTRAP.split(":")
    ok, msg = _tcp_open(host, int(port))
    if not ok:
        return CheckResult("Kafka", False, msg)
    try:
        from kafka import KafkaAdminClient
        admin = KafkaAdminClient(bootstrap_servers=config.KAFKA_BOOTSTRAP, client_id="check")
        topics = admin.list_topics()
        admin.close()
        return CheckResult("Kafka", True,
                           f"bootstrap={config.KAFKA_BOOTSTRAP}",
                           {"topics": list(topics)[:8]})
    except Exception as e:
        return CheckResult("Kafka", False, f"admin client error: {e}")


def check_mysql() -> CheckResult:
    host, port = config.MYSQL_HOST, config.MYSQL_PORT
    ok, msg = _tcp_open(host, port)
    if not ok:
        return CheckResult("MySQL", False, msg)
    try:
        import pymysql
        conn = pymysql.connect(host=host, port=port, user=config.MYSQL_USER,
                               password=config.MYSQL_PASSWORD, connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute("SELECT VERSION()")
            ver = cur.fetchone()[0]
            cur.execute("SHOW DATABASES")
            dbs = [r[0] for r in cur.fetchall()]
        conn.close()
        return CheckResult("MySQL", True, f"version={ver}",
                           {"databases": dbs, "target_db_exists": config.MYSQL_DB in dbs})
    except Exception as e:
        return CheckResult("MySQL", False, f"connect error: {e}")


def check_postgres() -> CheckResult:
    ok, msg = _tcp_open(config.PG_HOST, config.PG_PORT)
    if not ok:
        return CheckResult("PostgreSQL", False, msg)
    try:
        import psycopg2
        conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                                user=config.PG_USER, password=config.PG_PASSWORD,
                                dbname=config.PG_DB, connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute("SELECT version()")
            ver = cur.fetchone()[0]
            cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public'")
            tabs = [r[0] for r in cur.fetchall()]
        conn.close()
        return CheckResult("PostgreSQL", True, ver[:60],
                           {"tables": tabs})
    except Exception as e:
        return CheckResult("PostgreSQL", False, f"connect error: {e}")


def check_hdfs() -> CheckResult:
    # namenode RPC = 9000
    ok_rpc, msg_rpc = _tcp_open("localhost", 9000)
    if not ok_rpc:
        return CheckResult("HDFS", False, msg_rpc)
    # 通过 WebHDFS REST 探活
    try:
        url = f"{config.HDFS_WEBUI}/webhdfs/v1/?op=GETFILESTATUS&user.name=root"
        with urllib.request.urlopen(url, timeout=3) as r:
            data = _json.loads(r.read().decode())
        return CheckResult("HDFS", True,
                           f"namenode RPC OK, WebHDFS status={data.get('FileStatus', {}).get('type', '?')}")
    except urllib.error.HTTPError as e:
        # 404/200 都算通（root path 状态）
        if e.code in (200, 404, 500):
            return CheckResult("HDFS", True, f"namenode WebHDFS HTTP {e.code}")
        return CheckResult("HDFS", False, f"WebHDFS HTTP {e.code}: {e.reason}")
    except Exception as e:
        return CheckResult("HDFS", False, f"WebHDFS error: {e}")


def check_spark() -> CheckResult:
    # Master RPC = 7077; 宿主机启动时绑在 127.0.1.1 而非 0.0.0.0，所以用 hostname `mpc`
    master_host = config.SPARK_MASTER.split("//")[1].split(":")[0]
    master_port = int(config.SPARK_MASTER.split(":")[-1])
    ok_rpc, msg_rpc = _tcp_open(master_host, master_port)
    if not ok_rpc:
        return CheckResult("Spark", False, f"{msg_rpc}（master={config.SPARK_MASTER}）")
    try:
        url = f"{config.SPARK_MASTER_WEBUI}/json/"
        with urllib.request.urlopen(url, timeout=3) as r:
            data = _json.loads(r.read().decode())
        workers = data.get("workers", [])
        return CheckResult("Spark", True,
                           f"master={config.SPARK_MASTER}, workers={len(workers)}",
                           {"status": data.get("status"),
                            "alive_workers": [w.get("id") for w in workers]})
    except Exception as e:
        return CheckResult("Spark", False, f"WebUI error: {e}")


def check_flink() -> CheckResult:
    try:
        url = f"{config.FLINK_REST}/overview"
        with urllib.request.urlopen(url, timeout=3) as r:
            data = _json.loads(r.read().decode())
        return CheckResult("Flink", True,
                           f"flink-version={data.get('flink-version')}, "
                           f"taskmanagers={data.get('taskmanagers')}",
                           {"slots_available": f"{data.get('slots-available')}/{data.get('slots-total')}",
                            "jobs_running": data.get("jobs-running"),
                            "jobs_failed": data.get("jobs-failed")})
    except Exception as e:
        return CheckResult("Flink", False, f"REST error: {e}")


CHECKS: list[Callable[[], CheckResult]] = [
    check_kafka, check_mysql, check_postgres, check_hdfs, check_spark, check_flink,
]


def main() -> int:
    print(f"{BOLD}== bigsys 连通性检查 =={RESET}")
    print(f"项目根：{config.PROJECT_ROOT}\n")

    results: list[CheckResult] = []
    for c in CHECKS:
        r = c()
        results.append(r)
        tag = f"{GREEN}✓{RESET}" if r.ok else f"{RED}✗{RESET}"
        print(f"  {tag} {BOLD}{r.name:<12}{RESET}  {r.detail}")
        for k, v in r.extras.items():
            print(f"           {YELLOW}{k}{RESET}: {v}")
        print()

    n_ok = sum(1 for r in results if r.ok)
    n_total = len(results)
    if n_ok == n_total:
        print(f"{GREEN}{BOLD}ALL {n_total}/{n_total} PASSED{RESET}")
        return 0
    print(f"{RED}{BOLD}{n_total - n_ok}/{n_total} FAILED{RESET}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
