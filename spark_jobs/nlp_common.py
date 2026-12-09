"""NLP 公共模块：HanLP 懒加载 + 命名实体识别 + 情感词典打分。

设计要点：
1. HanLP 模型对象 **不在模块顶层加载**（600MB,启动慢），改在第一次
   调用 `get_hanlp()` 时才 `hanlp.load(...)`。
2. 单例 + `functools.lru_cache` 双保险,后续调用零开销。
3. **只能在 driver 端用**：HanLP 的 transformer 不能 pickle,不能在
   Spark executor 里直接调。Spark 侧用法见 `process_partition()`。
4. 顶层 `import hanlp` 用 try/except 保护,这样没有 hanlp 的环境
   （如只跑 word_freq 作业的 CI 容器）也能 import 这个模块,只在
   实际调用 `get_hanlp()` 时才报错。
"""
from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable

import jieba

import config

log = logging.getLogger("spark_jobs.nlp_common")

# ---------------------------------------------------------------------------
# HanLP 懒加载
# ---------------------------------------------------------------------------
try:
    import hanlp  # type: ignore
    _HAS_HANLP = True
except Exception as _e:  # ImportError 或别的环境错误
    hanlp = None  # type: ignore
    _HAS_HANLP = False
    _HANLP_IMPORT_ERROR: Exception | None = _e
else:
    _HANLP_IMPORT_ERROR = None

# HanLP 2.1 推荐模型：MTL 多任务（tok / pos / ner / srl / dep / sdp / con）
_HANLP_MODEL_ID = "CLOSE_TOK_POS_NER_SRL_DEP_SDP_CON_ELECTRA_BASE_ZH"

# NER 标签白名单（ontonotes 体系 + msra 兜底），demo 级按"对 B 站弹幕有用"裁剪
# ontonotes 包含: PERSON / ORG / LOC / GPE / LANGUAGE / EVENT / FAC / NORP / PRODUCT / WORK_OF_ART / LAW
# msra 包含:   NR(人名) / NS(地名) / NT(机构名)
_VALID_ENTITY_TYPES: frozenset[str] = frozenset({
    # ontonotes
    "PERSON", "ORG", "LOC", "GPE", "LANGUAGE", "EVENT",
    "FAC", "NORP", "PRODUCT", "WORK_OF_ART", "LAW",
    # msra 兜底
    "NR", "NS", "NT", "NZ",
})

# 内部代号 → PG entity.type 短码（按计划 §DDL 用 nr/ns/nt/nz 四类）
_TYPE_TO_SHORT: dict[str, str] = {
    "PERSON": "nr",
    "NR": "nr",
    "LOC": "ns",
    "GPE": "ns",
    "NS": "ns",
    "FAC": "ns",
    "ORG": "nt",
    "NT": "nt",
    "LANGUAGE": "nz",
    "NORP": "nz",
    "EVENT": "nz",
    "PRODUCT": "nz",
    "WORK_OF_ART": "nz",
    "LAW": "nz",
}


@lru_cache(maxsize=1)
def get_hanlp():
    """懒加载 HanLP 多任务模型,进程内单例。

    Raises:
        RuntimeError: 当前环境没有 hanlp,或模型加载失败
    """
    if not _HAS_HANLP:
        raise RuntimeError(
            f"hanlp 不可用（import 失败: {_HANLP_IMPORT_ERROR!r}）。"
            "请在 bigsys conda 环境安装：pip install hanlp>=2.1"
        )
    # HANLP_HOME 优先走 config(给 Phase 0 留 hook)
    hanlp_home = getattr(config, "HANLP_HOME", None) or None
    log.info("HanLP 加载模型 %s (HANLP_HOME=%s)", _HANLP_MODEL_ID, hanlp_home)
    tok = hanlp.load(_HANLP_MODEL_ID)
    log.info("HanLP 加载完成: %s", _HANLP_MODEL_ID)
    return tok


def add_user_dict_to_hanlp(dict_path: str | Path) -> int:
    """(可选) 加载用户词典到 HanLP 分词器。

    HanLP 2.1 的用户词典 API:`tok.dict_combine`/`tok.dict_load` 等,
    不同 MTL 任务挂载点略有差异。最稳的做法是改输入文本预先替换
    实体名,因此这里只做一个轻量包装 + 日志,留接口给 Phase 4 用。
    """
    p = Path(dict_path)
    if not p.exists():
        log.info("用户词典不存在,跳过: %s", p)
        return 0
    try:
        n = sum(1 for _ in p.open(encoding="utf-8", errors="ignore")
                if _.strip() and not _.lstrip().startswith("#"))
        log.info("HanLP 用户词典候选 %s: %d 条（实际生效需在 tok 上调用 "
                 "dict_combine,具体 API 视模型版本而定）", p, n)
        return n
    except Exception as e:
        log.warning("HanLP 用户词典加载失败 %s: %s", p, e)
        return 0


# ---------------------------------------------------------------------------
# 实体抽取
# ---------------------------------------------------------------------------
# 单字符 / 纯空白 / 纯数字 / 纯标点 的实体基本都是噪声
_TRIVIAL_RE = re.compile(r"^[\s\W\d]+$")

# HanLP transformer 模型有时会把长句子标注为实体（尤其 WORK_OF_ART / PRODUCT / EVENT）。
# 真实中文实体名极少超过 15 字（人名≤4, 地名≤8, 机构名≤15），加硬上限过滤。
_MAX_ENTITY_LEN = 15


def _is_repetitive_noise(name: str) -> bool:
    """检测重复模式噪声实体,过滤:
    - "hahahahahah" (11,质数)→ "haha" 出现 2+ 次 = True
    - "hahahaha" (8) → sub="ha" × 4 = True
    - "思罕加油思罕加油思罕加油" (12) → sub="思罕加油" × 3 = True
    - "bebebebebe" (10) → sub="be" × 5 = True
    - "aaa" (3) → sub="a" × 3 = True
    - "Azhihahahahahah" (15) → 中段 "haha" 出现 3 次 × 4 = 12, 覆盖 80% = True
    - "Python" / "清华大学" → False(非重复)

    实现:
    1. 严格重复(name = sub * k,k≥2)— 严格,优先
    2. **任意位置**子串重复(sub 在 name 中出现 2+ 次且覆盖大部分)— 近似,处理
       (a) 质数长度 (b) 前缀+中段都有重复段的复合噪声
    """
    n = len(name)
    if n < 2:
        return False
    # 规则 1: 严格重复 (name = sub * k, k>=2)
    for sub_len in range(1, n // 2 + 1):
        if n % sub_len == 0:
            sub = name[:sub_len]
            if sub * (n // sub_len) == name:
                return True
    # 规则 2: 任意位置子串重复 2+ 次且覆盖 60%+
    # 对 n ≤ 15 的输入,O(n^3) 完全可接受(<3500 次操作)
    threshold = n * 0.6
    for sub_len in range(1, n // 2 + 1):
        for start in range(n - sub_len + 1):
            sub = name[start:start + sub_len]
            if len(sub) < sub_len:  # 越界保护
                continue
            occurrences = name.count(sub)
            if occurrences >= 2 and occurrences * sub_len >= threshold:
                return True
    return False


def _normalize_entity(text: str, ent_type: str) -> tuple[str, str] | None:
    """归一实体:去前后空白,过滤单字符 / 过长 / 纯噪声 / 不在白名单的类型。

    Returns:
        (text, short_type) 元组,或 None 表示丢弃。
    """
    text = (text or "").strip()
    if not text or len(text) < 2:
        return None
    if len(text) > _MAX_ENTITY_LEN:
        return None
    if _TRIVIAL_RE.match(text):
        return None
    if _is_repetitive_noise(text):
        return None
    if ent_type not in _VALID_ENTITY_TYPES:
        return None
    short = _TYPE_TO_SHORT.get(ent_type)
    if not short:
        return None
    return text, short


def extract_entities(
    texts: list[str],
) -> list[list[tuple[str, str, int, int]]]:
    """批量 NER,返回与 texts 等长的 list[list[entity]]。

    每条 entity 格式与 HanLP 原始输出一致:
        (text, type, start_idx, end_idx)
    优先取 ner/ontonotes；为空时兜底 ner/msra。type 已统一映射到
    {nr, ns, nt, nz} 短码(见 _TYPE_TO_SHORT)。空列表表示该句无实体。

    注意:此函数**只能在 driver 端调**,Spark 端用法见 process_partition。
    """
    if not texts:
        return []
    tok = get_hanlp()
    out = tok(texts)

    ontonotes: list[list[tuple]] = out.get("ner/ontonotes") or []
    msra: list[list[tuple]] = out.get("ner/msra") or []

    n = len(texts)
    result: list[list[tuple[str, str, int, int]]] = []
    for i in range(n):
        ents_i: list[tuple[str, str, int, int]] = []
        # ontonotes 优先；为空再兜底 msra
        for src in (ontonotes[i] if i < len(ontonotes) else [],
                    msra[i] if i < len(msra) else []):
            for ent in src:
                # HanLP 输出 4 元素:(text, type, start, end)
                if len(ent) < 4:
                    continue
                text, etype, s, e = ent[0], ent[1], ent[2], ent[3]
                norm = _normalize_entity(text, etype)
                if norm is None:
                    continue
                t_norm, short = norm
                # 去重(同一句同文本同位置只留一次)
                tup = (t_norm, short, s, e)
                if tup not in ents_i:
                    ents_i.append(tup)
        result.append(ents_i)
    return result


def extract_entity_short(
    texts: list[str],
) -> list[list[tuple[str, str]]]:
    """便捷封装:只返回 (text, type_short) 二元组,丢位置信息。

    适合:词云、聚合计数、写入 PG entity(name, type)。
    """
    full = extract_entities(texts)
    return [[(t, ty) for t, ty, _s, _e in ents] for ents in full]


# ---------------------------------------------------------------------------
# 情感词典
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def load_sentiment_lexicon() -> tuple[frozenset[str], frozenset[str]]:
    """加载情感词典,返回 (pos_set, neg_set)。

    来源:stopwords/sentiment_pos.txt + sentiment_neg.txt,
    与 spark_common.load_stopwords 同样的多文件加载风格。
    """
    pos: set[str] = set()
    neg: set[str] = set()
    base = config.STOPWORDS_DIR
    pos_path = base / "sentiment_pos.txt"
    neg_path = base / "sentiment_neg.txt"
    for path, bucket in ((pos_path, pos), (neg_path, neg)):
        if not path.exists():
            log.warning("情感词典缺失: %s", path)
            continue
        try:
            for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                w = line.strip()
                if w and not w.startswith("#"):
                    bucket.add(w)
        except Exception as e:
            log.warning("情感词典加载失败 %s: %s", path, e)
    log.info("情感词典加载完成: pos=%d, neg=%d", len(pos), len(neg))
    return frozenset(pos), frozenset(neg)


def _score_one(text: str, pos_set: frozenset[str],
               neg_set: frozenset[str]) -> str:
    """单句情感判定,纯函数。"""
    if not text or not text.strip():
        return "neutral"
    # 用 jieba.cut 即可(不需词性);粗粒度 1-3 字短句里命中正/负词典
    p = 0
    n = 0
    for tok in jieba.cut(text):
        w = tok.strip()
        if not w:
            continue
        if w in pos_set:
            p += 1
        elif w in neg_set:
            n += 1
    if p > n:
        return "positive"
    if n > p:
        return "negative"
    return "neutral"


def score_sentiment(
    texts: list[str],
    pos_set: frozenset[str] | None = None,
    neg_set: frozenset[str] | None = None,
) -> list[str]:
    """对一批文本打情感标签(positive/neutral/negative)。

    Args:
        texts: 待打分文本
        pos_set / neg_set: 词集合;为 None 时 lazy load 词典。
    """
    if pos_set is None or neg_set is None:
        pos_set, neg_set = load_sentiment_lexicon()
    return [_score_one(t, pos_set, neg_set) for t in texts]


# ---------------------------------------------------------------------------
# Spark 集成：driver 端批处理闭包
# ---------------------------------------------------------------------------
# 用法(Spark 作业里):
#
#   from spark_jobs.nlp_common import process_partition
#
#   df = spark.read.parquet(hdfs_path)
#   rdd = df.rdd.mapPartitions(process_partition) \
#               .toDF(["video_id", "entities", "sentiment"])
#
# HanLP 在每个 partition 的第一条进来时懒加载一次,后续复用。
# 由于 HanLP 对象不能 pickle,这个闭包必须用 worker 端独立进程——
# 实际我们采用 collect() 到 driver 跑(数据规模 103K 行,driver 端可承载)。
# 见 spark_jobs/ner_sentiment.py 的 batch_collect() 模式。
_HANLP_TOK = None  # 进程级单例(供 process_partition 闭包用)


def _ensure_hanlp_loaded() -> None:
    global _HANLP_TOK
    if _HANLP_TOK is None:
        _HANLP_TOK = get_hanlp()


def process_partition(partition: Iterable) -> Iterable:
    """mapPartitions 用的 generator。

    每条输入 row 期望至少有 .text(str) 字段,可选 .video_id。

    Yields:
        (video_id_or_text, entities_short, sentiment) 三元组
    """
    _ensure_hanlp_loaded()
    pos_set, neg_set = load_sentiment_lexicon()

    rows = list(partition)
    if not rows:
        return
    texts = [getattr(r, "text", str(r)) for r in rows]
    ents_list = extract_entity_short(texts)
    sents = score_sentiment(texts, pos_set, neg_set)
    for r, ents, s in zip(rows, ents_list, sents):
        vid = getattr(r, "video_id", None)
        yield (vid, ents, s)


# ---------------------------------------------------------------------------
# Demo 入口(非 Spark)
# ---------------------------------------------------------------------------
def _demo() -> None:
    samples = [
        "刘德华的演唱会太棒了,yyds!",
        "高考加油,祝所有考生金榜题名",
        "这视频做的什么玩意,太烂了,差评",
        "B站弹幕文化真是绝了,哈哈哈",
        "北京上海广州的房价都太离谱了",
        "老师讲的很一般,听不太懂",
    ]
    print("=" * 60)
    print("HanLP 命名实体识别 (NER) + 情感词典打分 demo")
    print("=" * 60)

    ents = extract_entity_short(samples)
    pos, neg = load_sentiment_lexicon()
    sents = score_sentiment(samples, pos, neg)

    for text, ent_list, s in zip(samples, ents, sents):
        ent_str = ", ".join(f"{t}/{ty}" for t, ty in ent_list) or "(无)"
        marker = {"positive": "+", "negative": "-", "neutral": " "}[s]
        print(f"[{marker}] {s:8s} | {text}")
        print(f"       实体: {ent_str}")
    print("=" * 60)


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    _demo()
