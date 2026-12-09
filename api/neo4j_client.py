"""Neo4j 图数据库客户端：同步 Bolt 短连接（匹配 api/db.py 风格）。

设计要点：
    1. `get_driver()` 懒加载单例；进程级复用连接池
    2. `with_session(fn)` 上下文：拿 session → 调 fn(session) → 关闭
    3. `run_cypher(query, params, database)` 助手：执行 Cypher，records 转 dict
    4. 全部 try/except ImportError 包裹 neo4j 模块；导入失败返回 None + log warning
       （让 CI / 测试环境不会因没装 neo4j 而 500）
"""
from __future__ import annotations

import logging
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

log = logging.getLogger("api.neo4j_client")

# ---------- 延迟导入 neo4j（让 CI 不挂） ----------
try:
    from neo4j import GraphDatabase  # type: ignore
    from neo4j.exceptions import (  # type: ignore
        ServiceUnavailable,
        AuthError,
        Neo4jError,
    )
    _HAVE_NEO4J = True
except ImportError:  # neo4j 没装
    GraphDatabase = None  # type: ignore
    ServiceUnavailable = Exception  # type: ignore
    AuthError = Exception  # type: ignore
    Neo4jError = Exception  # type: ignore
    _HAVE_NEO4J = False
    log.warning("neo4j 驱动未安装；图数据库端点将不可用")


# ---------- 单例 driver ----------
_DRIVER = None  # type: ignore


def get_driver():
    """懒加载 Neo4j driver 单例。None 表示不可用（neo4j 没装 / 配置错误）。"""
    global _DRIVER
    if not _HAVE_NEO4J:
        return None
    if _DRIVER is None:
        try:
            _DRIVER = GraphDatabase.driver(
                config.NEO4J_URI,
                auth=(config.NEO4J_USER, config.NEO4J_PASSWORD),
            )
            # 快速连通性测试（不抛出仅记录）
            try:
                _DRIVER.verify_connectivity()
                log.info("Neo4j driver 初始化成功: %s", config.NEO4J_URI)
            except Exception as e:
                log.warning("Neo4j 验证连通性失败: %s", e)
        except Exception as e:
            log.warning("Neo4j driver 创建失败: %s", e)
            _DRIVER = None
    return _DRIVER


@contextmanager
def with_session(database: Optional[str] = None) -> Iterator[Any]:
    """上下文：获取 session → yield → 关闭。

    driver 不可用时 yield None（调用方应判空返 503）。
    """
    driver = get_driver()
    if driver is None:
        yield None
        return
    sess = driver.session(database=database or config.NEO4J_DATABASE)
    try:
        yield sess
    finally:
        sess.close()


def run_cypher(
    query: str,
    params: Optional[dict] = None,
    database: Optional[str] = None,
) -> list[dict]:
    """执行 Cypher，records 转 list[dict]。

    Returns:
        list[dict] — 失败时返回空 list
    Raises:
        RuntimeError — driver 不可用时（让端点返 503）
    """
    driver = get_driver()
    if driver is None:
        raise RuntimeError("graph backend unavailable")
    params = params or {}
    with with_session(database=database) as sess:
        if sess is None:
            raise RuntimeError("graph backend unavailable")
        try:
            result = sess.run(query, **params)
            return [dict(r) for r in result]
        except (ServiceUnavailable, AuthError) as e:
            log.warning("Neo4j 连接/鉴权失败: %s", e)
            raise RuntimeError("graph backend unavailable") from e
        except Neo4jError as e:
            log.warning("Neo4j Cypher 错误: %s", e)
            raise RuntimeError(f"cypher error: {e}") from e


def close_driver() -> None:
    """关闭 driver（测试 / 优雅关闭用）。"""
    global _DRIVER
    if _DRIVER is not None:
        try:
            _DRIVER.close()
        except Exception:
            pass
        _DRIVER = None
