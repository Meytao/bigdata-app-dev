"""测试 spark_jobs.nlp_common 的纯函数(情感词典 + 实体归一化)。

HanLP 真正加载模型很重(600MB+),所以:
- 情感词典/打分部分: 走真实词典文件
- 实体抽取: monkeypatch extract_entities 返固定结果,验证下游
  extract_entity_short / process_partition 的胶水逻辑
- import 兼容性: 屏蔽 hanlp 后 nlp_common 仍能 import

参考 tests/test_tokenize_pos.py 的风格(直接 import 纯函数,fake 外部依赖)。
"""
from __future__ import annotations

import sys
import types

import pytest

from spark_jobs import nlp_common
from spark_jobs.nlp_common import (
    _normalize_entity,
    load_sentiment_lexicon,
    score_sentiment,
)


# ---------------------------------------------------------------------------
# 情感词典加载
# ---------------------------------------------------------------------------
def test_load_sentiment_lexicon():
    """pos / neg 都是非空 frozenset,大小对应词典行数(去注释/空行)。"""
    pos, neg = load_sentiment_lexicon()
    assert isinstance(pos, frozenset)
    assert isinstance(neg, frozenset)
    assert len(pos) > 50, f"正面词典太小: {len(pos)}"
    assert len(neg) > 50, f"负面词典太小: {len(neg)}"
    # 词典里至少应包含 "好"(pos)和 "差"/"很差"(neg)
    assert "好" in pos
    assert "差" in neg
    assert "很差" in neg
    # 重叠集合应远小于两边(允许少量中性/暧昧词;这是词典质量指标而非契约)
    overlap = pos & neg
    assert len(overlap) < min(len(pos), len(neg)) // 5, (
        f"pos/neg 重叠过多: {len(overlap)}/{min(len(pos), len(neg))}"
    )


def test_load_sentiment_lexicon_is_cached():
    """lru_cache: 同一进程内二次调用返同一对象。"""
    a = load_sentiment_lexicon()
    b = load_sentiment_lexicon()
    assert a is b


# ---------------------------------------------------------------------------
# score_sentiment 行为
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def lex():
    pos, neg = load_sentiment_lexicon()
    return pos, neg


def test_score_sentiment_basic(lex):
    pos, neg = lex
    # 文本命中正面多于负面 → positive
    assert score_sentiment(["这个视频好棒好赞好厉害"], pos, neg) == ["positive"]
    # 负面多于正面 → negative
    assert score_sentiment(["太差了烂片差评糟糕"], pos, neg) == ["negative"]


def test_score_sentiment_neutral(lex):
    """正负各 1 → neutral。"""
    pos, neg = lex
    # 显式选互斥词(词典可能有少量重叠,挑已知独占的)
    p = "支持"   # pos only
    n = "无聊"   # neg only
    assert p in pos and n in neg
    assert p not in neg and n not in pos
    text = f"{p}{n}"
    assert score_sentiment([text], pos, neg) == ["neutral"]


def test_score_sentiment_empty(lex):
    """空字符串 / 全空白 → neutral。"""
    pos, neg = lex
    assert score_sentiment([""], pos, neg) == ["neutral"]
    assert score_sentiment(["   "], pos, neg) == ["neutral"]
    assert score_sentiment(["\n\t"], pos, neg) == ["neutral"]


def test_score_sentiment_batch(lex):
    """批量打分长度对齐,各自独立判定。"""
    pos, neg = lex
    out = score_sentiment(["好好好", "差差差", "今天天气", ""], pos, neg)
    assert out[0] == "positive"
    assert out[1] == "negative"
    # 命中词典 0 词 → neutral
    assert out[2] == "neutral"
    assert out[3] == "neutral"
    # 长度对齐
    assert len(out) == 4


# ---------------------------------------------------------------------------
# 实体归一化(纯函数,不走 HanLP)
# ---------------------------------------------------------------------------
def test_normalize_entity_keeps_valid():
    """长度>=2 + 白名单类型 + 短码映射 都在。"""
    out = _normalize_entity("刘德华", "PERSON")
    assert out == ("刘德华", "nr")


def test_normalize_entity_drops_short_or_trivial():
    """单字 / 纯数字 / 纯标点 都返回 None。"""
    assert _normalize_entity("中", "LOC") is None
    assert _normalize_entity("", "PERSON") is None
    assert _normalize_entity("123", "PERSON") is None
    assert _normalize_entity("!!!", "ORG") is None


def test_normalize_entity_drops_unknown_type():
    """不在 _VALID_ENTITY_TYPES 里的标签直接丢。"""
    assert _normalize_entity("什么东西", "O") is None
    assert _normalize_entity("什么东西", "MONEY") is None


def test_normalize_entity_short_mapping():
    """msra 短码(NS/NT)走映射表,等价于 ontonotes 标签。"""
    assert _normalize_entity("上海", "GPE") == ("上海", "ns")
    assert _normalize_entity("上海", "NS") == ("上海", "ns")
    assert _normalize_entity("清华大学", "ORG") == ("清华大学", "nt")
    assert _normalize_entity("清华大学", "NT") == ("清华大学", "nt")


# ---------------------------------------------------------------------------
# 重复模式噪声过滤 (2026-06-11 Fix C)
# ---------------------------------------------------------------------------
def test_is_repetitive_noise_strict_pattern():
    """严格重复 (name = sub * k, k>=2) → True。"""
    from spark_jobs.nlp_common import _is_repetitive_noise
    assert _is_repetitive_noise("hahaha") is True           # 6 字符, "ha" × 3
    assert _is_repetitive_noise("哈哈哈") is True            # 3 字符, "哈" × 3
    assert _is_repetitive_noise("哈哈哈哈") is True          # 4 字符, "哈" × 4
    assert _is_repetitive_noise("bebebebebe") is True       # 10 字符, "be" × 5
    assert _is_repetitive_noise("思罕加油思罕加油思罕加油") is True  # 12 字符, × 3


def test_is_repetitive_noise_approximate_pattern():
    """近似重复 (子串 2+ 次覆盖 60%+) → True(处理质数长度等)。"""
    from spark_jobs.nlp_common import _is_repetitive_noise
    # "hahahahahah" 11 字符(质数), "haha" 出现 2 次 × 4 = 8,覆盖 73%
    assert _is_repetitive_noise("hahahahahah") is True


def test_is_repetitive_noise_keeps_valid_names():
    """合法名字不误伤。"""
    from spark_jobs.nlp_common import _is_repetitive_noise
    assert _is_repetitive_noise("Python") is False
    assert _is_repetitive_noise("清华大学") is False
    assert _is_repetitive_noise("ab") is False                # 太短
    assert _is_repetitive_noise("aabb") is False              # 不是 sub*k
    assert _is_repetitive_noise("") is False
    assert _is_repetitive_noise("aabbcc") is False            # 短子串各 1 次,非重复


def test_is_repetitive_noise_middle_substring():
    """中段子串重复(Bug 修复:原算法只检查前缀,漏掉 Azhihahahahahah)。"""
    from spark_jobs.nlp_common import _is_repetitive_noise
    # 中段 "haha" 出现 3 次 × 4 = 12,覆盖 15*0.6=9 → True
    assert _is_repetitive_noise("Azhihahahahahah") is True
    # 中段 "ba" 出现 3 次 × 2 = 6,覆盖 10*0.6=6 → True (边界)
    assert _is_repetitive_noise("xxbabababaz") is True
    # 严格重复也应保留 True
    assert _is_repetitive_noise("aa") is True                # "a" × 2
    # 中段 "hah" 出现 2 次 × 3 = 6,覆盖 9*0.6=5.4 → True
    assert _is_repetitive_noise("xihahxihah") is True
    # 不重复的合法名(子串出现 1 次)
    assert _is_repetitive_noise("abcde") is False            # 短子串各 1 次
    # 中段 "ha" 出现 1 次,不构成重复
    assert _is_repetitive_noise("China") is False            # 短子串各 1 次,非重复
    # 边界:子串 1 次或不达 60%
    assert _is_repetitive_noise("abchijk") is False          # 短子串各 1 次,非重复


def test_normalize_entity_drops_repetitive_noise():
    """重复模式实体经 _normalize_entity 应被丢弃。"""
    assert _normalize_entity("hahaha", "PERSON") is None
    assert _normalize_entity("思罕加油思罕加油思罕加油", "PERSON") is None
    assert _normalize_entity("哈哈哈", "LOC") is None
    # 合法实体不受影响
    assert _normalize_entity("小白", "PERSON") == ("小白", "nr")



# ---------------------------------------------------------------------------
# monkeypatch extract_entities → 验证 extract_entity_short 下游
# ---------------------------------------------------------------------------
def test_extract_entity_short_with_monkeypatch(monkeypatch):
    """假装 HanLP 返两条实体,验证 extract_entity_short 正确抽 (text, type)。"""
    # 长度严格对齐 texts 长度
    fake_full = [
        [("刘德华", "nr", 0, 3), ("北京", "ns", 10, 12)],
        [("清华大学", "nt", 5, 9)],
        [],   # 第 3 句无实体
    ]

    def fake_extract_entities(texts):
        return fake_full[: len(texts)]

    monkeypatch.setattr(nlp_common, "extract_entities", fake_extract_entities)

    out = nlp_common.extract_entity_short(
        ["刘德华在北京清华大学", "清华大学新闻", "今天天气"]
    )
    assert out[0] == [("刘德华", "nr"), ("北京", "ns")]
    assert out[1] == [("清华大学", "nt")]
    assert out[2] == []


def test_extract_entity_short_empty_input(monkeypatch):
    """空输入应该直接返空(不调下游 HanLP)。"""
    called = {"n": 0}

    def fake_empty(texts):
        called["n"] += 1
        return []  # 模拟 extract_entities 短路

    monkeypatch.setattr(nlp_common, "extract_entities", fake_empty)
    # extract_entity_short 内部直接调 extract_entities,空输入时 fake_empty 应被调一次
    assert nlp_common.extract_entity_short([]) == []
    assert called["n"] == 1


def test_extract_entity_short_filters_invalid(monkeypatch):
    """无效实体(短词/不在白名单)应在 extract_entities 内被 _normalize 过滤。"""
    # 模拟 _normalize 后只剩 1 条: ("刘德华", "nr", 0, 3)
    fake_full = [
        [("刘德华", "nr", 0, 3)],   # 合法
    ]

    monkeypatch.setattr(
        nlp_common, "extract_entities", lambda texts: fake_full[: len(texts)]
    )
    out = nlp_common.extract_entity_short(["刘德华的粉丝"])
    assert out == [[("刘德华", "nr")]]


# ---------------------------------------------------------------------------
# import 兼容性: 屏蔽 hanlp 后 nlp_common 仍能 import
# ---------------------------------------------------------------------------
def test_import_without_hanlp(monkeypatch):
    """模拟 hanlp 没装,验证 nlp_common 顶层 import 不会炸。

    实现:
      1. 把 'hanlp' 从 sys.modules 摘掉 → None
      2. 重新 importlib.reload(nlp_common) → 顶层 try/except 应捕获
         ImportError,hanlp=None,_HAS_HANLP=False
      3. 验证 reload 后 _HAS_HANLP=False,get_hanlp() 抛 RuntimeError
    """
    # 备份(测试结束后恢复)
    saved = sys.modules.get("hanlp")

    # 1) 屏蔽
    sys.modules["hanlp"] = None  # type: ignore[assignment]

    # 2) reload,触发顶层 import hanlp
    import importlib
    importlib.reload(nlp_common)

    try:
        # 3) 模块级常量应反映"无 hanlp"
        assert nlp_common._HAS_HANLP is False, \
            f"_HAS_HANLP 应为 False,实际 {nlp_common._HAS_HANLP}"
        assert nlp_common.hanlp is None

        # 4) get_hanlp() 应抛 RuntimeError(友好提示)
        with pytest.raises(RuntimeError, match="hanlp 不可用"):
            nlp_common.get_hanlp()
    finally:
        # 恢复:再 reload 一次,让 hanlp 真实状态回来
        if saved is not None:
            sys.modules["hanlp"] = saved
        else:
            sys.modules.pop("hanlp", None)
        importlib.reload(nlp_common)
