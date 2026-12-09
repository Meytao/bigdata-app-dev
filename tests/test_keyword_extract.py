"""测试 keyword_extract.py (TF-IDF) 的 local-test 模式。"""
from __future__ import annotations

import pytest

from spark_jobs.spark_common import get_spark_session
from spark_jobs.keyword_extract import compute_tfidf_keywords, SAMPLE_INPUT


@pytest.fixture(scope="module")
def spark():
    s = get_spark_session(app_name="test-tfidf", local_test=True)
    yield s
    s.stop()


def test_local_sample(spark):
    """4 个 video 的小语料应能跑出关键词。"""
    schema = spark.createDataFrame(
        SAMPLE_INPUT, schema="video_id string, words array<string>"
    ).schema
    from pyspark.sql.types import StructType, StructField, StringType, ArrayType
    schema = StructType([
        StructField("video_id", StringType(), True),
        StructField("words", ArrayType(StringType()), True),
    ])
    corpus = spark.createDataFrame(SAMPLE_INPUT, schema=schema)

    out = compute_tfidf_keywords(corpus, num_features=(1 << 18), top_n=3)
    rows = out.collect()

    # 4 video × 3 = 12 行
    assert len(rows) == 12, f"期望 12 行,得到 {len(rows)}"
    # rank 应在 [1, 3]
    for r in rows:
        assert 1 <= r["rk"] <= 3
    # score 应 > 0
    for r in rows:
        assert r["score"] > 0
