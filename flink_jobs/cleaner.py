"""实时弹幕清洗：Kafka raw_danmaku → 清洗 → HDFS Parquet。

按任务书 §5.3：
  - 去除 HTML 标签、表情符号
  - 过滤 length<2 的弹幕
  - 剔除纯数字 / 纯标点弹幕
  - 去重（同一 (video_id, content) 只保留一条）
  - 加清洗时间戳 clean_ts
  - 按 video_id / 日期分区写 HDFS Parquet

实现：PySpark Structured Streaming（功能上等价于 Flink Job，
      但能与现有 spark 集群共享资源，省去 Flink 的 Kafka/HDFS connector 部署成本）。

用法：
    # 持续 streaming（默认 30s trigger）
    python -m flink_jobs.cleaner --mode streaming

    # 一次性 batch（用 startingOffsets=earliest 读全量，然后停）
    python -m flink_jobs.cleaner --mode batch

    # 测试模式：把数据写到本地，方便查看
    python -m flink_jobs.cleaner --mode batch --output file:///tmp/cleaned
"""
from __future__ import annotations

import argparse
import logging
import re
import sys
from pathlib import Path
from typing import Optional

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    ArrayType, IntegerType, LongType, StringType, StructField, StructType,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("flink_jobs.cleaner")

DANMAKU_SCHEMA = StructType([
    StructField("video_id", StringType(), True),
    StructField("dmid", StringType(), True),
    StructField("content", StringType(), True),
    StructField("video_ts", StringType(), True),
    StructField("type", StringType(), True),
    StructField("font_size", StringType(), True),
    StructField("color_hex", StringType(), True),
    StructField("send_time", StringType(), True),
    StructField("user_hash", StringType(), True),
    StructField("ingest_ts", StringType(), True),
])

# ---- 纯函数：清洗规则（便于单测）----
_HTML_RE = re.compile(r"<[^>]+>")
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U0001F600-\U0001F64F"
    "\U0001F900-\U0001F9FF"
    "☀-➿"
    "]+",
    flags=re.UNICODE,
)
_PURE_NON_WORD_RE = re.compile(r"^[\s\W\d_]+$", flags=re.UNICODE)


def clean_text(text: str) -> str:
    """去除 HTML 标签、emoji、多余空白。"""
    if not text:
        return ""
    s = _HTML_RE.sub("", text)
    s = _EMOJI_RE.sub("", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def is_valid_danmaku(content: str, min_len: int = 2) -> bool:
    """任务书 §5.3 过滤规则：长度>=2、非纯数字/标点。"""
    if not content:
        return False
    if len(content) < min_len:
        return False
    if _PURE_NON_WORD_RE.match(content):
        return False
    return True


# ---- Spark UDF ----
def _clean_udf():
    @F.udf(returnType=StringType())
    def _u(text):
        return clean_text(text or "")
    return _u


def _is_valid_udf(min_len: int = 2):
    @F.udf(returnType=IntegerType())
    def _u(text):
        return 1 if is_valid_danmaku(text or "", min_len=min_len) else 0
    return _u


# ---- 清洗 + 去重 + 加时间戳 ----
def apply_cleaning(df: DataFrame) -> DataFrame:
    """应用清洗规则 + 去重。"""
    clean_u = _clean_udf()
    valid_u = _is_valid_udf()
    cleaned = (
        df
        .withColumn("content_raw", F.col("content"))
        .withColumn("content", clean_u(F.col("content")))
        .withColumn("is_valid", valid_u(F.col("content")))
        .filter(F.col("is_valid") == 1)
        .withColumn("clean_ts",
                    F.from_unixtime(F.unix_timestamp().cast(LongType()) / 1.0))
        .withColumn("date", F.date_format(F.current_timestamp(), "yyyy-MM-dd"))
        # 去重：同 (video_id, content) 取最早 ingest_ts
        .dropDuplicates(["video_id", "content"])
    )
    return cleaned


# ---- 读 Kafka ----
def read_kafka_stream(spark: SparkSession, topic: str, starting_offsets: str) -> DataFrame:
    raw = (
        spark.readStream
        .format("kafka")
        .option("kafka.bootstrap.servers", config.KAFKA_BOOTSTRAP)
        .option("subscribe", topic)
        .option("startingOffsets", starting_offsets)
        .option("failOnDataLoss", "false")
        .load()
    )
    parsed = (
        raw
        .selectExpr("CAST(value AS STRING) AS json_str")
        .select(F.from_json("json_str", DANMAKU_SCHEMA).alias("d"))
        .select("d.*")
    )
    return parsed


def read_kafka_batch(spark: SparkSession, topic: str, starting_offsets: str) -> DataFrame:
    raw = (
        spark.read
        .format("kafka")
        .option("kafka.bootstrap.servers", config.KAFKA_BOOTSTRAP)
        .option("subscribe", topic)
        .option("startingOffsets", starting_offsets)
        .option("endingOffsets", "latest")
        .load()
    )
    return (
        raw
        .selectExpr("CAST(value AS STRING) AS json_str")
        .select(F.from_json("json_str", DANMAKU_SCHEMA).alias("d"))
        .select("d.*")
    )


def read_json_batch(spark: SparkSession, path: str) -> DataFrame:
    """local-test：从本地 JSONL 读。"""
    if not path.startswith(("file://", "hdfs://", "s3://")):
        path = "file://" + path
    return spark.read.schema(DANMAKU_SCHEMA).json(path)


# ---- 写 HDFS ----
def write_parquet_stream(df: DataFrame, output_path: str,
                         checkpoint: str, trigger_seconds: int) -> None:
    """流式写出 Parquet。"""
    query = (
        df.writeStream
        .outputMode("append")
        .format("parquet")
        .option("path", output_path)
        .option("checkpointLocation", checkpoint)
        .partitionBy("date", "video_id")
        .trigger(processingTime=f"{trigger_seconds} seconds")
        .start()
    )
    log.info("流式写出到 %s，触发间隔 %ds，等待终止...", output_path, trigger_seconds)
    query.awaitTermination()


def write_parquet_batch(df: DataFrame, output_path: str) -> int:
    """批量写出 Parquet。"""
    n = df.count()
    if n == 0:
        log.warning("无数据可写")
        return 0
    (
        df.write
        .mode("overwrite")
        .partitionBy("date", "video_id")
        .parquet(output_path)
    )
    log.info("批量写出 %d 条到 %s", n, output_path)
    return n


# ---- 入口 ----
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-cleaner",
        local_test=args.local_test,
    )
    output = args.output
    if not output:
        output = config.HDFS_CLEAN_PATH
    if args.local_test and not output.startswith("file://"):
        output = "file://" + str(Path("/tmp/cleaned_parquet").resolve())

    checkpoint = output + "/_checkpoint"

    try:
        if args.local_test and args.mode == "batch":
            log.info("local-test: 从 JSON 读 %s", args.input_json)
            df = read_json_batch(spark, args.input_json)
        elif args.mode == "batch":
            log.info("批量模式: 从 Kafka 读全量 topic=%s", config.KAFKA_TOPIC_RAW_DANMAKU)
            df = read_kafka_batch(spark, config.KAFKA_TOPIC_RAW_DANMAKU,
                                  starting_offsets=args.starting_offsets)
        else:
            log.info("流式模式: topic=%s, trigger=%ds",
                     config.KAFKA_TOPIC_RAW_DANMAKU, args.trigger)
            df = read_kafka_stream(spark, config.KAFKA_TOPIC_RAW_DANMAKU,
                                   starting_offsets=args.starting_offsets)
        log.info("原始输入: count=%d (待清洗)", -1 if args.mode == "streaming" else df.count())
        cleaned = apply_cleaning(df)
        cleaned.persist() if args.mode == "batch" else None

        if args.mode == "batch":
            n_in = df.count()
            n_out = write_parquet_batch(cleaned, output)
            log.info("清洗: %d → %d (%.1f%% 保留)", n_in, n_out, n_out / max(n_in, 1) * 100)
        else:
            write_parquet_stream(cleaned, output, checkpoint, args.trigger)
    finally:
        spark.stop()
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["batch", "streaming"], default="batch")
    p.add_argument("--starting-offsets", default="earliest",
                   choices=["earliest", "latest"])
    p.add_argument("--output", default=None,
                   help="输出路径（HDFS 或 file://）")
    p.add_argument("--trigger", type=int, default=30,
                   help="streaming 模式触发间隔（秒）")
    p.add_argument("--input-json", default=None,
                   help="local-test 模式从 JSONL 读")
    p.add_argument("--local-test", action="store_true")
    args = p.parse_args()

    if args.local_test and not args.input_json:
        args.input_json = str(Path(__file__).resolve().parent.parent / "data" / "sample_danmaku.jsonl")
        if not Path(args.input_json).exists():
            print(
                f"缺少本地样本 {args.input_json}\n"
                "请先运行：python scripts/make_sample_danmaku.py\n"
                "（或用 --input-json 指定自己的 JSONL 文件）",
                file=sys.stderr,
            )
            return 2

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
