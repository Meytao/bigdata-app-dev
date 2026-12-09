"""flink_jobs/cleaner.py 单元测试（纯函数：clean_text / is_valid_danmaku）。"""
from __future__ import annotations

import pytest

from flink_jobs.cleaner import clean_text, is_valid_danmaku


class TestCleanText:
    def test_plain_chinese_unchanged(self):
        assert clean_text("我喜欢看视频") == "我喜欢看视频"

    def test_strip_html(self):
        assert clean_text("<b>粗体</b>文本") == "粗体文本"
        assert clean_text("<a href='x'>链接</a>") == "链接"

    def test_strip_emoji(self):
        assert clean_text("太棒了😀😀") == "太棒了"
        assert clean_text("🎉🎊庆祝🎉") == "庆祝"

    def test_collapse_whitespace(self):
        assert clean_text("多个   空格") == "多个 空格"
        assert clean_text("换行\n\n测试") == "换行 测试"

    def test_empty_inputs(self):
        assert clean_text("") == ""
        assert clean_text(None) == ""

    def test_combined(self):
        s = "<p>哈哈😀哈哈</p>   "
        assert clean_text(s) == "哈哈哈哈"

    def test_unicode_punct_kept(self):
        # 中文标点不是 emoji，应保留
        assert clean_text("什么？！") == "什么？！"


class TestIsValidDanmaku:
    @pytest.fixture
    def samples(self):
        return {
            "valid_basic": ("喜欢这个视频", True),
            "valid_long": ("这是一条非常长的弹幕内容测试示例" * 3, True),
            "too_short_1char": ("1", False),
            "too_short_2char": ("", False),   # empty
            "pure_digits": ("12345", False),
            "pure_punct": ("！！！", False),
            "pure_spaces": ("   ", False),
            "pure_english": ("OK", True),     # 字母+长度=2 通过
            "mixed": ("哈哈123", True),
            "html_only": ("<br/>", False),     # HTML 是非文字符号（过滤后空，再过滤长度）
        }

    @pytest.mark.parametrize("text,expected", [
        ("我喜欢", True), ("", False), ("123", False),
        ("!!!", False), ("OK", True), ("哈哈123", True),
    ])
    def test_various(self, text, expected):
        assert is_valid_danmaku(text) == expected

    def test_min_len_param(self):
        assert is_valid_danmaku("哈哈", min_len=2) is True
        assert is_valid_danmaku("哈", min_len=2) is False
        assert is_valid_danmaku("哈哈", min_len=3) is False
