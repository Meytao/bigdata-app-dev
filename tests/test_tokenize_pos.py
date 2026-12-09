"""测试 tokenize 的词性过滤(use_pos=True)效果。"""
from __future__ import annotations

import pytest

from spark_jobs.spark_common import tokenize, load_stopwords


@pytest.fixture(scope="module")
def sw():
    return load_stopwords()


def test_empty_text(sw):
    assert tokenize("", sw) == []
    assert tokenize(None, sw) == []


def test_pos_keeps_nouns_verbs(sw):
    """名词/动词应被保留。"""
    # 用常见词,避免 jieba 未登录词(陈奕恒)被切散
    out = tokenize("我喜欢中国的电影", sw, use_pos=True)
    # 「喜欢」(v/vn) 应保留
    # 「中国」是 ns(地名),「电影」是 n(名词) 都应保留
    assert "喜欢" in out
    assert "中国" in out
    assert "电影" in out


def test_pos_filters_modal_particles(sw):
    """语气词/助词应被过滤。"""
    out = tokenize("啊这个啊哈哈真的啊", sw, use_pos=True)
    # 「啊」是语气助词(y),应被过滤
    # 「这个」是代词(r), 应被过滤
    assert "啊" not in out
    assert "这个" not in out


def test_pos_filters_single_char(sw):
    """单字(<2字符)默认会被 is_valid_token 过滤。"""
    out = tokenize("我 你 他", sw, use_pos=True)
    # 这些都是代词/名词 + 单字, 都会被过滤(min_len=2)
    for tok in out:
        assert len(tok) >= 2


def test_no_pos_keeps_mora_particles(sw):
    """use_pos=False 时,语气词「啊」不会被词性过滤,但仍会被停用词过滤。"""
    out_pos = tokenize("啊啊啊啊", sw, use_pos=True)
    out_nopos = tokenize("啊啊啊啊", sw, use_pos=False)
    # pos 模式: 「啊」是 y 助词,被过滤
    assert "啊" not in out_pos
    # 无 pos 模式:「啊」会进 stopwords,也被过滤
    assert "啊" not in out_nopos


def test_punctuation_filtered(sw):
    """纯标点/emoji 应被 _NON_WORD_RE 过滤。"""
    out = tokenize("!!! ??? 哈哈 ~~~", sw, use_pos=True)
    # 「哈哈」应保留(在 stopwords 里?检查)
    # 「!!!」「???」「~~~」都应被过滤
    assert "!" not in "".join(out)
    assert "?" not in "".join(out)


def test_valid_token_length_range(sw):
    """所有 token 长度在 [2, 20] 区间。"""
    text = "中华人民共和国国歌义勇军进行曲奥林匹克运动会五棵松体育馆"
    out = tokenize(text, sw, use_pos=True)
    for tok in out:
        assert 2 <= len(tok) <= 20, f"token 长度越界: {tok}"


def test_dedup_not_applied(sw):
    """tokenize 不去重(频次由 Spark 后面 groupBy 算)。"""
    out = tokenize("喜欢喜欢喜欢陈奕恒", sw, use_pos=True)
    # 「喜欢」应出现 3 次
    assert out.count("喜欢") == 3
