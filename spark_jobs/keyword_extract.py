"""Spark TF-IDF 关键词提取：word_freq → HashingTF + IDF → video_keywords。

流程：
  1. 从 PG word_freq 读 (video_id, word, freq)
  2. 按 video_id 聚合成 words: array<string>（重复 word freq 次）
  3. HashingTF (numFeatures=1<<18) → IDF
  4. 对每个 video 取 TF-IDF Top-N (默认 20) → (video_id, word, score, rank)
  5. 写 PG video_keywords (method='tfidf')

用法：
    python -m spark_jobs.keyword_extract
    python -m spark_jobs.keyword_extract --top 20 --num-features 262144
    python -m spark_jobs.keyword_extract --local-test
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pyspark.ml.feature import HashingTF, IDF
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    ArrayType, IntegerType, StringType, StructType, StructField,
)
from pyspark.sql.window import Window

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.keyword_extract")


# ---------- 读 PG word_freq ----------
def read_word_freq_from_pg(spark: SparkSession) -> DataFrame:
    return (
        spark.read
        .format("jdbc")
        .option("url", config.PG_JDBC_URL)
        .option("dbtable", "word_freq")
        .option("user", config.PG_USER)
        .option("password", config.PG_PASSWORD)
        .option("driver", "org.postgresql.Driver")
        .load()
        .selectExpr("CAST(video_id AS STRING) AS video_id",
                    "word", "CAST(freq AS INT) AS freq")
    )


# ---------- (video_id, word, freq) → (video_id, words: array) ----------
def make_corpus(df: DataFrame) -> DataFrame:
    return (
        df
        .withColumn("w", F.expr("array_repeat(word, freq)"))
        .groupBy("video_id")
        .agg(F.flatten(F.collect_list("w")).alias("words"))
        .filter(F.size("words") > 0)
    )


# ---------- 词 → 整数 hash id（反向需用 HashingTF 内部 index2word 思路） ----------
# HashingTF 是有损的（多个词会 hash 到同一 bucket）。
# 为了能拿到具体 word,这里用一个 trick: 把 (word, hash_bucket) 都存下,
# 训练完 IDF 后用 explode + join 还原成 word 级别的 score。

def compute_tfidf_keywords(corpus: DataFrame, num_features: int,
                           top_n: int) -> DataFrame:
    """对每个 video 取 TF-IDF Top-N 关键词。

    关键步骤:
      1. HashingTF 走整篇 words → 稀疏向量 (raw_features)
      2. IDF fit → rescaled
      3. 为了能按"具体 word"取 top,做一个 explode 还原:
         对每篇 doc, 把 (word, count_in_doc) 拿出来,自己算 TF;
         然后 sum across all docs of term freq (DF) → 简易 IDF
         这样能精确到 word 级别, 不用反向查 hash bucket。
    """
    # === Spark 自带 HashingTF + IDF（参考用, 输出是 bucket id 不好还原 word）===
    hashing = HashingTF(inputCol="words", outputCol="raw_features",
                        numFeatures=num_features)
    featurized = hashing.transform(corpus)
    idf = IDF(inputCol="raw_features", outputCol="features")
    idf_model = idf.fit(featurized)

    # === 自实现: 词级别 TF-IDF（更准, 输出具体 word）===
    # 1) DF: 每个词出现在多少 doc
    # 注意: explode 必须保留 video_id 列,否则 countDistinct(video_id) 报错
    df_table = (
        corpus
        .select("video_id", F.explode("words").alias("word"))
        .filter(F.col("word").isNotNull() & (F.length("word") > 0))
        .groupBy("word")
        .agg(F.countDistinct("video_id").alias("df"))
    )
    # 2) TF per (video, word)
    tf = (
        corpus
        .select("video_id", F.explode("words").alias("word"))
        .filter(F.col("word").isNotNull() & (F.length("word") > 0))
        .groupBy("video_id", "word")
        .agg(F.count("*").alias("tf"))
    )
    # 3) join, 算 tf * log(N / df)
    n_docs = corpus.count()
    log_n_over_df = F.log(F.lit(n_docs) / F.col("df"))
    scored = (
        tf.join(df_table, on="word", how="inner")
        .withColumn("score", F.col("tf") * log_n_over_df)
    )
    # 4) per video 取 top_n
    w = Window.partitionBy("video_id").orderBy(F.col("score").desc())
    ranked = (
        scored
        .withColumn("rk", F.row_number().over(w))
        .filter(F.col("rk") <= top_n)
        .select("video_id", "word", "score", "rk")
    )
    return ranked


# ---------- 写 PG video_keywords ----------
def write_keywords_to_pg(df: DataFrame, method: str = "tfidf") -> int:
    """upsert video_keywords。"""
    import psycopg2
    from psycopg2.extras import execute_values

    rows = df.select("video_id", "word", "score", "rk").collect()
    if not rows:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM video_keywords WHERE method=%s", (method,))
            values = [
                (int(r["video_id"]), method, r["word"], float(r["score"]), int(r["rk"]))
                for r in rows
            ]
            execute_values(
                cur,
                "INSERT INTO video_keywords (video_id, method, word, score, rank) "
                "VALUES %s ON CONFLICT (video_id, method, word) "
                "DO UPDATE SET score=EXCLUDED.score, rank=EXCLUDED.rank, "
                "              update_time=NOW()",
                values,
                page_size=500,
            )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


# ---------- 示例数据 ----------
SAMPLE_INPUT = [
    # (video_id, [word, word, ...])
    ("v1", ["哈哈", "喜欢", "陈奕恒", "接接", "喜欢", "帅", "陈奕恒"]),
    ("v2", ["加油", "高考", "考试", "加油", "努力", "高考", "考试"]),
    ("v3", ["美食", "好吃", "做菜", "好吃", "美食", "好吃", "做菜"]),
    ("v4", ["游戏", "好玩", "通关", "游戏", "好玩", "游戏"]),
]


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-tfidf",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式：用内置示例")
            schema = StructType([
                StructField("video_id", StringType(), True),
                StructField("words", ArrayType(StringType()), True),
            ])
            corpus = spark.createDataFrame(SAMPLE_INPUT, schema=schema)
        else:
            log.info("从 PG word_freq 读")
            wf = read_word_freq_from_pg(spark)
            n = wf.count()
            log.info("读到 %d 条 word_freq", n)
            if n == 0:
                log.warning("word_freq 为空")
                return 1
            corpus = make_corpus(wf)
            log.info("corpus videos: %d", corpus.count())

        kw = compute_tfidf_keywords(corpus, num_features=args.num_features,
                                    top_n=args.top)
        log.info("生成关键词 (top-%d per video)", args.top)
        if args.local_test:
            kw.show(50, truncate=False)

        if args.local_test:
            log.info("local-test 模式,不写 PG")
            return 0

        n = write_keywords_to_pg(kw, method="tfidf")
        log.info("完成: 写入 %d 条 TF-IDF 关键词", n)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=20, help="每视频取 top N 关键词")
    p.add_argument("--num-features", type=int, default=(1 << 18),
                   help="HashingTF 桶数（仅用于 Spark 自带 TF-IDF, 实际我们走自实现）")
    p.add_argument("--local-test", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
