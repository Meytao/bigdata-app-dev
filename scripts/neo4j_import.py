"""Phase 6 (备用): Neo4j bulk 导入包装。

说明:目前数据规模(69 视频 + 13 实体 + 14 提及 + 16 共现 + 6 情感)远低于
neo4j-admin import 的 1k 节点下限,用 scripts/neo4j_incremental.py 的 Bolt MERGE
路径已足够。此文件留作后续数据扩到 1w+ 节点时启用。

neo4j-admin import 流程(数据量大时启用):
    1. 先停 Neo4j 容器:
        docker stop neo4j
    2. 生成 CSV 头(节点在 nodes-*.csv,关系在 relationships-*.csv)
    3. 跑 admin import(必须指向一个空 db,所以要先清 data/databases/neo4j):
        docker run --rm -v neo4j_data:/data \
            neo4j:5.20-community neo4j-admin database import neo4j \
              --nodes=/import/nodes.csv \
              --relationships=/import/rels.csv
    4. 重启 Neo4j:
        docker start neo4j

CSV 头(参照 neo4j-admin import 文档):
    nodes_Video.csv
        videoId:ID(Video)  |  title  |  author  |  category  |  :LABEL
        BV1xxx              |  标题  |  UP主  |  知识     |  Video

    nodes_Entity.csv
        entityId:ID(Entity) |  name  |  type  |  :LABEL
        1                   |  高考  |  ns   |  Entity

    nodes_Sentiment.csv
        name:ID(Sentiment) |  :LABEL
        positive           |  Sentiment
        neutral            |  Sentiment
        negative           |  Sentiment

    rels_MENTIONS.csv
        :START_ID(Video) | :END_ID(Entity) | count:int | :TYPE
        BV1xxx           | 1                | 5         | MENTIONS

    rels_CO_OCCUR.csv
        :START_ID(Entity) | :END_ID(Entity) | count:int | video_count:int | :TYPE
        1                 | 3                | 1         | 1               | CO_OCCUR

    rels_BELONGS_TO.csv
        :START_ID(Video) | :END_ID(Sentiment) | score:int | :TYPE
        BV1xxx           | positive           | 4         | BELONGS_TO

数据源(从 PG + MySQL 抽):
    MySQL.videos            → nodes_Video.csv
    PG.entity               → nodes_Entity.csv
    固定                     → nodes_Sentiment.csv
    PG.entity_mention       → rels_MENTIONS.csv
    PG.entity_cooccurrence  → rels_CO_OCCUR.csv
    PG.video_sentiment      → rels_BELONGS_TO.csv

PG video_id(1..6)→ MySQL bvid 的对齐策略同 neo4j_incremental.py。
"""
from __future__ import annotations

import sys
from pathlib import Path

# 这是一个 stub,目前不实现。Phase 6 增量路径已够用。
# 若后续数据规模 >10k 节点,按本文件头的 CSV 头格式实现即可。
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> None:
    raise NotImplementedError(
        "Bulk import 路径未启用。Phase 6 增量 MERGE 足够当前数据规模。"
        "如需启用,见文件头注释的 CSV 头格式。"
    )


if __name__ == "__main__":
    main()
