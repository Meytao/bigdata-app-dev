"""spark_jobs/word_freq.py 单元测试（纯函数部分 + Spark 集成）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from spark_jobs.spark_common import get_spark_session, load_stopwords, tokenize
from spark_jobs.word_freq import DANMAKU_SCHEMA, compute_word_freq


SAMPLE_JSONL = """{"video_id":"v1","content":"陈奕恒的舞台太帅了","dmid":"1"}
{"video_id":"v1","content":"陈奕恒唱歌好听","dmid":"2"}
{"video_id":"v1","content":"接接","dmid":"3"}
{"video_id":"v1","content":"接接","dmid":"4"}
{"video_id":"v2","content":"高考加油","dmid":"5"}
{"video_id":"v2","content":"高考必胜","dmid":"6"}
"""


@pytest.fixture(scope="module")
def sample_jsonl(tmp_path_factory) -> str:
    p = tmp_path_factory.mktemp("data") / "sample.jsonl"
    p.write_text(SAMPLE_JSONL, encoding="utf-8")
    return str(p)


@pytest.fixture(scope="module")
def spark():
    """复用 local SparkSession。"""
    spark = get_spark_session(app_name="test-wordfreq", local_test=True)
    yield spark
    spark.stop()


class TestWordFreqE2E:
    """Spark 真实计算端到端：JSON → tokenize → count。"""

    def test_compute_word_freq(self, spark, sample_jsonl):
        # 读 JSON
        df = (
            spark.read
            .schema(DANMAKU_SCHEMA)
            .json("file://" + sample_jsonl)
        )
        # use_pos=False 保留 jieba.cut 行为,适合未登录词「陈奕恒」
        freq = compute_word_freq(df, use_pos=False)
        rows = {(r["video_id"], r["word"]): r["freq"] for r in freq.collect()}

        # 验证 v1 的统计
        assert rows[("v1", "陈奕恒")] == 2   # 出现 2 次
        assert rows[("v1", "舞台")] == 1
        assert rows[("v1", "接接")] == 2
        # "的" 应该是停用词
        assert ("v1", "的") not in rows
        # v2
        assert rows[("v2", "高考")] == 2
        assert rows[("v2", "加油")] == 1
        assert rows[("v2", "必胜")] == 1

    def test_compute_word_freq_total_count(self, spark, sample_jsonl):
        df = spark.read.schema(DANMAKU_SCHEMA).json("file://" + sample_jsonl)
        freq = compute_word_freq(df, use_pos=False)
        # 6 条弹幕，去停用词后总 token 数应显著 < 18（所有 2+ 字符 token）
        total = freq.agg({"freq": "sum"}).collect()[0][0]
        assert 4 <= total <= 20
