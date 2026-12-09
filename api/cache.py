"""Redis 缓存：5 分钟 TTL + orjson 序列化。

设计要点：
    1. `get_redis()` 懒加载单例
    2. `cache_get_or_set(key, ttl, fn)` — GET 命中反序列化返回；未命中调 fn() 拿值再 SETEX
    3. key 前缀: kg: / sent: / entities: — 方便分类批量失效
    4. 全部 try/except ImportError 包裹 redis；导入失败返回 None + log warning
       Redis 挂掉时降级透传（不影响 API 可用性）
"""
from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Callable, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

log = logging.getLogger("api.cache")

# ---------- 延迟导入 redis / orjson ----------
try:
    import redis  # type: ignore
    _HAVE_REDIS = True
except ImportError:
    redis = None  # type: ignore
    _HAVE_REDIS = False
    log.warning("redis 包未安装；缓存将不可用（透传）")

try:
    import orjson  # type: ignore
    _HAVE_ORJSON = True
except ImportError:
    orjson = None  # type: ignore
    _HAVE_ORJSON = False
    log.warning("orjson 包未安装；缓存降级用 json")


def _dumps(v: Any) -> bytes:
    """序列化（orjson 优先；fallback 到 json）。

    Pydantic v2 BaseModel 自动转 dict；
    datetime/Enum 等 orjson 处理的；其他用 fallback。
    """
    # Pydantic v2 BaseModel
    if hasattr(v, "model_dump") and callable(v.model_dump):
        v = v.model_dump()
    elif hasattr(v, "dict") and callable(v.dict):
        # Pydantic v1
        v = v.dict()
    if _HAVE_ORJSON:
        # OPT_PASSTHROUGH_DATETIME 让 datetime 通过; OPT_SERIALIZE_DATETIME 让其转 ISO
        return orjson.dumps(
            v,
            default=lambda o: o.isoformat() if hasattr(o, "isoformat")
            else (o.value if hasattr(o, "value") else str(o)),
        )
    import json
    return json.dumps(v, ensure_ascii=False, default=str).encode("utf-8")


def _loads(b: bytes) -> Any:
    """反序列化。"""
    if _HAVE_ORJSON:
        return orjson.loads(b)
    import json
    return json.loads(b.decode("utf-8"))


# ---------- 单例 ----------
_REDIS_CLIENT = None  # type: ignore


def get_redis():
    """懒加载 Redis 客户端单例。None 表示不可用。"""
    global _REDIS_CLIENT
    if not _HAVE_REDIS:
        return None
    if _REDIS_CLIENT is None:
        try:
            _REDIS_CLIENT = redis.from_url(
                config.REDIS_URL,
                decode_responses=False,  # 我们自己处理 bytes ↔ obj
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            # 快速 PING
            try:
                _REDIS_CLIENT.ping()
                log.info("Redis 客户端初始化成功: %s", config.REDIS_URL)
            except Exception as e:
                log.warning("Redis PING 失败: %s", e)
        except Exception as e:
            log.warning("Redis 客户端创建失败: %s", e)
            _REDIS_CLIENT = None
    return _REDIS_CLIENT


def cache_get_or_set(
    key: str,
    ttl: int,
    fn: Callable[[], Any],
    force: bool = False,
) -> Tuple[Any, str]:
    """先 GET 命中则反序列化返回；未命中调 fn() 拿值，SETEX 进 Redis。

    Args:
        key: 完整 key（不含前缀，调用方按 kg: / sent: / entities: 自行加）
        ttl: 秒
        fn:  取值回调（无参数）；只在 cache miss 或 force=True 时调用
        force: True 时跳过 GET 直接调 fn,仍 SETEX 回写

    Returns:
        (value, status) — status ∈ {"HIT", "MISS", "BYPASS", "FORCE"}
                          BYPASS = Redis 不可用时的降级透传
                          FORCE = 调用方要求绕过 cache 读
    """
    r = get_redis()
    if r is None:
        # Redis 不可用 → 透传（每次都调 fn）
        return fn(), "BYPASS"
    full_key = key
    try:
        if not force:
            cached = r.get(full_key)
            if cached is not None:
                return _loads(cached), "HIT"
        # miss 或 force
        value = fn()
        try:
            r.setex(full_key, ttl, _dumps(value))
        except Exception as e:
            log.warning("Redis SETEX 失败 key=%s: %s", full_key, e)
        return value, ("FORCE" if force else "MISS")
    except Exception as e:
        # 连接超时等 → 降级透传
        log.warning("Redis 访问异常 key=%s: %s", full_key, e)
        return fn(), "BYPASS"


def cache_clear(prefix: str) -> int:
    """按前缀批量清空缓存（neo4j_incremental.py 装载后用）。

    Returns:
        删除的 key 数；-1 表示 Redis 不可用
    """
    r = get_redis()
    if r is None:
        return -1
    try:
        n = 0
        for k in r.scan_iter(match=f"{prefix}*", count=200):
            r.delete(k)
            n += 1
        return n
    except Exception as e:
        log.warning("Redis 批量清空失败 prefix=%s: %s", prefix, e)
        return -1


def close_redis() -> None:
    """关闭 Redis 客户端（测试 / 优雅关闭用）。"""
    global _REDIS_CLIENT
    if _REDIS_CLIENT is not None:
        try:
            _REDIS_CLIENT.close()
        except Exception:
            pass
        _REDIS_CLIENT = None
