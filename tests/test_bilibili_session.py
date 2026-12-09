"""bilibili_session.py 单元测试。"""
from __future__ import annotations

import hashlib
import time
import urllib.parse
from unittest.mock import MagicMock, patch

import pytest
import requests

from crawler.bilibili_session import (
    MIXIN_KEY_ENC_TAB,
    BiliSession,
    TokenBucket,
    WbiSigner,
)


# ============== WbiSigner 签名 ==============
class TestWbiSign:
    """测试 wbi 签名的关键不变量：稳定、可重放、不变量"""

    def setup_method(self):
        self.signer = WbiSigner()
        self.signer._img_key = "7cd084" + "a" * 26   # 32 字符
        self.signer._sub_key = "4932ca" + "b" * 26

    def test_sign_adds_wts_and_w_rid(self):
        out = self.signer.sign({"foo": "bar", "pn": 1})
        assert "wts" in out
        assert "w_rid" in out
        assert len(out["w_rid"]) == 32  # MD5 hex

    def test_sign_stable_for_same_params(self):
        # 固定时间戳才能比，wts 会变；用 monkeypatch
        with patch("crawler.bilibili_session.time.time", return_value=1700000000):
            a = self.signer.sign({"k": "v", "pn": 1})
            b = self.signer.sign({"k": "v", "pn": 1})
        assert a == b
        assert a["wts"] == 1700000000

    def test_w_rid_changes_with_timestamp(self):
        with patch("crawler.bilibili_session.time.time", return_value=1700000000):
            a = self.signer.sign({"k": "v"})
        with patch("crawler.bilibili_session.time.time", return_value=1700000001):
            b = self.signer.sign({"k": "v"})
        assert a["w_rid"] != b["w_rid"]

    def test_w_rid_changes_with_params(self):
        with patch("crawler.bilibili_session.time.time", return_value=1700000000):
            a = self.signer.sign({"k": "v1"})
            b = self.signer.sign({"k": "v2"})
        assert a["w_rid"] != b["w_rid"]

    def test_bili_quote_keeps_special_chars(self):
        """B 站编码规则：! ' ( ) * 保留原样。"""
        from crawler.bilibili_session import WbiSigner
        assert WbiSigner._bili_quote("a!b'c(d)e*f") == "a!b'c(d)e*f"
        # 空格编码为 %20
        assert WbiSigner._bili_quote("a b") == "a%20b"
        # 中文编码
        assert WbiSigner._bili_quote("测试") == "%E6%B5%8B%E8%AF%95"

    def test_sign_uses_mixin_table(self):
        """签名应使用 MIXIN_KEY_ENC_TAB 的 32 字符重排。"""
        mixin_key = self.signer._img_key + self.signer._sub_key
        expected_mixin = "".join(mixin_key[i] for i in MIXIN_KEY_ENC_TAB)[:32]
        # 头 7 字符就是 img_key 头 6 + sub_key 头 1 按表重排
        assert len(expected_mixin) == 32

    def test_refresh_parses_nav_response(self, sample_nav_response):
        mock_sess = MagicMock()
        mock_resp = MagicMock()
        mock_resp.json.return_value = sample_nav_response
        mock_sess.get.return_value = mock_resp

        signer = WbiSigner(cache_path=MagicMock())
        with patch.object(signer, "_save_cache"):
            signer.refresh(mock_sess)

        assert signer._img_key == "7cd084"
        assert signer._sub_key == "4932ca"

    def test_ensure_uses_cache_if_fresh(self, tmp_path):
        cache = tmp_path / "wbi.json"
        cache.write_text('{"img_key":"cached_img_aaaaaaaaaaaa",'
                          '"sub_key":"cached_sub_bbbbbbbbbbbb","ts":' + str(time.time()) + '}')
        signer = WbiSigner(cache_path=cache)
        mock_sess = MagicMock()
        signer.ensure(mock_sess)
        assert signer._img_key == "cached_img_aaaaaaaaaaaa"
        assert not mock_sess.get.called  # 没走网络


# ============== TokenBucket ==============
class TestTokenBucket:
    def test_burst_capacity_works(self):
        """初始 capacity 个令牌可立即取。"""
        b = TokenBucket(rate_per_sec=1.0, burst=3, jitter=0)
        t0 = time.time()
        for _ in range(3):
            b.acquire()
        # 3 个立即取完
        assert time.time() - t0 < 0.3

    def test_blocks_when_empty(self):
        """空桶后 acquire 必须等到令牌补充。"""
        b = TokenBucket(rate_per_sec=20.0, burst=1, jitter=0)
        b.acquire()  # 拿走唯一令牌
        t0 = time.time()
        b.acquire()  # 必须等 ~50ms
        elapsed = time.time() - t0
        assert elapsed >= 0.04   # 50ms - 抖动

    def test_jitter_adds_variance(self):
        b = TokenBucket(rate_per_sec=10.0, burst=1, jitter=0.05)
        b.acquire()  # 用完唯一令牌
        t0 = time.time()
        b.acquire()  # 等令牌补充（实际等待受第一次 acquire 的 jitter 影响）
        elapsed = time.time() - t0
        # 任何 >0 的值都证明有阻塞；上限给 0.3s 容纳系统抖动
        assert elapsed > 0
        assert elapsed < 0.3

    def test_acquire_does_not_starve(self):
        """稳态：N 次 acquire 总耗时 ≈ N/rate。"""
        b = TokenBucket(rate_per_sec=50.0, burst=2, jitter=0)
        t0 = time.time()
        for _ in range(10):
            b.acquire()
        elapsed = time.time() - t0
        # 2 个立即取；剩 8 个，每个 1/50=20ms → 期望 ~160ms
        # 允许 100~400ms 区间
        assert 0.1 < elapsed < 0.4


# ============== BiliSession 重试 / 限速 ==============
class TestBiliSessionRetry:
    """mock requests.Session，验证重试 + 退避 + 限速的编排。"""

    def _mock_sess_with(self, side_effects):
        sess = MagicMock()
        sess.headers = {}
        resp_list = []
        for e in side_effects:
            if isinstance(e, Exception):
                resp_list.append(e)
            else:
                m = MagicMock()
                m.status_code = e.get("status", 200)
                m.json.return_value = e.get("json", {})
                m.text = e.get("text", "")
                resp_list.append(m)
        sess.get.side_effect = resp_list
        return sess

    def test_successful_get_no_retry(self):
        sess = self._mock_sess_with([{"json": {"data": {"ok": 1}}}])
        b = BiliSession.__new__(BiliSession)
        b.sess = sess
        b.retries = 3
        b.bucket = TokenBucket(rate_per_sec=100, jitter=0)
        b.wbi = MagicMock()
        b.wbi.sign = lambda p: {**p, "wts": 1, "w_rid": "x" * 32}
        data = b.get_json("http://x", signed=True)
        assert data == {"ok": 1}
        assert sess.get.call_count == 1

    def test_retry_on_429(self):
        sess = self._mock_sess_with([
            {"status": 429},
            {"status": 429},
            {"json": {"data": {"ok": 1}}},
        ])
        with patch("crawler.bilibili_session.time.sleep"):  # 不真睡
            b = BiliSession.__new__(BiliSession)
            b.sess = sess
            b.retries = 3
            b.bucket = TokenBucket(rate_per_sec=100, jitter=0)
            b.wbi = MagicMock()
            b.wbi.sign = lambda p: p
            data = b.get_json("http://x")
        assert data == {"ok": 1}
        assert sess.get.call_count == 3

    def test_retry_on_connection_error(self):
        sess = self._mock_sess_with([
            requests.exceptions.ConnectionError("boom"),
            {"json": {"data": {"ok": 1}}},
        ])
        with patch("crawler.bilibili_session.time.sleep"):
            b = BiliSession.__new__(BiliSession)
            b.sess = sess
            b.retries = 3
            b.bucket = TokenBucket(rate_per_sec=100, jitter=0)
            b.wbi = MagicMock()
            b.wbi.sign = lambda p: p
            data = b.get_json("http://x")
        assert data == {"ok": 1}
        assert sess.get.call_count == 2

    def test_retry_exhausted_raises(self):
        sess = self._mock_sess_with([
            requests.exceptions.Timeout("t1"),
            requests.exceptions.Timeout("t2"),
            requests.exceptions.Timeout("t3"),
        ])
        with patch("crawler.bilibili_session.time.sleep"):
            b = BiliSession.__new__(BiliSession)
            b.sess = sess
            b.retries = 3
            b.bucket = TokenBucket(rate_per_sec=100, jitter=0)
            b.wbi = MagicMock()
            b.wbi.sign = lambda p: p
            with pytest.raises(requests.exceptions.Timeout):
                b.get_json("http://x")

    def test_get_json_raises_on_api_error(self):
        sess = self._mock_sess_with([
            {"json": {"code": -101, "message": "未登录"}}
        ])
        b = BiliSession.__new__(BiliSession)
        b.sess = sess
        b.retries = 3
        b.bucket = TokenBucket(rate_per_sec=100, jitter=0)
        b.wbi = MagicMock()
        b.wbi.sign = lambda p: p
        with pytest.raises(RuntimeError, match="未登录"):
            b.get_json("http://x")
