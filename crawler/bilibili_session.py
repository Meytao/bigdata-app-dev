"""B站 共享 HTTP 会话：WBI 签名 + 限速 + 指数退避。

被 popular_crawler / danmaku_crawler 共用。

用法：
    from crawler.bilibili_session import BiliSession
    with BiliSession() as s:
        data = s.get_json("https://api.bilibili.com/x/web-interface/popular",
                          params={"ps": 50, "pn": 1}, signed=True)
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
import time
import urllib.parse
from pathlib import Path
from typing import Any, Optional

import requests

import config

log = logging.getLogger("crawler.bili")
logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")

# ---- WBI 签名 ----
# B 站固定的 32 位字符重排表（2022 末至今有效，未来若失效需更新）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 16, 51, 31, 5, 49, 9, 36, 54,
    4, 20, 25, 39, 13, 19, 7, 43, 0, 34, 26, 41, 11, 28,
]
WBI_CACHE_PATH = config.PROJECT_ROOT / ".wbi_cache.json"
WBI_TTL_SECONDS = 12 * 3600  # 12 小时强制刷新


class WbiSigner:
    """懒加载 wbi 签名密钥 + 签名函数。"""

    def __init__(self, cache_path: Path = WBI_CACHE_PATH, ttl: int = WBI_TTL_SECONDS):
        self.cache_path = cache_path
        self.ttl = ttl
        self._img_key: Optional[str] = None
        self._sub_key: Optional[str] = None
        self._expires_at: float = 0.0

    def _load_cache(self) -> bool:
        if not self.cache_path.exists():
            return False
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if (time.time() - data.get("ts", 0)) < self.ttl:
                self._img_key = data["img_key"]
                self._sub_key = data["sub_key"]
                self._expires_at = data["ts"] + self.ttl
                return True
        except Exception as e:
            log.warning("wbi cache 读取失败: %s", e)
        return False

    def _save_cache(self) -> None:
        try:
            self.cache_path.write_text(
                json.dumps({"img_key": self._img_key, "sub_key": self._sub_key,
                            "ts": time.time()}, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception as e:
            log.warning("wbi cache 写入失败: %s", e)

    def refresh(self, sess: requests.Session) -> None:
        """调 /x/web-interface/nav 拿 img_key / sub_key。"""
        url = config.BILIBILI_NAV_API
        resp = sess.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json().get("data", {}) or {}
        img_url = data.get("wbi_img", {}).get("img_url", "")
        sub_url = data.get("wbi_img", {}).get("sub_url", "")
        if not img_url or not sub_url:
            raise RuntimeError(f"nav 接口未返回 wbi_img: {data}")
        # 提取 URL 末尾文件名（去扩展名）作为 key
        self._img_key = img_url.rsplit("/", 1)[-1].split(".")[0]
        self._sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0]
        self._expires_at = time.time() + self.ttl
        self._save_cache()
        log.info("wbi 密钥刷新: img=%s... sub=%s...", self._img_key[:6], self._sub_key[:6])

    def ensure(self, sess: requests.Session) -> None:
        if (self._img_key and self._sub_key
                and time.time() < self._expires_at):
            return
        if not self._load_cache():
            self.refresh(sess)

    @staticmethod
    def _bili_quote(s: str) -> str:
        """B 站 URL 编码：! ' ( ) * 保留原样，其余按 RFC3986。"""
        return urllib.parse.quote(str(s), safe="!()*'")

    def sign(self, params: dict) -> dict:
        """为 params 添加 w_rid, wts。"""
        if not (self._img_key and self._sub_key):
            raise RuntimeError("wbi 密钥未初始化，先调用 ensure()")
        raw = dict(params)
        raw["wts"] = int(time.time())
        # 排序 + 编码
        items = sorted(raw.items())
        query = "&".join(f"{k}={self._bili_quote(v)}" for k, v in items)
        # 取混合 key 前 32 字符
        mixin_key = (self._img_key + self._sub_key)
        mixin = "".join(mixin_key[i] for i in MIXIN_KEY_ENC_TAB)[:32]
        w_rid = hashlib.md5((query + mixin).encode()).hexdigest()
        raw["w_rid"] = w_rid
        return raw


# ---- 限速（令牌桶） ----
class TokenBucket:
    def __init__(self, rate_per_sec: float = 2.0, burst: int = 3, jitter: float = 0.3):
        self.rate = rate_per_sec
        self.capacity = burst
        self.tokens = float(burst)
        self.last = time.time()
        self.jitter = jitter
        self.lock = __import__("threading").Lock()

    def acquire(self) -> None:
        import threading
        with self.lock:
            wait = 0.0
            while True:
                now = time.time()
                self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
                self.last = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    break
                wait = (1.0 - self.tokens) / self.rate
                time.sleep(wait)
            # 抖动 sleep（让请求不那么"整齐"）
            if self.jitter > 0:
                time.sleep(random.uniform(0, self.jitter))


# ---- 主类 ----
class BiliSession:
    """共享 Session：UA + Cookie + WBI + 限速 + 退避。"""

    RETRY_STATUS = {412, 429, 500, 502, 503, 504}
    RETRY_EXCEPT = (requests.exceptions.ConnectionError,
                    requests.exceptions.Timeout,
                    requests.exceptions.ChunkedEncodingError)

    def __init__(self, rps: float = 2.0, retries: int = 3, cookie: str | None = None):
        self.sess = requests.Session()
        self.sess.headers.update({
            "User-Agent": config.BILIBILI_USER_AGENT,
            "Referer": "https://www.bilibili.com",
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        })
        # 优先用入参 cookie，否则读 config
        ck = (cookie if cookie is not None else config.BILIBILI_COOKIE).strip()
        if ck:
            self.sess.headers["Cookie"] = ck
        self.bucket = TokenBucket(rate_per_sec=rps)
        self.retries = retries
        self.wbi = WbiSigner()
        self.wbi.ensure(self.sess)  # 启动时拉一次

    # ---- 核心 GET ----
    def get(self, url: str, params: Optional[dict] = None,
            signed: bool = False, timeout: float = 10.0) -> requests.Response:
        params = dict(params or {})
        if signed:
            params = self.wbi.sign(params)
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.retries + 1):
            self.bucket.acquire()
            try:
                resp = self.sess.get(url, params=params, timeout=timeout)
            except self.RETRY_EXCEPT as e:
                last_exc = e
                self._sleep_backoff(attempt)
                continue
            if resp.status_code in self.RETRY_STATUS:
                log.warning("HTTP %d 触发退避 (attempt %d/%d): %s",
                            resp.status_code, attempt, self.retries, url)
                self._sleep_backoff(attempt)
                continue
            return resp
        # 耗尽重试
        if last_exc:
            raise last_exc
        # 走完循环但没 return，说明最后一次返回了重试状态码
        return resp  # type: ignore[return-value]

    def get_json(self, url: str, params: Optional[dict] = None,
                 signed: bool = False, timeout: float = 10.0) -> dict:
        resp = self.get(url, params=params, signed=signed, timeout=timeout)
        try:
            data = resp.json()
        except ValueError:
            raise RuntimeError(f"非 JSON 响应: status={resp.status_code} body[:200]={resp.text[:200]}")
        if "code" in data and data["code"] != 0:
            raise RuntimeError(f"API 错误 code={data.get('code')} msg={data.get('message')} url={url}")
        return data.get("data", data)

    @staticmethod
    def _sleep_backoff(attempt: int) -> None:
        # 5s, 15s, 60s
        delay = {1: 5, 2: 15, 3: 60}.get(attempt, 60)
        delay += random.uniform(0, 2)
        log.info("退避 %.1fs...", delay)
        time.sleep(delay)

    def close(self) -> None:
        self.sess.close()

    def __enter__(self) -> "BiliSession":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ---- 自检 ----
if __name__ == "__main__":
    with BiliSession() as s:
        # 不需要签名的接口（如 nav）
        nav = s.get_json(config.BILIBILI_NAV_API)
        print("登录态:", nav.get("isLogin"), "  昵称:", nav.get("uname"))

        # 需要 wbi 签名的接口
        popular = s.get_json(config.BILIBILI_POPULAR_API,
                             params={"ps": 5, "pn": 1}, signed=True)
        lst = popular.get("list", [])
        print(f"popular 拿到 {len(lst)} 条:")
        for v in lst[:3]:
            print(f"  - {v.get('title')[:40]}  play={v.get('stat', {}).get('view'):,}")
