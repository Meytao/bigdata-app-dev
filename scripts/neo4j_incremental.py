"""Phase 6: Neo4j 增量装载脚本(Bolt MERGE,幂等可重跑)。

数据流:
    MySQL.videos            ──┐
    PG.entity               ──┤
    PG.entity_mention       ──┼──→ Neo4j (Bolt 事务, MERGE 幂等)
    PG.entity_cooccurrence  ──┤
    PG.video_sentiment      ──┘

节点标签:
    Video(id=bv_id)        — title, author, category
    Entity(id=entity_id)   — name, type  (nr/ns/nt/nz)
    Sentiment(name)        — positive / neutral / negative (固定 3 个)

关系:
    (Video)-[:MENTIONS    {count}]->(Entity)
    (Entity)-[:CO_OCCUR   {count, video_count}]->(Entity)
    (Video)-[:BELONGS_TO]->(Sentiment)   ← 取 sentiment 三档中 count 最大者

设计要点:
    * 所有写操作用 MERGE,无副作用,可无限重跑
    * UNIQUE 约束 + FULLTEXT 索引启动时一次性建(IF NOT EXISTS)
    * 批量提交:每 batch_size 条开一个 transaction
    * 失败回滚整批;print 进度
    * --clear 选项:先 DETACH DELETE n,谨慎使用
    * PG 端 video_id 是 1..6 的 NER 样本合成 id,与 MySQL videos.video_id(B 站 aid)不直接对应。
      这里按"PG video_id K → MySQL 第 K 条视频(bv_id 升序)"对齐,UI 上有 6 个真实视频,
      其余视频以"video N"虚拟节点呈现(若 N > MySQL 视频数)。

用法:
    python scripts/neo4j_incremental.py                   # 默认 1000 batch
    python scripts/neo4j_incremental.py --batch 500
    python scripts/neo4j_incremental.py --clear           # 全清再写(谨慎)
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Iterable

# 让脚本既可作为模块也可独立运行
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

from api.db import mysql_cursor, pg_cursor  # noqa: E402
from neo4j import GraphDatabase, Driver  # noqa: E402


# ============================================================
# Schema: 5 约束 + 1 全文索引
# ============================================================
CONSTRAINTS = [
    # 节点唯一性(单属性,Community Edition 兼容;NODE KEY 是 Enterprise 特性)
    "CREATE CONSTRAINT video_id  IF NOT EXISTS FOR (v:Video)     REQUIRE v.id   IS UNIQUE",
    "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (n:Entity)    REQUIRE n.id   IS UNIQUE",
    "CREATE CONSTRAINT sent_name IF NOT EXISTS FOR (s:Sentiment) REQUIRE s.name IS UNIQUE",
]

FULLTEXT_INDEX = (
    "CREATE FULLTEXT INDEX entity_search IF NOT EXISTS "
    "FOR (n:Entity) ON EACH [n.name]"
)


# ============================================================
# 读端
# ============================================================
def load_mysql_videos() -> list[dict]:
    """读 MySQL.videos,按 video_id 升序返回 69 行。"""
    with mysql_cursor() as cur:
        cur.execute(
            "SELECT video_id, bvid, title, author, category "
            "FROM videos ORDER BY video_id ASC"
        )
        rows = cur.fetchall()
    # 转 int,避免 numpy.int64
    return [
        {
            "video_id": int(r["video_id"]),
            "bvid": r["bvid"],
            "title": r["title"] or "",
            "author": r["author"] or "",
            "category": r["category"],
        }
        for r in rows
    ]


def load_pg_entity() -> list[dict]:
    with pg_cursor() as cur:
        cur.execute("SELECT entity_id, name, type FROM entity ORDER BY entity_id")
        return [
            {"entity_id": int(r["entity_id"]), "name": r["name"], "type": r["type"]}
            for r in cur.fetchall()
        ]


def load_pg_mention() -> list[dict]:
    with pg_cursor() as cur:
        cur.execute("SELECT video_id, entity_id, count FROM entity_mention")
        return [
            {
                "video_id": int(r["video_id"]),
                "entity_id": int(r["entity_id"]),
                "count": int(r["count"]),
            }
            for r in cur.fetchall()
        ]


def load_pg_cooccur() -> list[dict]:
    with pg_cursor() as cur:
        cur.execute("SELECT entity_a, entity_b, count, video_count FROM entity_cooccurrence")
        return [
            {
                "entity_a": int(r["entity_a"]),
                "entity_b": int(r["entity_b"]),
                "count": int(r["count"]),
                "video_count": int(r["video_count"]),
            }
            for r in cur.fetchall()
        ]


def load_pg_sentiment() -> list[dict]:
    with pg_cursor() as cur:
        cur.execute("SELECT video_id, positive, neutral, negative FROM video_sentiment")
        return [
            {
                "video_id": int(r["video_id"]),
                "positive": int(r["positive"]),
                "neutral": int(r["neutral"]),
                "negative": int(r["negative"]),
            }
            for r in cur.fetchall()
        ]


# ============================================================
# 写端
# ============================================================
def init_schema(driver: Driver) -> None:
    """5 约束 + 1 全文索引,IF NOT EXISTS,重跑无副作用。"""
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for stmt in CONSTRAINTS:
            try:
                s.run(stmt)
            except Exception as e:
                # 部分 Neo4j 5 社区版对 (a,b) IS NODE KEY 写法报错,可降级为复合唯一
                if "NODE KEY" in stmt and "equivalent" in str(e).lower():
                    fallback = stmt.replace("IS NODE KEY", "IS UNIQUE")
                    s.run(fallback)
                else:
                    raise
        s.run(FULLTEXT_INDEX)
    print(f"[schema] {len(CONSTRAINTS)} constraints + 1 fulltext index ready")


def clear_all(driver: Driver) -> None:
    """DETACH DELETE 全部节点/关系。"""
    with driver.session(database=config.NEO4J_DATABASE) as s:
        n = s.run("MATCH (n) DETACH DELETE n RETURN count(n) AS c").single()["c"]
    print(f"[clear] deleted {n} nodes + all relationships")


def _batched(items: list, size: int) -> Iterable[list]:
    for i in range(0, len(items), size):
        yield items[i : i + size]


def upsert_videos(driver: Driver, mysql_videos: list[dict],
                  pg_to_mysql: dict[int, dict | None], batch_size: int) -> int:
    """写 Video 节点。

    pg_to_mysql: PG video_id K → MySQL videos 行(完整 dict)或 None。
    K=1..N:1-based 索引到 MySQL 第 K 行,用 MySQL 行的 bvid 作为 Neo4j id
    K=真实 B 站 aid:以 video_id=K 查 MySQL,找到则用真实 bvid,找不到则 fallback
    K=None:防御性 fallback,id="v{K}",title="(orphan PG video_id)"
    """
    n_written = 0
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for pg_k, mv in pg_to_mysql.items():
            if mv is not None:
                vid = mv["bvid"]
                title = mv["title"] or ""
                author = mv["author"] or ""
                category = mv["category"]
            else:
                vid = f"v{pg_k}"
                title = "(orphan PG video_id)"
                author = ""
                category = None
            s.run(
                """
                MERGE (v:Video {id: $id})
                SET v.title    = $title,
                    v.author   = $author,
                    v.category = $category
                """,
                id=vid, title=title, author=author, category=category,
            )
            n_written += 1
    print(f"[videos] MERGE {n_written} Video nodes")
    return n_written


def upsert_sentiment_labels(driver: Driver) -> int:
    """3 个固定 Sentiment 节点。"""
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for name in ("positive", "neutral", "negative"):
            s.run("MERGE (s:Sentiment {name: $name})", name=name)
    print(f"[sentiment] MERGE 3 Sentiment nodes (positive/neutral/negative)")
    return 3


def upsert_entities(driver: Driver, entities: list[dict], batch_size: int) -> int:
    n = 0
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for chunk in _batched(entities, batch_size):
            tx = s.begin_transaction()
            for e in chunk:
                tx.run(
                    """
                    MERGE (n:Entity {id: $id})
                    SET n.name = $name,
                        n.type = $type
                    """,
                    id=e["entity_id"], name=e["name"], type=e["type"],
                )
                n += 1
            tx.commit()
    print(f"[entities] MERGE {n} Entity nodes")
    return n


def upsert_mentions(driver: Driver, mentions: list[dict],
                    pg_to_mysql: dict[int, dict | None], batch_size: int) -> int:
    """(Video)-[:MENTIONS {count}]->(Entity)"""
    n = 0
    skipped = 0
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for chunk in _batched(mentions, batch_size):
            tx = s.begin_transaction()
            for m in chunk:
                mv = pg_to_mysql.get(m["video_id"])
                vid = mv["bvid"] if mv else None
                if not vid:
                    skipped += 1
                    continue
                tx.run(
                    """
                    MATCH (v:Video {id: $vid})
                    MATCH (n:Entity {id: $eid})
                    MERGE (v)-[r:MENTIONS]->(n)
                    SET r.count = $cnt
                    """,
                    vid=vid, eid=m["entity_id"], cnt=m["count"],
                )
                n += 1
            tx.commit()
    print(f"[mentions] MERGE {n} (:Video)-[:MENTIONS]->(:Entity) ({skipped} skipped: no Video node)")
    return n


def upsert_cooccur(driver: Driver, cooccurs: list[dict], batch_size: int) -> int:
    """(Entity)-[:CO_OCCUR {count, video_count}]->(Entity)

    仅存 (a,b) 方向;前端 MATCH (n)-[r:CO_OCCUR]-(m) 双向查询。
    """
    n = 0
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for chunk in _batched(cooccurs, batch_size):
            tx = s.begin_transaction()
            for c in chunk:
                tx.run(
                    """
                    MATCH (a:Entity {id: $a})
                    MATCH (b:Entity {id: $b})
                    MERGE (a)-[r:CO_OCCUR]->(b)
                    SET r.count       = $cnt,
                        r.video_count = $vc
                    """,
                    a=c["entity_a"], b=c["entity_b"],
                    cnt=c["count"], vc=c["video_count"],
                )
                n += 1
            tx.commit()
    print(f"[cooccur] MERGE {n} (:Entity)-[:CO_OCCUR]->(:Entity)")
    return n


def upsert_sentiment_belongs(driver: Driver, sentiments: list[dict],
                              pg_to_mysql: dict[int, dict | None], batch_size: int) -> int:
    """(Video)-[:BELONGS_TO]->(Sentiment) — 取 positive/neutral/negative 中 count 最大者。"""
    n = 0
    skipped = 0
    with driver.session(database=config.NEO4J_DATABASE) as s:
        for s_row in sentiments:
            mv = pg_to_mysql.get(s_row["video_id"])
            vid = mv["bvid"] if mv else None
            if not vid:
                skipped += 1
                continue
            # 找最大档
            label = max(
                ("positive", s_row["positive"]),
                ("neutral",  s_row["neutral"]),
                ("negative", s_row["negative"]),
                key=lambda x: x[1],
            )[0]
            cnt = s_row[label]
            s.run(
                """
                MATCH (v:Video {id: $vid})
                MATCH (s:Sentiment {name: $label})
                MERGE (v)-[r:BELONGS_TO]->(s)
                SET r.score = $score
                """,
                vid=vid, label=label, score=cnt,
            )
            n += 1
    print(f"[sentiment-belong] MERGE {n} (:Video)-[:BELONGS_TO]->(:Sentiment) ({skipped} skipped)")
    return n


# ============================================================
# Orchestrator
# ============================================================
def build_mysql_idx_for_pg(mysql_videos: list[dict],
                            pg_video_ids: set[int]) -> dict[int, dict | None]:
    """PG video_id K → MySQL videos 行(完整 dict)或 None。

    三种映射:
    - K ∈ {1..len(mysql_videos)}:1-based 索引到 MySQL 第 K 行(老 NER 合成 id 习惯)
    - K > 10**10:真实 B 站 aid,以 video_id=K 查 MySQL
    - 其它(K > len(mysql_videos) 但 K ≤ 10**10):老合成 id 范围但 MySQL 行数不足 → None

    返回的 MySQL 行给 upsert_videos 直接用,无需再去搜一次。
    """
    n_mysql = len(mysql_videos)
    out: dict[int, dict | None] = {}
    for k in pg_video_ids:
        if 1 <= k <= n_mysql:
            out[k] = mysql_videos[k - 1]                 # 1-based
        elif k > 10 ** 10:
            out[k] = next((v for v in mysql_videos if int(v["video_id"]) == k), None)
        else:
            out[k] = None  # 老合成 id,MySQL 装不下
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Neo4j 增量装载(Bolt MERGE)")
    ap.add_argument("--batch", type=int, default=1000, help="每 transaction 批量")
    ap.add_argument("--clear", action="store_true", help="先 DETACH DELETE n(谨慎!)")
    ap.add_argument("--uri", default=config.NEO4J_URI, help="Neo4j Bolt URI")
    args = ap.parse_args()

    print(f"[boot] connecting to {args.uri}")
    driver = GraphDatabase.driver(args.uri, auth=(config.NEO4J_USER, config.NEO4J_PASSWORD))

    t0 = time.time()
    try:
        with driver.session(database=config.NEO4J_DATABASE) as s:
            s.run("RETURN 1").single()  # 探活
        print(f"[boot] Neo4j OK ({time.time() - t0:.2f}s)")

        if args.clear:
            clear_all(driver)

        init_schema(driver)

        # ---- 读端 ----
        print("[read] loading MySQL videos ...")
        videos = load_mysql_videos()
        print(f"[read] {len(videos)} videos")

        print("[read] loading PG entity / mention / cooccur / sentiment ...")
        entities = load_pg_entity()
        mentions = load_pg_mention()
        cooccurs = load_pg_cooccur()
        sentiments = load_pg_sentiment()
        print(
            f"[read] {len(entities)} entities, {len(mentions)} mentions, "
            f"{len(cooccurs)} co-occurs, {len(sentiments)} sentiments"
        )

        # PG video_id 是 1..6 合成 id 或真实 B 站 aid,统一映射到 MySQL 完整行
        pg_vids = set(m["video_id"] for m in mentions) | set(s["video_id"] for s in sentiments)
        pg_to_mysql = build_mysql_idx_for_pg(videos, pg_vids)
        n_mapped = sum(1 for v in pg_to_mysql.values() if v is not None)
        n_orphan = sum(1 for v in pg_to_mysql.values() if v is None)
        print(f"[map] {n_mapped} PG video_ids → MySQL, {n_orphan} orphan")

        # ---- 写端(顺序:Video/Entity/Sentiment 先,边再 MATCH) ----
        upsert_sentiment_labels(driver)
        upsert_videos(driver, videos, pg_to_mysql, args.batch)
        upsert_entities(driver, entities, args.batch)
        upsert_mentions(driver, mentions, pg_to_mysql, args.batch)
        upsert_cooccur(driver, cooccurs, args.batch)
        upsert_sentiment_belongs(driver, sentiments, pg_to_mysql, args.batch)

        # ---- 校验 ----
        with driver.session(database=config.NEO4J_DATABASE) as s:
            print("\n[verify] node counts:")
            for r in s.run(
                "MATCH (n) RETURN labels(n)[0] AS lbl, count(*) AS n "
                "ORDER BY n DESC"
            ):
                print(f"  {r['lbl']:>10}: {r['n']}")
            print("[verify] relationship counts:")
            for r in s.run(
                "MATCH ()-[r]->() RETURN type(r) AS t, count(*) AS n "
                "ORDER BY n DESC"
            ):
                print(f"  {r['t']:>12}: {r['n']}")

        print(f"\n[done] elapsed {time.time() - t0:.2f}s")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
