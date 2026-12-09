"""测试 lda_topics.py 的核心算法(纯函数 + Spark local-test)。"""
from __future__ import annotations

import pytest

from spark_jobs.spark_common import get_spark_session
from spark_jobs.lda_topics import train_lda, extract_topics


@pytest.fixture(scope="module")
def spark():
    s = get_spark_session(app_name="test-lda", local_test=True)
    yield s
    s.stop()


def test_train_lda_returns_loglikelihood(spark):
    """训练 LDA 后应返回 (model, vocab, logLikelihood)。"""
    from pyspark.ml.linalg import Vectors
    from pyspark.sql.types import StructType, StructField, StringType, ArrayType
    from spark_jobs.lda_topics import SAMPLE_LDA_INPUT

    schema = StructType([
        StructField("video_id", StringType(), True),
        StructField("words", ArrayType(StringType()), True),
    ])
    corpus = spark.createDataFrame(SAMPLE_LDA_INPUT, schema=schema)

    model, vocab, ll = train_lda(corpus, k=2, max_iter=10)
    assert model is not None
    assert len(vocab) > 0
    # logLikelihood 是 float
    assert isinstance(float(ll), float)


def test_extract_topics_shape(spark):
    """extract_topics 应输出 (topic, words, weights) 三列。"""
    from pyspark.sql.types import StructType, StructField, StringType, ArrayType
    from spark_jobs.lda_topics import SAMPLE_LDA_INPUT

    schema = StructType([
        StructField("video_id", StringType(), True),
        StructField("words", ArrayType(StringType()), True),
    ])
    corpus = spark.createDataFrame(SAMPLE_LDA_INPUT, schema=schema)
    model, vocab, _ = train_lda(corpus, k=3, max_iter=10)
    topics = extract_topics(spark, model, vocab, top_n=5)
    rows = topics.collect()
    # 3 个 topic
    assert len(rows) == 3
    for r in rows:
        # words 和 weights 长度一致
        assert len(r["words"]) == len(r["weights"])
        # words 都是 vocab 里的
        for w in r["words"]:
            assert w in vocab
        # weights 是 float
        for w in r["weights"]:
            assert isinstance(float(w), float)
