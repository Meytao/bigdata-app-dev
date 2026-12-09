"""测试 textrank_keywords.py 的核心算法(纯函数,不依赖 Spark)。"""
from __future__ import annotations

from spark_jobs.textrank_keywords import textrank_one_doc


def test_empty_input():
    out = textrank_one_doc([])
    assert out == []


def test_single_token():
    out = textrank_one_doc(["喜欢"])
    # 1 个节点, 0 条边, 仍能跑(退化到 PR=1)
    assert out == [("喜欢", 1.0)]


def test_basic_4docs():
    """4 篇语料, 每篇 > 2 词, 应能跑出 top_n 词。"""
    docs = [
        ["喜欢", "陈奕恒", "接接", "喜欢", "帅", "陈奕恒", "接接", "哈哈", "漂亮"],
        ["加油", "高考", "考试", "加油", "努力", "高考", "考试", "考试", "坚持"],
        ["美食", "好吃", "做菜", "好吃", "美食", "好吃", "做菜", "美味", "享受"],
        ["游戏", "好玩", "通关", "游戏", "好玩", "游戏", "通关", "好玩", "刺激"],
    ]
    for d in docs:
        top = textrank_one_doc(d, window=2, top_n=5)
        # top_n 可能被 unique 词数限制
        unique_in_doc = set(d)
        assert len(top) == min(5, len(unique_in_doc)), (
            f"top_n={len(top)} 不等于 unique词数 {len(unique_in_doc)}"
        )
        # PR 分数应单调递减
        scores = [s for _, s in top]
        assert scores == sorted(scores, reverse=True)
        # 词都在原 doc 里
        for w, _ in top:
            assert w in d


def test_repeated_words_higher_rank():
    """重复出现的词在共现图中边权更高,排名应靠前(但不一定是第 1)。"""
    doc = ["好吃"] * 5 + ["做菜"] * 2 + ["美食"] * 1
    top = textrank_one_doc(doc, window=2, top_n=3)
    words = [w for w, _ in top]
    # 「好吃」出现 5 次,「做菜」2 次,「美食」1 次
    # 在 window=2 共现图里,「好吃」做中心,左右 2 词都跟它连边,边权累计最高
    # PageRank 综合考虑节点邻居权重, 不一定 frequency 严格正比
    # 断言: top_3 里应包含所有 3 个 unique 词
    assert set(words) == {"好吃", "做菜", "美食"}
    # 「好吃」分应 > 「美食」分(出现次数显著高)
    s_haochi = next(s for w, s in top if w == "好吃")
    s_meishi = next(s for w, s in top if w == "美食")
    assert s_haochi > s_meishi


def test_window_size_effect():
    """window 越大,图越密,但 top 词顺序可能不同。"""
    doc = ["A", "B", "C", "D", "E", "A", "B", "C"]
    top2 = textrank_one_doc(doc, window=2, top_n=3)
    top4 = textrank_one_doc(doc, window=4, top_n=3)
    # 两者应都非空
    assert len(top2) == 3
    assert len(top4) == 3


def test_top_n_truncation():
    """top_n 严格截断,不会多出。"""
    doc = ["w" + str(i) for i in range(20)]
    out = textrank_one_doc(doc, window=2, top_n=5)
    assert len(out) == 5
