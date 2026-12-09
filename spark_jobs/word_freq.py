"""Spark 词频分析：Kafka raw_danmaku → jieba → PostgreSQL word_freq。

读模式：从 Kafka 最早开始，读到当前 offset 后停止（非 streaming）。
写模式：先清空同 batch video 的旧结果，再 batch upsert 到 PG。

用法：
    python -m spark_jobs.word_freq                       # 读全部未处理
    python -m spark_jobs.word_freq --videos 116xxx,116yyy # 指定 video_id
    python -m spark_jobs.word_freq --local-test          # 本地小规模跑（不入 PG）
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Iterable

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import ArrayType, StringType, StructType, StructField

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import (  # noqa: E402
    get_spark_session, load_stopwords, tokenize,
)

log = logging.getLogger("spark_jobs.word_freq")

# Kafka 弹幕 JSON 的 schema
DANMAKU_SCHEMA = StructType([
    StructField("video_id", StringType(), True),
    StructField("content", StringType(), True),
    StructField("video_ts", StringType(), True),
    StructField("type", StringType(), True),
    StructField("send_time", StringType(), True),
    StructField("dmid", StringType(), True),
    StructField("user_hash", StringType(), True),
    StructField("ingest_ts", StringType(), True),
])


# ---- 核心计算（纯函数 + Spark UDF） ----
def tokenize_udf_factory(use_pos: bool = True):
    """构造一个 UDF 闭包，捕获 stopwords + 词性过滤开关。"""
    sw = load_stopwords()

    @F.udf(returnType=ArrayType(StringType()))
    def _tokenize(text: str) -> list[str]:
        return tokenize(text or "", sw, use_pos=use_pos)

    return _tokenize


def compute_word_freq(df: DataFrame, use_pos: bool = True) -> DataFrame:
    """从弹幕 DataFrame → (video_id, word, freq) DataFrame。

    Args:
        df: 弹幕 DataFrame,必须含 video_id 和 content 列
        use_pos: True 用 jieba.posseg 词性过滤（更干净,默认）;
                 False 退回 jieba.cut（更快,语气词会混入）
    """
    tok_udf = tokenize_udf_factory(use_pos=use_pos)
    # 1. 切词 + explode
    tokenized = (
        df
        .filter(F.col("content").isNotNull() & (F.length("content") > 0))
        .withColumn("word", F.explode(tok_udf(F.col("content"))))
        .select("video_id", "word")
    )
    # 2. 按 (video_id, word) 计数
    freq = (
        tokenized
        .groupBy("video_id", "word")
        .agg(F.count("*").alias("freq"))
    )
    return freq


# ---- Kafka 读 ----
def read_from_kafka(spark: SparkSession, topic: str,
                    starting_offsets: str = "earliest") -> DataFrame:
    """Kafka → 弹幕 DataFrame。"""
    raw = (
        spark.read
        .format("kafka")
        .option("kafka.bootstrap.servers", config.KAFKA_BOOTSTRAP)
        .option("subscribe", topic)
        .option("startingOffsets", starting_offsets)
        .option("endingOffsets", "latest")
        .load()
    )
    # value 是 bytes → JSON → schema 列
    parsed = (
        raw
        .selectExpr("CAST(value AS STRING) AS json_str")
        .select(F.from_json("json_str", DANMAKU_SCHEMA).alias("d"))
        .select("d.*")
    )
    return parsed


def read_from_json(spark: SparkSession, path: str | Path) -> DataFrame:
    """从本地 JSONL 读（测试用）。"""
    p = str(path)
    if not p.startswith(("hdfs://", "file://", "s3://")):
        p = "file://" + p
    return (
        spark.read
        .schema(DANMAKU_SCHEMA)
        .json(p)
    )


# ---- PG 写 ----
def write_to_pg(df: DataFrame, video_ids: Iterable[str] | None = None) -> int:
    """UPSERT 到 PostgreSQL word_freq。

    先删除该批 video 的旧记录（幂等），再批量 insert。
    """
    import psycopg2
    from psycopg2.extras import execute_values

    rows = df.select("video_id", "word", "freq").collect()
    if not rows:
        log.info("无数据可写")
        return 0

    # video_id 在 PG 是 BIGINT，统一转 int
    target_videos = (
        [int(v) for v in video_ids] if video_ids
        else sorted({int(r["video_id"]) for r in rows})
    )
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            if target_videos:
                cur.execute(
                    "DELETE FROM word_freq WHERE video_id = ANY(%s)",
                    (target_videos,),
                )
                log.info("清理 %d 个 video 的旧词频", len(target_videos))
            values = [(int(r["video_id"]), r["word"], int(r["freq"])) for r in rows]
            execute_values(
                cur,
                "INSERT INTO word_freq (video_id, word, freq) "
                "VALUES %s ON CONFLICT (video_id, word) "
                "DO UPDATE SET freq = EXCLUDED.freq, update_time = NOW()",
                [(vid, w, f) for vid, w, f in values],
                page_size=500,
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(rows)


# ---- 入口 ----
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-wordfreq",
        local_test=args.local_test,
    )
    try:
        if args.input_json:
            log.info("从本地 JSON 读: %s", args.input_json)
            df = read_from_json(spark, args.input_json)
        else:
            log.info("从 Kafka 读 topic=%s offset=%s",
                     config.KAFKA_TOPIC_RAW_DANMAKU,
                     args.starting_offsets)
            df = read_from_kafka(spark, config.KAFKA_TOPIC_RAW_DANMAKU,
                                 starting_offsets=args.starting_offsets)

        if args.videos:
            video_list = [v.strip() for v in args.videos.split(",") if v.strip()]
            df = df.filter(F.col("video_id").isin(video_list))
            log.info("限定视频: %s", video_list)

        n_in = df.count()
        log.info("输入弹幕: %d", n_in)
        if n_in == 0:
            log.warning("无输入数据，退出")
            return 0

        freq = compute_word_freq(df, use_pos=not args.no_pos)
        # 过滤低频（<=1 几乎都是噪声，但保留选择权）
        if args.min_freq > 1:
            freq = freq.filter(F.col("freq") >= args.min_freq)

        if args.local_test:
            freq.show(20, truncate=False)
            log.info("local-test 模式，不写 PG")
            return 0

        n_out = write_to_pg(freq, video_ids=args.videos.split(",") if args.videos else None)
        log.info("完成: 写入 %d 条 (video, word) 记录", n_out)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--videos", type=str, default=None,
                   help="逗号分隔的 video_id 列表")
    p.add_argument("--starting-offsets", type=str, default="earliest",
                   choices=["earliest", "latest"])
    p.add_argument("--min-freq", type=int, default=2, help="过滤低频")
    p.add_argument("--input-json", type=str, default=None,
                   help="从本地 JSONL 读（用于测试）")
    p.add_argument("--no-pos", action="store_true",
                   help="关闭词性过滤(用 jieba.cut 不用 posseg,更快但语气词混入)")
    p.add_argument("--local-test", action="store_true", help="本地小规模跑")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
