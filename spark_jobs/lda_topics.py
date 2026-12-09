"""Spark LDA 主题词分析：word_freq → LDA(K) → PostgreSQL topic_words。

支持两种 scope：
  - global   : 全局一个 LDA 模型（兼容旧行为，video_id 编码为 0 写 PG）
  - category : 按 MySQL videos.category 分组，每组跑一个 LDA 模型
               PG 行用 (scope='category', category=<name>, topic_id=k) 区分

调参能力：
  --k-range "5,15,2"   K 在 [5,15] 步长 2 自动搜,用 logLikelihood 选最优,输出 perplexity
  --max-iter 50        迭代次数
  --doc-concentration auto  Spark LDA 自动学习 alpha
  --topic-concentration auto Spark LDA 自动学习 beta

用法：
    python -m spark_jobs.lda_topics                          # 全局 K=10
    python -m spark_jobs.lda_topics --scope category        # 按分类
    python -m spark_jobs.lda_topics --scope both --k-range "5,15,2"
    python -m spark_jobs.lda_topics --local-test
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from pyspark.ml.clustering import LDA
from pyspark.ml.feature import CountVectorizer, IDF
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import (
    ArrayType, DoubleType, IntegerType, StringType, StructType, StructField,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
from spark_jobs.spark_common import get_spark_session  # noqa: E402

log = logging.getLogger("spark_jobs.lda_topics")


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


# ---------- 读 MySQL videos 拿 category 映射 ----------
def read_video_category_from_mysql(spark: SparkSession) -> DataFrame:
    """读 MySQL videos 表的 (video_id, category) 映射。"""
    return (
        spark.read
        .format("jdbc")
        .option("url", config.MYSQL_JDBC_URL)
        .option("dbtable", "videos")
        .option("user", config.MYSQL_USER)
        .option("password", config.MYSQL_PASSWORD)
        .option("driver", "com.mysql.cj.jdbc.Driver")
        .load()
        .selectExpr("CAST(video_id AS STRING) AS video_id",
                    "category")
    )


# ---------- 把 word_freq 拼成 (group_key, words: array) ----------
def make_corpus_by(df: DataFrame, group_col: str) -> DataFrame:
    """把 (group_key, word, freq) 拼成 (group_key, words: array)。

    重复 word  freq 次（array_repeat）。
    """
    expanded = (
        df
        .withColumn("w", F.expr(f"array_repeat(word, freq)"))
        .groupBy(group_col)
        .agg(F.flatten(F.collect_list("w")).alias("words"))
    )
    return expanded.filter(F.size("words") > 0)


# ---------- LDA 训练 ----------
def train_lda(corpus: DataFrame, k: int, max_iter: int = 30,
              doc_conc: float | str = -1.0,
              topic_conc: float | str = -1.0,
              seed: int = 42):
    """训练 LDA 模型。返回 (model, vocabulary, log_likelihood)。

    doc_conc / topic_conc 传 "auto" 触发 Spark 自动学习。
    传 float 则用固定值；默认 -1.0 = Spark 默认 (50/k 和 1.0)。
    """
    cv = CountVectorizer(inputCol="words", outputCol="raw_features",
                         minDF=1, minTF=1)
    cv_model = cv.fit(corpus)
    featurized = cv_model.transform(corpus)

    idf = IDF(inputCol="raw_features", outputCol="features")
    idf_model = idf.fit(featurized)
    rescaled = idf_model.transform(featurized)

    # Spark LDA 参数
    lda_kwargs = dict(
        k=k, maxIter=max_iter, seed=seed,
        featuresCol="features", optimizer="online",
    )
    if doc_conc == "auto":
        lda_kwargs["docConcentration"] = "auto"
    elif isinstance(doc_conc, (int, float)) and doc_conc > 0:
        lda_kwargs["docConcentration"] = float(doc_conc)
    if topic_conc == "auto":
        lda_kwargs["topicConcentration"] = "auto"
    elif isinstance(topic_conc, (int, float)) and topic_conc > 0:
        lda_kwargs["topicConcentration"] = float(topic_conc)

    lda = LDA(**lda_kwargs)
    model = lda.fit(rescaled)
    log_ll = model.logLikelihood(rescaled)
    return model, cv_model.vocabulary, log_ll


# ---------- 提 top-N 词 ----------
def extract_topics(spark: SparkSession, lda_model, vocab: list,
                   top_n: int) -> DataFrame:
    """lda_model → (topic, words, weights) DataFrame。"""
    desc = lda_model.describeTopics(maxTermsPerTopic=top_n)
    vocab_b = spark._sc.broadcast(vocab)

    def indices_to_words(indices):
        v = vocab_b.value
        return [v[i] for i in indices]

    def round_weights(weights):
        return [float(round(w, 4)) for w in weights]

    udf_words = F.udf(indices_to_words, ArrayType(StringType()))
    udf_round = F.udf(round_weights, ArrayType(DoubleType()))

    return (
        desc
        .withColumn("words", udf_words(F.col("termIndices")))
        .withColumn("weights", udf_round(F.col("termWeights")))
        .select("topic", "words", "weights")
    )


# ---------- 写 PG topic_words（支持 scope + category） ----------
def write_topics_to_pg(topics_rows: list[dict]) -> int:
    """topics_rows: list of {topic_id, words, weights, scope, category, video_id}。

    video_id 仅作兼容保留: scope='global' 时填 0, scope='category' 时填 -hash(category) % 10^9。
    主区分走 (scope, category, topic_id) + partial unique index。
    """
    import psycopg2
    from psycopg2.extras import execute_values

    if not topics_rows:
        return 0
    conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                            user=config.PG_USER, password=config.PG_PASSWORD,
                            dbname=config.PG_DB)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            # 先全清（批处理 + 单一 source of truth）
            cur.execute("DELETE FROM topic_words")
            values = [
                (
                    int(r.get("video_id", 0)),
                    int(r["topic_id"]),
                    list(r["words"]),
                    [float(w) for w in r["weights"]],
                    r.get("scope", "global"),
                    r.get("category"),
                )
                for r in topics_rows
            ]
            execute_values(
                cur,
                "INSERT INTO topic_words "
                "(video_id, topic_id, words, weights, scope, category) "
                "VALUES %s",
                values,
                page_size=100,
            )
        conn.commit()
    finally:
        conn.close()
    return len(topics_rows)


# ---------- 工具: 根据 scope 把 (topic, words, weights) DF 包装成行 dict ----------
def _df_to_rows(df: DataFrame, scope: str, category: str | None = None,
                video_id_fallback: int = 0) -> list[dict]:
    rows = df.select("topic", "words", "weights").collect()
    out = []
    for r in rows:
        out.append({
            "topic_id": int(r["topic"]),
            "words": list(r["words"]),
            "weights": [float(w) for w in r["weights"]],
            "scope": scope,
            "category": category,
            "video_id": video_id_fallback,
        })
    return out


def _category_to_video_id(category: str) -> int:
    """把分类名编码成负数 video_id（仅用于兼容旧 API,实际区分走 scope/category）。"""
    h = abs(hash(category)) % 10**9
    return -h


# ---------- K 自动搜: 返回 (best_k, log_ll, all_results) ----------
def auto_search_k(corpus: DataFrame, k_range: tuple[int, int, int],
                  max_iter: int) -> tuple[int, float, list[dict]]:
    """K 从 k_range[0] 到 k_range[1] 步长 k_range[2] 跑一遍,选 logLikelihood 最大。"""
    best_k, best_ll, results = k_range[0], float("-inf"), []
    for k in range(k_range[0], k_range[1] + 1, k_range[2]):
        log.info("[auto-k] 试 K=%d ...", k)
        try:
            _, _, ll = train_lda(corpus, k=k, max_iter=max_iter)
            results.append({"k": k, "log_likelihood": float(ll)})
            if ll > best_ll:
                best_ll, best_k = float(ll), k
        except Exception as e:
            log.warning("[auto-k] K=%d 失败: %s", k, e)
    return best_k, best_ll, results


# ---------- 示例数据 ----------
SAMPLE_LDA_INPUT = [
    # (video_id, [word, word, ...])  模拟 word_freq 展开后的 corpus
    ("v1", ["哈哈", "喜欢", "陈奕恒", "接接", "喜欢", "帅"]),
    ("v2", ["加油", "高考", "考试", "加油", "努力", "高考"]),
    ("v3", ["美食", "好吃", "做菜", "好吃", "美食", "好吃"]),
    ("v4", ["游戏", "好玩", "通关", "游戏", "好玩"]),
]


# ---------- 入口 ----------
def run(args) -> int:
    spark = get_spark_session(
        app_name=f"{config.SPARK_APP_NAME}-lda",
        local_test=args.local_test,
    )
    try:
        if args.local_test:
            log.info("local-test 模式：用内置示例语料")
            schema = StructType([
                StructField("video_id", StringType(), True),
                StructField("words", ArrayType(StringType()), True),
            ])
            corpus = spark.createDataFrame(SAMPLE_LDA_INPUT, schema=schema)
            # local-test 跑 global 即可
            best_k, ll, results = (config.LDA_TOPICS, 0.0, [])
            lda_model, vocab, _ = train_lda(corpus, k=best_k, max_iter=args.max_iter)
            topics = extract_topics(spark, lda_model, vocab, top_n=args.top_words)
            log.info("提取到 %d 个主题, top-%d 词", best_k, args.top_words)
            topics.show(best_k, truncate=False)
            return 0

        # 读 word_freq
        log.info("从 PG word_freq 读")
        wf = read_word_freq_from_pg(spark)
        n_wf = wf.count()
        log.info("读到 %d 条 word_freq 记录", n_wf)
        if n_wf == 0:
            log.warning("word_freq 表为空,先跑 word_freq")
            return 1

        all_topic_rows: list[dict] = []

        # ---- scope=global ----
        if args.scope in ("global", "both", "all"):
            log.info("=" * 50)
            log.info("[global] 训练全局 LDA")
            log.info("=" * 50)
            corpus_g = make_corpus_by(wf, "video_id")
            if args.k_range:
                lo, hi, step = (int(x) for x in args.k_range.split(","))
                log.info("K 自动搜: [%d, %d] 步长 %d", lo, hi, step)
                best_k, best_ll, results = auto_search_k(
                    corpus_g, (lo, hi, step), args.max_iter)
                log.info("auto-k 结果: %s", json.dumps(results, ensure_ascii=False))
                log.info("选 K=%d (logLikelihood=%.2f)", best_k, best_ll)
            else:
                best_k = args.k
            lda_model, vocab, _ = train_lda(
                corpus_g, k=best_k, max_iter=args.max_iter,
                doc_conc=args.doc_concentration,
                topic_conc=args.topic_concentration,
            )
            topics = extract_topics(spark, lda_model, vocab, top_n=args.top_words)
            rows = _df_to_rows(topics, scope="global", category=None, video_id_fallback=0)
            all_topic_rows.extend(rows)
            log.info("global: 生成 %d 个主题", len(rows))

        # ---- scope=category ----
        if args.scope in ("category", "both", "all"):
            log.info("=" * 50)
            log.info("[category] 按分类训练 LDA")
            log.info("=" * 50)
            cat = read_video_category_from_mysql(spark)
            # join word_freq with category
            joined = (
                wf.join(cat, on="video_id", how="inner")
                .filter(F.col("category").isNotNull() & (F.col("category") != ""))
            )
            n_join = joined.count()
            log.info("word_freq 中带 category 的行: %d", n_join)
            if n_join == 0:
                log.warning("无带 category 的数据,跳过 per-category LDA")
            else:
                # 修复:按 video_id 分文档(不再合并整个分类成 1 个超文档),
                # 然后保留 category 列用于 per-category filter。
                # 之前用 make_corpus_by(joined,"category") 把每分类合成 1 doc,
                # 导致 LDA 单文档训练数学上无意义,每个 K 主题都是同一分布的切片。
                corpus_per_video = make_corpus_by(joined, "video_id")
                # 把 category 重新 join 回 (corpus_per_video 只剩 video_id+words)
                corpus_with_cat = corpus_per_video.join(cat, on="video_id", how="inner")
                # 每个分类各跑一次
                rows_per_cat = (corpus_with_cat
                                .groupBy("category")
                                .agg(F.count("video_id").alias("n_videos"))
                                .collect())
                for r in rows_per_cat:
                    category = r["category"]
                    n_videos = int(r["n_videos"])  # 真正的视频数
                    sub = corpus_with_cat.filter(F.col("category") == category) \
                                         .select("video_id", "words")
                    if n_videos < 2:
                        log.info("[category=%s] 仅 %d 个视频,跳过 (LDA 需 ≥2 文档)",
                                 category, n_videos)
                        continue
                    # K 自适应: 小分类 K=2-3, 大分类 K=min(args.k, n_videos)
                    k = min(args.k, n_videos) if n_videos >= args.k else min(3, n_videos)
                    k = max(2, k)
                    log.info("[category=%s] n_videos=%d, K=%d",
                             category, n_videos, k)
                    try:
                        lda_model, vocab, _ = train_lda(
                            sub, k=k, max_iter=args.max_iter,
                            doc_conc=args.doc_concentration,
                            topic_conc=args.topic_concentration,
                        )
                        topics = extract_topics(spark, lda_model, vocab, top_n=args.top_words)
                        rows = _df_to_rows(
                            topics, scope="category",
                            category=category,
                            video_id_fallback=_category_to_video_id(category),
                        )
                        all_topic_rows.extend(rows)
                        log.info("[category=%s] 生成 %d 个主题", category, len(rows))
                    except Exception as e:
                        log.warning("[category=%s] 训练失败: %s", category, e)

        # ---- scope=video ----
        if args.scope in ("video", "all"):
            log.info("=" * 50)
            log.info("[video] 按单视频训练 LDA (每个视频 1 个模型)")
            log.info("=" * 50)
            cat_map = read_video_category_from_mysql(spark)
            # 每个视频 1 个文档。K 自适应: unique_words <50 跳过(数据太稀疏),
            # 否则 K = min(args.k, unique_words//30), 至少 2 最多 5
            corpus_v = make_corpus_by(wf, "video_id").withColumn(
                "n_unique", F.size("words")
            ).join(cat_map, on="video_id", how="inner")
            rows_per_video = corpus_v.select("video_id", "n_unique", "category").collect()
            n_done = 0
            for r in rows_per_video:
                n_unique = int(r["n_unique"])
                if n_unique < 50:
                    log.debug("[video=%s] unique_words=%d < 50,跳过", r["video_id"], n_unique)
                    continue
                k = min(5, max(2, n_unique // 30))
                sub = corpus_v.filter(F.col("video_id") == r["video_id"]) \
                              .select("video_id", "words")
                try:
                    lda_model, vocab, _ = train_lda(
                        sub, k=k, max_iter=args.max_iter,
                        doc_conc=args.doc_concentration,
                        topic_conc=args.topic_concentration,
                    )
                    topics = extract_topics(spark, lda_model, vocab, top_n=args.top_words)
                    rows = _df_to_rows(
                        topics, scope="video",
                        category=r["category"],
                        video_id_fallback=int(r["video_id"]),
                    )
                    all_topic_rows.extend(rows)
                    n_done += 1
                except Exception as e:
                    log.warning("[video=%s] 训练失败: %s", r["video_id"], e)
            log.info("[video] 完成 %d 个视频的 LDA", n_done)

        # ---- 写 PG ----
        if not all_topic_rows:
            log.warning("无主题可写,退出")
            return 1
        n = write_topics_to_pg(all_topic_rows)
        log.info("完成: 共写入 %d 条主题 (scope=%s)", n, args.scope)
        return 0
    finally:
        spark.stop()


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--scope", choices=["global", "category", "video", "both", "all"],
                   default="global", help="LDA 范围(默认 global;both=global+category;all=global+category+video)")
    p.add_argument("--k", type=int, default=config.LDA_TOPICS,
                   help="主题数(scope=global 时用; category 模式按 corpus 大小自适应)")
    p.add_argument("--k-range", type=str, default=None,
                   help="K 自动搜, 格式 'lo,hi,step' 如 '5,15,2'")
    p.add_argument("--top-words", type=int, default=config.LDA_TOP_WORDS)
    p.add_argument("--max-iter", type=int, default=50, help="LDA 迭代次数(默认 50)")
    p.add_argument("--doc-concentration", type=str, default="-1.0",
                   help="alpha: 传 'auto' 自动学, 传 float 固定值")
    p.add_argument("--topic-concentration", type=str, default="-1.0",
                   help="beta: 同上")
    p.add_argument("--local-test", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
