"""spark_common.py 单元测试。"""
from __future__ import annotations

import pytest

from spark_jobs.spark_common import (
    FALLBACK_STOPWORDS, is_valid_token, load_stopwords, tokenize,
)


class TestIsValidToken:
    def test_empty_rejected(self):
        assert is_valid_token("") is False

    def test_too_short_rejected(self):
        assert is_valid_token("我") is False   # 1 字符 < min_len=2

    def test_normal_chinese_accepted(self):
        assert is_valid_token("弹幕") is True
        assert is_valid_token("测试") is True

    def test_too_long_rejected(self):
        assert is_valid_token("a" * 21) is False

    def test_pure_digits_rejected(self):
        assert is_valid_token("12345") is False

    def test_pure_punct_rejected(self):
        assert is_valid_token("!!!") is False
        assert is_valid_token("...") is False

    def test_mixed_alphanumeric_accepted(self):
        assert is_valid_token("test123") is True

    def test_emoji_rejected(self):
        assert is_valid_token("😀😀") is False


class TestLoadStopwords:
    def test_returns_frozenset(self):
        sw = load_stopwords()
        assert isinstance(sw, frozenset)

    def test_contains_builtin(self):
        sw = load_stopwords()
        assert "的" in sw
        assert "了" in sw
        assert "the" in sw


class TestTokenize:
    def test_empty_string(self):
        assert tokenize("", load_stopwords()) == []

    def test_none_input(self):
        assert tokenize(None, load_stopwords()) == []

    def test_basic_chinese(self):
        out = tokenize("我喜欢看视频", load_stopwords())
        assert "喜欢" in out
        assert "视频" in out
        assert "看" not in out   # 停用词

    def test_filters_stopwords(self):
        out = tokenize("我的是", load_stopwords())
        assert out == []   # 全部是停用词

    def test_filters_punct(self):
        out = tokenize("!!!哈哈???", load_stopwords())
        # "哈哈" 是停用词，预期过滤
        assert all(not (t.startswith("!") or t.startswith("?")) for t in out)

    def test_mixed_text(self):
        # use_pos=False 保留 jieba.cut 行为(旧默认),适合未登录词「陈奕恒」
        out = tokenize("陈奕恒的舞台太帅了哈哈哈哈", load_stopwords(), use_pos=False)
        # "陈奕恒" "舞台" 应保留
        assert "陈奕恒" in out
        assert "舞台" in out
        # "哈哈哈哈" 是停用词
        assert "哈哈哈哈" not in out

    def test_idempotent(self):
        text = "弹幕内容测试 哈哈哈"
        a = tokenize(text, load_stopwords())
        b = tokenize(text, load_stopwords())
        assert a == b
