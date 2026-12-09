"""Spark 实体共现:entity_mention → (entity_a, entity_b, count, video_count)。

流程:
  1. 从 PG entity_mention 读 (video_id, entity_id, count)
  2. 按 video_id 聚合成 entity_ids: array<long>
  3. 对每个视频,展开成两两 (a, b) 对,要求 a < b(符合 CHECK 约束);
     每对在同视频出现一次 → count = 1
  4. 全局聚合:count = 同 (a,b) 在所有视频里的出现对数
     video_count = 该 (a,b) 共同出现的视频数(去重)
  5. 过滤 count >= --min-count (默认 2, 去噪)
  6. 写 PG entity_cooccurrence(DELETE + INSERT,简单幂等)
  7. 写 CSV 到 data/kg_csv/edges_cooccur.csv(Neo4j 装载用)

用法:
    python -m spark_jobs.cooccurrence
    python -m spark_jobs.cooccurrence --min-count 2
    python -m spark_jobs.cooccurrence --local-test
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession, functions as F
from pyspark.sql.types import (
    ArrayType, LongType, StringType, StructField, StructType,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.cooccurrence")


# ---------- 读 PG entity_mention ----------
def read_entity_mention_from_pg(spark: SparkSession) -> DataFrame:
    return (
        spark.read
        .format("jdbc")
        .option("url", config.PG_JDBC_URL)
        .option("dbtable", "entity_mention")
        .option("user", config.PG_USER)
        .option("password", config.PG_PASSWORD)
        .option("driver", "org.postgresql.Driver")
        .load()
        .selectExpr("CAST(video_id AS BIGINT) AS video_id",
                    "CAST(entity_id AS BIGINT) AS entity_id",
                    "CAST(count AS INT) AS count")
    )


# ---------- 按 video_id 收集该视频的 entity_ids ----------
def collect_entities_by_video(mentions: DataFrame) -> DataFrame:
    """entity_mention(video_id, entity_id, count) → (video_id, entity_ids[])。

    一个视频里同一个 entity 可能在多条弹幕都出现;我们关心的是"该视频是否提到了
    该实体",所以用 set 去重,entity_ids 元素互异即可(count 不重要——共现只关心
    是否同框,不关心出现几次)。
    """
    return (
        mentions
        .groupBy("video_id")
        .agg(F.array_distinct(F.collect_list("entity_id")).alias("entity_ids"))
        .filter(F.size("entity_ids") >= 2)  # <2 个实体无共现
    )


# ---------- 单视频内两两配对 (a, b),a < b ----------
def generate_pairs(by_video: DataFrame) -> DataFrame:
    """对每行 (video_id, entity_ids[]) 用 posexplode + self-join 生成 (a, b) 对。"""
    # 给数组加 index,这样 self-join 时只取 i < j 的一半(避免重复 + 自环)
    with_idx = (
        by_video
        .select("video_id", F.posexplode("entity_ids").alias("pos", "a"))
        .select("video_id", F.col("pos").alias("i"), F.col("a").alias("a"))
    )
    # 重新 explode 另一份,join 条件 i < j,得 (a, b) with a < b
    with_j = (
        by_video
        .select("video_id", F.posexplode("entity_ids").alias("pos", "b"))
        .select("video_id", F.col("pos").alias("j"), F.col("b").alias("b"))
    )
    pairs = (
        with_idx.join(with_j, on="video_id", how="inner")
        .filter(F.col("i") < F.col("j"))
        .select("video_id",
                F.least("a", "b").alias("entity_a"),
                F.greatest("a", "b").alias("entity_b"))
    )
    return pairs


# ---------- 聚合 count + video_count ----------
def aggregate_pairs(pairs: DataFrame) -> DataFrame:
    """对 (entity_a, entity_b) 聚合:
        count       = 在所有视频里这对出现的"对数"(每视频 +1)
        video_count = 该对共同出现的视频数(去重)
    """
    return (
        pairs
        .groupBy("entity_a", "entity_b")
        .agg(
            F.count("*").alias("count"),
            F.countDistinct("video_id").alias("video_count"),
        )
    )


# ---------- 写 PG entity_cooccurrence ----------
def write_cooccurrence_to_pg(df: DataFrame) -> int:
    """DELETE + INSERT 全量,简单幂等。"""
    import psycopg2
    from psycopg2.extras import execute_values

    rows = df.select("entity_a", "entity_b", "count", "video_count").collect()
    if not rows:
        log.warning("无共现数据,跳过写 PG")
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM entity_cooccurrence")
            values = [
                (int(r["entity_a"]), int(r["entity_b"]),
                 int(r["count"]), int(r["video_count"]))
                for r in rows
            ]
            execute_values(
                cur,
                "INSERT INTO entity_cooccurrence "
                "(entity_a, entity_b, count, video_count) VALUES %s",
                values,
                page_size=500,
            )
        conn.commit()
    finally:
        conn.close()
    return len(rows)


# ---------- 写 CSV 到 data/kg_csv/edges_cooccur.csv ----------
def write_csv(df: DataFrame, path: Path) -> int:
    """写 CSV 给 Neo4j bulk import 用。
    表头:entity_a:START_ID(Entity),entity_b:END_ID(Entity),
          count:int,video_count:int
    实体名解析在 Neo4j 装载时用 entity_id → name 映射(见 entity.csv)。
    """
    rows = df.select("entity_a", "entity_b", "count", "video_count").collect()
    if not rows:
        log.warning("无共现数据,跳过写 CSV")
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("entity_a:START_ID(Entity),entity_b:END_ID(Entity),"
                "count:int,video_count:int\n")
        for r in rows:
            f.write(f"{int(r['entity_a'])},{int(r['entity_b'])},"
                    f"{int(r['count'])},{int(r['video_count'])}\n")
    return len(rows)


# ---------- 示例数据(local-test 用) ----------
SAMPLE_MENTIONS = [
    # (video_id, entity_id, count)
    (1, 1, 1), (1, 2, 1), (1, 3, 1), (1, 4, 1),  # 高考-北京, 高考-上海, ...
    (2, 5, 1), (2, 6, 1), (2, 7, 1), (2, 8, 1),  # 刘德华-周杰伦, ...
    (3, 2, 1), (3, 9, 1), (3, 10, 1),  # 北京-广州, 北京-成都, ...
    (5, 11, 1),  # 清华北大(单实体,无共现)
    (6, 12, 1), (6, 13, 1),  # 苹果-华为
]


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-cooccurrence",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式: 用内置示例 (%d 行)", len(SAMPLE_MENTIONS))
            schema = StructType([
                StructField("video_id", LongType(), True),
                StructField("entity_id", LongType(), True),
                StructField("count", LongType(), True),
            ])
            mentions = spark.createDataFrame(SAMPLE_MENTIONS, schema=schema)
        else:
            log.info("从 PG entity_mention 读")
            mentions = read_entity_mention_from_pg(spark)
            n = mentions.count()
            log.info("读到 %d 条 entity_mention", n)
            if n == 0:
                log.warning("entity_mention 为空,无共现可算")
                return 1

        by_video = collect_entities_by_video(mentions)
        n_videos = by_video.count()
        log.info("含 ≥2 实体的视频: %d", n_videos)

        pairs = generate_pairs(by_video)
        n_pairs = pairs.count()
        log.info("原始配对数 (含重复): %d", n_pairs)

        agg = aggregate_pairs(pairs)
        filtered = agg.filter(F.col("count") >= args.min_count)
        n_final = filtered.count()
        log.info("过滤后 (count >= %d): %d 对", args.min_count, n_final)

        if args.local_test:
            filtered.show(50, truncate=False)
            return 0

        if n_final == 0:
            log.warning("过滤后无数据,仍会清空 PG 旧表(若 --truncate)")
            if args.truncate:
                write_cooccurrence_to_pg(filtered)  # 触发 DELETE
            return 0

        # 写 PG(幂等:DELETE + INSERT)
        n_pg = write_cooccurrence_to_pg(filtered)
        log.info("PG entity_cooccurrence: 写入 %d 行", n_pg)

        # 写 CSV(给 Neo4j 装载)
        csv_path = config.KG_CSV_DIR / "edges_cooccur.csv"
        n_csv = write_csv(filtered, csv_path)
        log.info("CSV %s: 写入 %d 行", csv_path, n_csv)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--min-count", type=int, default=2,
                   help="过滤阈值,count < min-count 的边丢弃(默认 2)")
    p.add_argument("--truncate", action="store_true",
                   help="即使过滤后无数据,也清空 PG 旧表(默认 False)")
    p.add_argument("--local-test", action="store_true",
                   help="用内置示例,跑通流程,不打 PG 不写 CSV")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
