"""Spark TextRank 关键词提取：word_freq → 网络图 PageRank → video_keywords。

TextRank 算法:
  1. 对每篇 doc,把 token 当节点
  2. 共现窗口 (默认 2) 内两两连边
  3. PageRank 迭代到收敛
  4. 取 Top-N 节点 (按 PR 分数)

实现说明:
  - PySpark 没有内置 TextRank, 用 NetworkX 在 driver 端 per-doc 跑
  - 每个 doc 截断到 max_words 词, 避免热门视频 corpus 太大
  - 全 doc 数 (21 视频) 不多, driver 单机跑 OK

数据流:
  PG.word_freq → 按 video 聚合 → driver collect → per-doc TextRank → write PG

用法:
    python -m spark_jobs.textrank_keywords
    python -m spark_jobs.textrank_keywords --window 3 --top 20 --max-words 5000
    python -m spark_jobs.textrank_keywords --local-test
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    ArrayType, StringType, StructType, StructField,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.textrank")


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


def make_corpus(df: DataFrame, max_words: int = 5000) -> list[tuple[str, list[str]]]:
    """把 word_freq 聚合成 (video_id, words[]) driver 端 list。

    max_words 截断: 防止热门视频 corpus 太大。
    """
    rows = (
        df
        .withColumn("w", F.expr("array_repeat(word, freq)"))
        .groupBy("video_id")
        .agg(F.flatten(F.collect_list("w")).alias("words"))
        .filter(F.size("words") > 0)
        .select("video_id", "words")
        .collect()
    )
    out = []
    for r in rows:
        words = list(r["words"])
        if len(words) > max_words:
            # 截断: 取前 max_words 词（保留头部信息）
            words = words[:max_words]
        out.append((r["video_id"], words))
    return out


# ---------- 核心: 单 doc TextRank ----------
def textrank_one_doc(words: list[str], window: int = 2,
                     top_n: int = 20, damping: float = 0.85,
                     max_iter: int = 50, tol: float = 1e-4) -> list[tuple[str, float]]:
    """对单篇 doc 跑 TextRank, 返回 [(word, score), ...] 长度 = top_n。

    节点: 每个 token
    边: 窗口内两两共现
    权重: 简单无权 (PageRank 默认)
    """
    import networkx as nx

    if not words:
        return []
    if len(words) == 1:
        # 退化: 单节点图 PR=1
        return [(words[0], 1.0)]
    # 去重保序, 建图
    G = nx.Graph()
    for i, w in enumerate(words):
        if w not in G:
            G.add_node(w)
        # 与窗口内前 word 连边
        for j in range(max(0, i - window), i):
            wj = words[j]
            if w == wj:
                continue
            if G.has_edge(w, wj):
                G[wj][w]["weight"] = G[wj][w].get("weight", 1) + 1
            else:
                G.add_edge(wj, w, weight=1)

    if G.number_of_edges() == 0:
        # 全部重复或无共现
        return [(w, 1.0) for w in list(dict.fromkeys(words))[:top_n]]

    try:
        pr = nx.pagerank(G, alpha=damping, max_iter=max_iter, tol=tol)
    except nx.PowerIterationFailedConvergence:
        pr = nx.pagerank(G, alpha=damping, max_iter=max_iter, tol=tol / 10)

    ranked = sorted(pr.items(), key=lambda x: -x[1])
    return ranked[:top_n]


# ---------- 跑全部 doc ----------
def run_textrank(corpus: list[tuple[str, list[str]]], **kwargs) -> list[dict]:
    """corpus: [(video_id, words)] → [(video_id, word, score, rank), ...]"""
    out = []
    for vid, words in corpus:
        log.info("[textrank] video=%s, words=%d", vid, len(words))
        top = textrank_one_doc(words, **kwargs)
        for rk, (w, score) in enumerate(top, 1):
            out.append({
                "video_id": vid, "word": w,
                "score": float(score), "rank": rk,
            })
    return out


# ---------- 写 PG ----------
def write_keywords_to_pg(rows: list[dict], method: str = "textrank") -> int:
    """upsert video_keywords。"""
    import psycopg2
    from psycopg2.extras import execute_values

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
                (int(r["video_id"]), method, r["word"], float(r["score"]), int(r["rank"]))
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


# ---------- local-test 示例 ----------
SAMPLE_INPUT = [
    ("v1", ["喜欢", "陈奕恒", "接接", "喜欢", "帅", "陈奕恒", "接接", "哈哈"]),
    ("v2", ["加油", "高考", "考试", "加油", "努力", "高考", "考试", "考试"]),
    ("v3", ["美食", "好吃", "做菜", "好吃", "美食", "好吃", "做菜", "美味"]),
    ("v4", ["游戏", "好玩", "通关", "游戏", "好玩", "游戏", "通关", "好玩"]),
]


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-textrank",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式：用内置示例")
            corpus = SAMPLE_INPUT
        else:
            log.info("从 PG word_freq 读")
            wf = read_word_freq_from_pg(spark)
            n = wf.count()
            log.info("读到 %d 条 word_freq", n)
            if n == 0:
                log.warning("word_freq 为空")
                return 1
            log.info("聚合 corpus ...")
            corpus = make_corpus(wf, max_words=args.max_words)
            log.info("共 %d 个 video corpus", len(corpus))

        rows = run_textrank(
            corpus, window=args.window, top_n=args.top,
            damping=args.damping, max_iter=args.max_iter,
        )
        log.info("生成 %d 条关键词", len(rows))
        if args.local_test:
            from collections import defaultdict
            grp = defaultdict(list)
            for r in rows:
                grp[r["video_id"]].append((r["word"], r["score"]))
            for vid, items in grp.items():
                log.info("video=%s → %s", vid, items)
            return 0

        n = write_keywords_to_pg(rows, method="textrank")
        log.info("完成: 写入 %d 条 TextRank 关键词", n)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--top", type=int, default=20, help="每视频取 top N 关键词")
    p.add_argument("--window", type=int, default=2, help="共现窗口大小")
    p.add_argument("--max-words", type=int, default=5000,
                   help="单 doc 最大词数（截断防 OOM）")
    p.add_argument("--damping", type=float, default=0.85, help="PageRank damping")
    p.add_argument("--max-iter", type=int, default=50, help="PageRank 最大迭代")
    p.add_argument("--local-test", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
