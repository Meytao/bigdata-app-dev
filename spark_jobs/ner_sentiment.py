"""Spark 作业:命名实体识别 + 情感分析 → PG + Neo4j 装载 CSV。

流程:
  1. 读 HDFS 清洗后 Parquet(config.HDFS_CLEAN_PATH)
     字段:video_id STRING, content STRING, date STRING (分区), ...
  2. mapPartitions → driver 端跑 HanLP NER + jieba 情感词典
     (HanLP 不能 pickle 到 executor,所以每 partition collect 到 driver 处理)
  3. 展平:
     - (name, type) → entity 表,UPSERT on conflict (name, type)
     - (video_id, name, type) → entity_mention 表,count = 该视频内出现次数
     - (video_id, sentiment) → video_sentiment 表,正/中/负 count
  4. 同时写 CSV 到 config.KG_CSV_DIR:
     - entities.csv:entity_id, name, type
     - mentions.csv:video_id, entity_id, count
     - sentiments.csv:video_id, positive, neutral, negative, total

用法:
    # local-test:内存示例数据,验证 SQL 写入,快速跑(< 1 min)
    python -m spark_jobs.ner_sentiment --mode local-test

    # full:读 HDFS 全量数据
    python -m spark_jobs.ner_sentiment --mode full

环境:
    export PYSPARK_DRIVER_PYTHON=/opt/conda/envs/bigsys/bin/python
    export PYSPARK_PYTHON=/opt/conda/envs/bigsys/bin/python
"""
from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Iterable, List, Tuple

# 强制 driver / executor 用 bigsys conda python
# (spark_common.get_spark_session 会读 sys.executable,但 caller 设了 env 就尊重 env)
_DEFAULT_PY = "/opt/conda/envs/bigsys/bin/python"
os.environ.setdefault("PYSPARK_DRIVER_PYTHON", _DEFAULT_PY)
os.environ.setdefault("PYSPARK_PYTHON", _DEFAULT_PY)

# 项目根加到 sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
from spark_jobs.nlp_common import (  # noqa: E402
    extract_entity_short,
    load_sentiment_lexicon,
    score_sentiment,
)
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.ner_sentiment")


# ---------------------------------------------------------------------------
# 输入:Parquet / JSONL
# ---------------------------------------------------------------------------
def read_hdfs_cleaned(spark, hdfs_path: str):
    """读 HDFS 清洗后 Parquet。返回 DataFrame,字段 video_id, content。

    HDFS path 默认 config.HDFS_CLEAN_PATH(/bigsys/cleaned_danmaku),
    分区:date=..., video_id=...。content 字段名沿用 cleaner.py。
    """
    df = spark.read.parquet(hdfs_path)
    # 强制取需要的两列;video_id 在 cleaner.py 是 StringType,content 也在
    return df.select("video_id", "content").filter(
        "content IS NOT NULL AND length(content) > 0"
    )


def read_local_jsonl(spark, path: str):
    """local-test fallback:从本地 JSONL 读(同 cleaner.py 的 schema)。

    支持显式 --input 路径,或在 HDFS 不可达时降级。
    """
    from pyspark.sql.types import (
        StructType, StructField, StringType,
    )

    schema = StructType([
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
    if not path.startswith(("file://", "hdfs://", "s3://")):
        path = "file://" + path
    return spark.read.schema(schema).json(path).select("video_id", "content").filter(
        "content IS NOT NULL AND length(content) > 0"
    )


# ---------------------------------------------------------------------------
# local-test 内置数据(避开 HDFS)
# ---------------------------------------------------------------------------
# 6 视频 × ~20 弹幕,覆盖人名/地名/机构名 + 正/中/负情感
SAMPLE_INPUT = [
    # video 1: 高考 (地名/事件 + 积极)
    (1, "高考加油,祝所有考生金榜题名"),
    (1, "北京上海的高考生都辛苦了"),
    (1, "高三党的坚持,yyds!"),
    (1, "加油加油,一定能考上理想大学"),
    (1, "高考第一天,希望一切顺利"),
    (1, "老师讲的太好了,听不太懂"),
    (1, "这套卷子太难了,差评"),
    # video 2: 明星演唱会 (人名/地名 + 积极)
    (2, "刘德华的演唱会太棒了,yyds!"),
    (2, "周杰伦的新歌太好听了"),
    (2, "北京工体的现场气氛太燃了"),
    (2, "陈奕迅的嗓音绝了"),
    (2, "现场太糟糕,音响有问题"),
    (2, "票太贵了,不值得"),
    # video 3: 美食 (地名 + 中性/积极)
    (3, "广州早茶真的绝了,虾饺好吃"),
    (3, "成都火锅太辣了,好吃过瘾"),
    (3, "这家店服务一般,味道还行"),
    (3, "北京烤鸭很有名,下次去试试"),
    (3, "外卖太慢了,差评"),
    # video 4: 游戏 (无实体 + 中性)
    (4, "第一关太难了,卡住了"),
    (4, "这游戏画面不错,操作也流畅"),
    (4, "氪金系统太恶心了"),
    (4, "通关了,太爽了"),
    (4, "服务器崩了,体验很差"),
    # video 5: 校园 (机构名 + 积极)
    (5, "清华北大招生开始了"),
    (5, "老师辛苦了,讲得真好"),
    (5, "校园生活真美好,怀念"),
    (5, "食堂的饭太难吃了"),
    (5, "考试周太累了"),
    # video 6: 科技 (产品 + 中性)
    (6, "苹果新手机发布了,看看"),
    (6, "华为技术真的强"),
    (6, "这产品设计太丑了"),
    (6, "程序员加班太多了,累"),
    (6, "B站弹幕文化真是绝了"),
]


def make_sample_df(spark):
    """构造 local-test DataFrame,字段 video_id (long), content (str)。"""
    from pyspark.sql.types import (
        StructType, StructField, StringType, LongType,
    )
    schema = StructType([
        StructField("video_id", LongType(), True),
        StructField("content", StringType(), True),
    ])
    return spark.createDataFrame(SAMPLE_INPUT, schema=schema)


# ---------------------------------------------------------------------------
# Driver 端 NLP 处理(避开 executor)
# ---------------------------------------------------------------------------
def process_partition(partition: Iterable) -> Iterable:
    """mapPartitions generator:每 partition 内 collect → driver 跑 HanLP + 情感。

    HanLP 模型不能 pickle 到 executor。数据规模在 demo 级(103K 行)下,
    collect 到 driver 是可承受的(几百 MB)。

    Yields:
        (video_id: int|None, content: str, entities: list[(name, type)], sentiment: str)
    """
    rows = list(partition)
    if not rows:
        return
    # 输入兼容 NamedTuple (Row) 或 tuple
    def _get(r, key, default=None):
        if hasattr(r, key):
            return getattr(r, key)
        if isinstance(r, dict):
            return r.get(key, default)
        # tuple: video_id, content
        try:
            idx = ("video_id", "content").index(key)
            return r[idx]
        except (ValueError, IndexError):
            return default

    texts = [str(_get(r, "content", "")) for r in rows]
    ents_list = extract_entity_short(texts)  # list[list[(name, type)]]
    sents = score_sentiment(texts)

    for r, ents, s in zip(rows, ents_list, sents):
        vid_raw = _get(r, "video_id", None)
        # 转 int 失败则跳过(写 PG 时 BIGINT 强转)
        try:
            vid = int(vid_raw) if vid_raw is not None else None
        except (TypeError, ValueError):
            vid = None
        content = str(_get(r, "content", ""))
        yield (vid, content, ents, s)


# ---------------------------------------------------------------------------
# 聚合:从扁平化结果生成三种结构
# ---------------------------------------------------------------------------
def aggregate(
    flat_rows: List[Tuple],
) -> Tuple[dict, dict, dict]:
    """flat_rows: list[(video_id, content, entities, sentiment)]

    Returns:
        entities: dict[(name, type)] = {first_seen_count, doc_count}
        mentions: dict[(video_id, name, type)] = count
        sentiments: dict[video_id] = {positive, neutral, negative}
    """
    entities: dict = defaultdict(lambda: {"docs": set()})
    mentions: dict = defaultdict(int)
    sentiments: dict = defaultdict(lambda: Counter())

    for vid, content, ents, sent in flat_rows:
        # 情感聚合(允许 video_id 为 None 时跳过)
        if vid is not None:
            sentiments[vid][sent] += 1
        # 实体聚合:同一 (name, type) 在同一 doc 算 1 次(不去重内部多次)
        seen_in_doc: set = set()
        for name, etype in (ents or []):
            if not name or not etype:
                continue
            key = (name, etype)
            entities[key]["docs"].add(vid)  # 跨视频 doc 去重,doc_count
            if key not in seen_in_doc:
                seen_in_doc.add(key)
                if vid is not None:
                    mentions[(vid, name, etype)] += 1
    # 转换 docs set 长度
    entities_out = {k: {"doc_count": len(v["docs"])} for k, v in entities.items()}
    return entities_out, dict(mentions), dict(sentiments)


# ---------------------------------------------------------------------------
# 写 PG:entity / entity_mention / video_sentiment
# ---------------------------------------------------------------------------
def upsert_entities(entities: dict) -> dict:
    """(name, type) → entity_id。

    先 INSERT ... ON CONFLICT DO NOTHING,再 SELECT 回填 id。
    """
    import psycopg2

    if not entities:
        return {}
    name_type_to_id: dict = {}
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            # 分批 ON CONFLICT 写入
            BATCH = 500
            keys = list(entities.keys())
            for i in range(0, len(keys), BATCH):
                batch = keys[i:i + BATCH]
                values = [(n, t) for (n, t) in batch]
                from psycopg2.extras import execute_values
                execute_values(
                    cur,
                    "INSERT INTO entity (name, type) VALUES %s "
                    "ON CONFLICT (name, type) DO NOTHING",
                    values,
                    page_size=BATCH,
                )
            conn.commit()
            # 一次性 SELECT 回填
            cur.execute("SELECT entity_id, name, type FROM entity")
            for eid, n, t in cur.fetchall():
                name_type_to_id[(n, t)] = eid
    finally:
        conn.close()
    log.info("entity upsert 完成: %d 条 → %d 个 entity_id", len(entities), len(name_type_to_id))
    return name_type_to_id


def upsert_mentions(mentions: dict, name_type_to_id: dict) -> int:
    """(video_id, name, type) → entity_mention upsert。

    mentions: dict[(video_id, name, type)] = count
    """
    import psycopg2
    from psycopg2.extras import execute_values

    if not mentions or not name_type_to_id:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    n_written = 0
    try:
        with conn.cursor() as cur:
            BATCH = 500
            rows = []
            for (vid, name, etype), cnt in mentions.items():
                eid = name_type_to_id.get((name, etype))
                if eid is None or vid is None:
                    continue
                rows.append((int(vid), int(eid), int(cnt)))
            for i in range(0, len(rows), BATCH):
                batch = rows[i:i + BATCH]
                execute_values(
                    cur,
                    "INSERT INTO entity_mention (video_id, entity_id, count) "
                    "VALUES %s "
                    "ON CONFLICT (video_id, entity_id) DO UPDATE "
                    "SET count = entity_mention.count + EXCLUDED.count",
                    batch,
                    page_size=BATCH,
                )
                n_written += len(batch)
            conn.commit()
    finally:
        conn.close()
    log.info("entity_mention upsert 完成: %d 条", n_written)
    return n_written


def upsert_sentiments(sentiments: dict) -> int:
    """video_id → (positive, neutral, negative) upsert。"""
    import psycopg2
    from psycopg2.extras import execute_values

    if not sentiments:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    n_written = 0
    try:
        with conn.cursor() as cur:
            BATCH = 500
            rows = []
            for vid, c in sentiments.items():
                if vid is None:
                    continue
                pos = int(c.get("positive", 0))
                neu = int(c.get("neutral", 0))
                neg = int(c.get("negative", 0))
                rows.append((int(vid), pos, neu, neg))
            for i in range(0, len(rows), BATCH):
                batch = rows[i:i + BATCH]
                # 注意:video_sentiment.total 是 GENERATED column,不要在 INSERT 列里
                execute_values(
                    cur,
                    "INSERT INTO video_sentiment "
                    "(video_id, positive, neutral, negative) VALUES %s "
                    "ON CONFLICT (video_id) DO UPDATE "
                    "SET positive = EXCLUDED.positive, "
                    "    neutral  = EXCLUDED.neutral, "
                    "    negative = EXCLUDED.negative, "
                    "    updated_at = NOW()",
                    batch,
                    page_size=BATCH,
                )
                n_written += len(batch)
            conn.commit()
    finally:
        conn.close()
    log.info("video_sentiment upsert 完成: %d 个视频", n_written)
    return n_written


# ---------------------------------------------------------------------------
# 写 CSV(Neo4j 装载用)
# ---------------------------------------------------------------------------
def write_csv_outputs(
    name_type_to_id: dict,
    mentions: dict,
    sentiments: dict,
    csv_dir: Path,
) -> dict:
    """写 3 个 CSV,header 与 neo4j 装载脚本约定一致。"""
    csv_dir.mkdir(parents=True, exist_ok=True)
    n_ents = n_men = n_sent = 0
    # 1) entities.csv
    p = csv_dir / "entities.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["entity_id:ID(Entity)", "name", "type"])
        for (name, etype), eid in sorted(name_type_to_id.items(), key=lambda x: x[1]):
            w.writerow([eid, name, etype])
            n_ents += 1
    log.info("写出 %s: %d 行", p, n_ents)
    # 2) mentions.csv
    p = csv_dir / "mentions.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([":START_ID(Video)", ":END_ID(Entity)", "count:int"])
        for (vid, name, etype), cnt in mentions.items():
            eid = name_type_to_id.get((name, etype))
            if eid is None or vid is None:
                continue
            w.writerow([int(vid), int(eid), int(cnt)])
            n_men += 1
    log.info("写出 %s: %d 行", p, n_men)
    # 3) sentiments.csv
    p = csv_dir / "sentiments.csv"
    with p.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow([":START_ID(Video)", "positive:int", "neutral:int", "negative:int", "total:int"])
        for vid, c in sentiments.items():
            if vid is None:
                continue
            pos = int(c.get("positive", 0))
            neu = int(c.get("neutral", 0))
            neg = int(c.get("negative", 0))
            w.writerow([int(vid), pos, neu, neg, pos + neu + neg])
            n_sent += 1
    log.info("写出 %s: %d 行", p, n_sent)
    return {"entities": n_ents, "mentions": n_men, "sentiments": n_sent}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-ner-sentiment",
        local_test=args.local_test,
    )
    spark.sparkContext.setLogLevel("WARN")
    t0 = time.time()
    try:
        # ---- 1) 读数据 ----
        if args.mode == "local-test":
            log.info("local-test 模式:用内置 %d 条示例", len(SAMPLE_INPUT))
            df = make_sample_df(spark)
        elif args.input:
            log.info("从本地 JSONL 读: %s", args.input)
            df = read_local_jsonl(spark, args.input)
            if args.limit:
                df = df.limit(args.limit)
        else:
            log.info("从 HDFS 读: %s", config.HDFS_CLEAN_PATH)
            df = read_hdfs_cleaned(spark, config.HDFS_CLEAN_PATH)
            if args.limit:
                df = df.limit(args.limit)
        n_in = df.count()
        log.info("输入行数: %d", n_in)
        if n_in == 0:
            log.warning("无输入数据,退出")
            return 1

        # ---- 2) driver 端 NLP(避免 executor 加载 HanLP OOM) ----
        # Bug 修复 (Bug #1 — 2026-06-11):旧的 coalesce(4).mapPartitions.collect() 模式,
        # mapPartitions 跑在 executor 端 Python worker,每个 task 独立加载 505MB HanLP 模型,
        # 4 并发 × ~2GB ≈ 8GB 内存压力,executor Python worker 被 OOM 杀掉,
        # JVM 端捕获为 EOFException,报 "Python worker exited unexpectedly"。
        #
        # 修复:数据规模小(<10万弹幕 ≈ 几 MB),直接 collect 到 driver,HanLP 在 driver
        # 进程内单例加载一次(@lru_cache(maxsize=1) in nlp_common),与代码注释一致。
        log.info("启动 HanLP NER + 情感分析(driver 端 collect + 单进程)...")
        rows = df.select("video_id", "content").collect()
        n_collected = len(rows)
        log.info("collect 到 driver: %d 行", n_collected)

        # 拆字段(容错:video_id 不可强转 → None)
        texts: List[str] = []
        vids: List[int | None] = []
        for r in rows:
            raw_vid = r["video_id"]
            try:
                vids.append(int(raw_vid) if raw_vid is not None else None)
            except (TypeError, ValueError):
                vids.append(None)
            texts.append(str(r["content"] or ""))

        # driver 端单进程跑 HanLP + 情感(HanLP 加载一次,行 9461 ~3-5 min)
        ents_list = extract_entity_short(texts)
        sents = score_sentiment(texts)
        flat = list(zip(vids, texts, ents_list, sents))
        log.info("driver 端处理完成: %d 行,耗时 %.1fs", len(flat), time.time() - t0)

        # ---- 3) 聚合 ----
        ents, mens, sents = aggregate(flat)
        log.info("聚合: %d unique entities, %d mentions, %d video sentiments",
                 len(ents), len(mens), len(sents))

        # ---- 4) 写 PG + CSV ----
        name_type_to_id = upsert_entities(ents)
        n_men = upsert_mentions(mens, name_type_to_id)
        n_sent = upsert_sentiments(sents)
        csv_counts = write_csv_outputs(
            name_type_to_id, mens, sents, config.KG_CSV_DIR,
        )

        log.info("=" * 60)
        log.info("完成:耗时 %.1fs", time.time() - t0)
        log.info("  输入:        %d 弹幕", n_in)
        log.info("  实体:        %d 唯一", len(name_type_to_id))
        log.info("  实体提及:    %d 写入", n_men)
        log.info("  视频情感:    %d 视频", n_sent)
        log.info("  CSV:         %s", config.KG_CSV_DIR)
        for k, v in csv_counts.items():
            log.info("    %-12s %d 行", k + ".csv", v)
        log.info("=" * 60)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser(description="Spark NER + 情感分析 → PG + Neo4j CSV")
    p.add_argument("--mode", choices=["local-test", "full"], default="local-test",
                   help="local-test:内存示例,快速验证;full:读 HDFS 全量")
    p.add_argument("--limit", type=int, default=0,
                   help="限制输入行数(0=全量);便于 CI / 调试")
    p.add_argument("--input", type=str, default="",
                   help="(可选)从本地 JSONL 读,HDFS 不可达时降级用")
    p.add_argument("--local-test", action="store_true",
                   help="(= --mode local-test 的别名)")
    args = p.parse_args()
    if args.local_test and args.mode == "full":
        args.mode = "local-test"
    if args.mode == "local-test":
        args.local_test = True

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
