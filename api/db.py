"""数据库连接层：PG（分析结果）+ MySQL（视频元数据）。"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

import pymysql
import pymysql.cursors
import psycopg2
import psycopg2.extras


# ---------- PG ----------
def get_pg_conn():
    """新建一个 PG 连接（短连接，无池，足够 demo）。"""
    return psycopg2.connect(
        host=config.PG_HOST, port=config.PG_PORT,
        user=config.PG_USER, password=config.PG_PASSWORD,
        dbname=config.PG_DB, connect_timeout=5,
    )


@contextmanager
def pg_cursor() -> Iterator[psycopg2.extras.RealDictCursor]:
    conn = get_pg_conn()
    try:
        cur = conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ---------- MySQL ----------
def get_mysql_conn():
    return pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        db=config.MYSQL_DB, charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=5,
    )


@contextmanager
def mysql_cursor() -> Iterator[pymysql.cursors.DictCursor]:
    conn = get_mysql_conn()
    try:
        cur = conn.cursor()
        yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
