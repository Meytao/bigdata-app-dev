-- =============================================================
-- PostgreSQL：知识图谱层（NER 实体 / 提及 / 共现 / 情感分布）
-- 数据库：mydb（与 docker-compose 中 POSTGRES_DB 一致）
-- 模式：public
--
-- 配套计划: docs/知识图谱任务.md §4.3–§4.6
-- 写入端  : spark_jobs/ner_sentiment.py
--           spark_jobs/cooccurrence.py
-- 读出端  : api/main.py 的 5 个新端点
--           (/api/videos/{id}/sentiment,
--            /api/knowledge_graph/{search,expand,full},
--            /api/entities/top)
--
-- 表设计:
--   entity             实体字典 (NR 人名 / NS 地名 / NT 机构 / NZ 其他专名)
--   entity_mention     实体在某视频中的提及次数
--   entity_cooccurrence 同一视频内两两实体共现次数
--   video_sentiment    单视频情感三档分布(positive/neutral/negative)
-- =============================================================

-- 1. 实体字典：name + type 联合唯一，避免同一实体重复入库
CREATE TABLE IF NOT EXISTS entity (
    entity_id   BIGSERIAL    PRIMARY KEY,
    name        VARCHAR(100) NOT NULL,
    type        VARCHAR(20)  NOT NULL,        -- nr / ns / nt / nz
    first_seen  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    UNIQUE (name, type)
);
CREATE INDEX IF NOT EXISTS idx_entity_type ON entity (type);

-- 2. 实体在视频中的提及次数
--    (video_id, entity_id) 复合主键保证幂等
CREATE TABLE IF NOT EXISTS entity_mention (
    video_id    BIGINT NOT NULL,
    entity_id   BIGINT NOT NULL REFERENCES entity(entity_id) ON DELETE CASCADE,
    count       INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (video_id, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_em_entity ON entity_mention(entity_id);
CREATE INDEX IF NOT EXISTS idx_em_video  ON entity_mention(video_id);

-- 3. 实体共现：同一视频内两两实体共同出现次数
--    CHECK 约束确保 (a,b) 与 (b,a) 视为同一条记录
--    count     : 共现总条数（跨视频累加）
--    video_count: 出现在多少个不同视频里
CREATE TABLE IF NOT EXISTS entity_cooccurrence (
    entity_a    BIGINT NOT NULL REFERENCES entity(entity_id) ON DELETE CASCADE,
    entity_b    BIGINT NOT NULL REFERENCES entity(entity_id) ON DELETE CASCADE,
    count       INTEGER NOT NULL DEFAULT 1,
    video_count INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (entity_a, entity_b),
    CHECK (entity_a < entity_b)
);
CREATE INDEX IF NOT EXISTS idx_ec_count       ON entity_cooccurrence(count DESC);
CREATE INDEX IF NOT EXISTS idx_ec_video_count ON entity_cooccurrence(video_count DESC);
CREATE INDEX IF NOT EXISTS idx_ec_entity_b    ON entity_cooccurrence(entity_b);

-- 4. 视频级情感三档分布
--    total 用生成列自动求和，避免应用层漏算
CREATE TABLE IF NOT EXISTS video_sentiment (
    video_id    BIGINT     PRIMARY KEY,
    positive    INTEGER    NOT NULL DEFAULT 0,
    neutral     INTEGER    NOT NULL DEFAULT 0,
    negative    INTEGER    NOT NULL DEFAULT 0,
    total       INTEGER    GENERATED ALWAYS AS (positive + neutral + negative) STORED,
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_sentiment_updated ON video_sentiment (updated_at DESC);
