"""测试 stopwords 加载。"""
from __future__ import annotations

from spark_jobs.spark_common import load_stopwords, FALLBACK_STOPWORDS


def test_fallback_words_present():
    """兜底停用词始终在集合里（即使 stopwords/ 下全空）。"""
    sw = load_stopwords()
    for w in ("的", "了", "是", "啊", "哈哈"):
        assert w in sw, f"兜底词缺失: {w}"


def test_stopwords_dir_files_loaded():
    """load_stopwords 应读到 stopwords/ 下文件(总行数 >> FALLBACK_STOPWORDS)。"""
    sw = load_stopwords()
    # stopwords/stopword.txt 第一行(去掉 # 注释后第一个非空词) 应当在集合里
    # 实际从文件可见,「我们」是常见词
    assert len(sw) > 200, f"停用词过少({len(sw)}),可能 stopwords/ 没加载"


def test_stopwords_is_frozenset():
    """返回类型 frozenset, 不可变。"""
    sw = load_stopwords()
    assert isinstance(sw, frozenset)


def test_lru_cache_hit():
    """load_stopwords 是 lru_cache 装饰,多次调用应返回同一对象。"""
    a = load_stopwords()
    b = load_stopwords()
    assert a is b
