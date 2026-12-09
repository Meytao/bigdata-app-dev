"""Spark 弹幕趋势分析：HDFS cleaned_danmaku → 按时间桶聚合 → PG danmaku_trend。

按 (video_id, hour_bucket | day_bucket) 统计弹幕数，生成时间序列用于前端折线图。
- send_time 是 B 站弹幕的 unix timestamp（秒）
- bucket 粒度 hour 适合"看视频当天每小时弹幕峰值"，day 适合"周/月趋势"
- 默认 hour（任务书 §5.4 折线图常用粒度）

用法：
    python -m spark_jobs.danmaku_trend                  # hour bucket，从 HDFS 读全量
    python -m spark_jobs.danmaku_trend --granularity day
    python -m spark_jobs.danmaku_trend --local-test     # 不读 HDFS、不写 PG
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.danmaku_trend")


# ---------- 纯函数：time-bucket 构造器（便于单测）----------
HOUR_FMT = "yyyy-MM-dd HH:00:00"
DAY_FMT = "yyyy-MM-dd 00:00:00"

_BUCKET_FORMATS = {
    "hour": HOUR_FMT,
    "day": DAY_FMT,
}


def bucket_ts_expr(send_time_col: str = "send_time",
                   granularity: str = "hour") -> F.Column:
    """把 send_time (string unix seconds) 截到 hour/day，返回 timestamp 列。

    链路：cast(long) -> from_unixtime(fmt) -> cast(timestamp)
    - 不用 from_unixtime 缺省格式，避免依赖 spark.sql.session.timeZone
    - 用 cast(timestamp) 把 from_unixtime 的字符串转回 timestamp 写 PG
    """
    if granularity not in _BUCKET_FORMATS:
        raise ValueError(f"granularity 必须是 hour 或 day，得到: {granularity!r}")
    return (
        F.from_unixtime(F.col(send_time_col).cast("long"),
                        _BUCKET_FORMATS[granularity])
        .cast("timestamp")
        .alias("bucket_ts")
    )


# ---------- 读 HDFS ----------
def read_cleaned_from_hdfs(spark: SparkSession, path: str) -> DataFrame:
    """读 cleaned_danmaku 整个 Parquet 目录。"""
    if not path.startswith(("hdfs://", "file://", "s3://")):
        path = "hdfs://localhost:9000" + path
    return spark.read.parquet(path)


# ---------- 核心计算 ----------
def compute_trend(df: DataFrame, granularity: str = "hour",
                  min_send_time: int = 0) -> DataFrame:
    """原始 (video_id, send_time) → (video_id, bucket_ts, cnt) 时间序列。

    Args:
        df: 至少含 video_id 和 send_time (string unix seconds) 列
        granularity: hour | day
        min_send_time: 过滤掉 send_time 小于此值（秒）的行；0 = 不过滤。
            用于剔除爬虫/异常时戳，也方便 replay 测试。
    """
    bucket = bucket_ts_expr("send_time", granularity=granularity)
    filtered = df
    if min_send_time > 0:
        filtered = filtered.filter(F.col("send_time").cast("long") >= min_send_time)
    return (
        filtered
        .filter(F.col("send_time").isNotNull())
        .withColumn("bucket_ts", bucket)
        .groupBy("video_id", "bucket_ts")
        .agg(F.count(F.lit(1)).cast("int").alias("cnt"))
        .select("video_id", "bucket_ts", "cnt")
        .orderBy("video_id", "bucket_ts")
    )


# ---------- 写 PG ----------
def write_trend_to_pg(df: DataFrame) -> int:
    """upsert：先 DELETE 全表，再 INSERT ... ON CONFLICT (video_id, bucket_ts) DO UPDATE。

    全量替换的合理性：
    - 趋势表按小时桶 × 21 视频 ≈ 几百行，重算成本低
    - 跑批模式 + 单一 source of truth (cleaned Parquet)，无并发
    - 如果未来加 streaming 增量，改成 window + watermark 即可
    """
    import psycopg2
    from psycopg2.extras import execute_values

    rows = df.select("video_id", "bucket_ts", "cnt").collect()
    if not rows:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM danmaku_trend")
            values = [
                (int(r["video_id"]), r["bucket_ts"], int(r["cnt"]))
                for r in rows
            ]
            execute_values(
                cur,
                "INSERT INTO danmaku_trend (video_id, bucket_ts, cnt) "
                "VALUES %s ON CONFLICT (video_id, bucket_ts) DO UPDATE "
                "SET cnt = EXCLUDED.cnt",
                values,
                page_size=200,
            )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


# ---------- local-test 示例数据 ----------
SAMPLE_TREND_INPUT = [
    # (video_id, send_time_str)
    (1, "1780632000"), (1, "1780632300"), (1, "1780635900"),  # 06-01 跨 1 小时
    (1, "1780718400"),                                  # 06-02
    (2, "1780632000"), (2, "1780718400"),
    (3, "1780804800"),                                  # 06-03
    (4, "1780804800"), (4, "1780808400"),               # 06-03 同 1 小时
]


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-trend",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式：手写 4 个 video 跨日数据")
            df = spark.createDataFrame(
                SAMPLE_TREND_INPUT,
                schema="video_id long, send_time string",
            )
        else:
            log.info("从 HDFS 读 %s", config.HDFS_CLEAN_PATH)
            df = read_cleaned_from_hdfs(spark, config.HDFS_CLEAN_PATH)
            n_in = df.count()
            log.info("读到 %d 条 cleaned danmaku", n_in)
            if n_in == 0:
                log.warning("cleaned_danmaku 为空")
                return 1

        log.info("按 %s 聚合 (min_send_time=%d)", args.granularity, args.min_send_time)
        trend = compute_trend(df, granularity=args.granularity,
                              min_send_time=args.min_send_time)
        n_out = trend.count()
        log.info("生成 %d 行 trend 记录", n_out)

        if args.local_test or args.dry_run:
            trend.show(min(n_out, 30), truncate=False)
            if args.local_test:
                log.info("local-test 模式，不写 PG")
            else:
                log.info("dry-run 模式，不写 PG")
            return 0

        n = write_trend_to_pg(trend)
        log.info("完成: 写入 %d 条 danmaku_trend", n)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--granularity", choices=["hour", "day"], default="hour",
                   help="聚合粒度（默认 hour）")
    p.add_argument("--min-send-time", type=int, default=0,
                   help="过滤 send_time < 此值（unix 秒）")
    p.add_argument("--local-test", action="store_true",
                   help="用内置示例数据，不读 HDFS 不写 PG")
    p.add_argument("--dry-run", action="store_true",
                   help="读 HDFS 但不写 PG（用于预览）")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
