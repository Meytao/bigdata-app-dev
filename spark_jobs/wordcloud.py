"""Spark 词云生成：word_freq → 词云 JSON → PostgreSQL wordcloud_data。

为每个 video 取 top-N 高频词，格式化为 [{name, value}, ...]。

用法：
    python -m spark_jobs.wordcloud
    python -m spark_jobs.wordcloud --top 100
    python -m spark_jobs.wordcloud --local-test
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import ArrayType, StringType, StructType, StructField

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.wordcloud")


# ---------- 读 PG ----------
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


# ---------- 核心计算 ----------
def build_wordcloud_json(udf_data_col: str = "json_str"):
    """构造 UDF：把 (word, freq) 行 → JSON 字符串。"""
    @F.udf(returnType=StringType())
    def _to_json(rows):
        # rows: list[Row(word=str, freq=int)]
        return json.dumps([{"name": r["word"], "value": int(r["freq"])}
                           for r in rows], ensure_ascii=False)
    return _to_json


def compute_wordcloud(df: DataFrame, top_n: int) -> DataFrame:
    """(video_id, word, freq) → (video_id, data) where data 是 JSON 字符串。"""
    to_json = build_wordcloud_json()
    # window 排序取 top N
    from pyspark.sql.window import Window
    w = Window.partitionBy("video_id").orderBy(F.col("freq").desc())
    ranked = (
        df
        .withColumn("rk", F.row_number().over(w))
        .filter(F.col("rk") <= top_n)
    )
    # 收集成结构数组 → JSON
    grouped = (
        ranked
        .groupBy("video_id")
        .agg(F.collect_list(F.struct("word", "freq")).alias("items"))
    )
    return (
        grouped
        .withColumn("data", to_json(F.col("items")))
        .select("video_id", "data")
    )


# ---------- 写 PG ----------
def write_wordcloud_to_pg(df: DataFrame) -> int:
    """upsert wordcloud_data。"""
    import psycopg2
    from psycopg2.extras import execute_values, Json

    rows = df.select("video_id", "data").collect()
    if not rows:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM wordcloud_data")
            # Json() 适配器告诉 psycopg2 走 JSONB 路径
            values = [(int(r["video_id"]), Json(json.loads(r["data"])))
                      for r in rows]
            execute_values(
                cur,
                "INSERT INTO wordcloud_data (video_id, data) "
                "VALUES %s ON CONFLICT (video_id) DO UPDATE "
                "SET data = EXCLUDED.data, update_time = NOW()",
                values,
                page_size=100,
            )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-wordcloud",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式：手写 3 个 video")
            schema = StructType([
                StructField("video_id", StringType(), True),
                StructField("word", StringType(), True),
                StructField("freq", StringType(), True),
            ])
            data = [
                ("v1", "哈哈", "10"), ("v1", "喜欢", "5"), ("v1", "赞", "3"),
                ("v2", "加油", "8"), ("v2", "高考", "7"),
                ("v3", "好吃", "12"), ("v3", "美食", "9"), ("v3", "绝", "4"),
            ]
            df = spark.createDataFrame(data, schema=schema) \
                .withColumn("freq", F.col("freq").cast("int"))
        else:
            log.info("从 PG word_freq 读")
            df = read_word_freq_from_pg(spark)
            n = df.count()
            log.info("读到 %d 条", n)
            if n == 0:
                log.warning("word_freq 表为空")
                return 1

        wc = compute_wordcloud(df, top_n=args.top)
        log.info("生成 %d 个 video 的词云", wc.count() if not args.local_test else 3)
        if args.local_test:
            wc.show(truncate=False)

        if args.local_test:
            log.info("local-test 模式，不写 PG")
            return 0

        n = write_wordcloud_to_pg(wc)
        log.info("完成: 写入 %d 条 wordcloud", n)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=100, help="每个视频取 top N 词")
    p.add_argument("--local-test", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
