-- =============================================================
-- PostgreSQL 迁移：分类特性配套
--   1. topic_words 加 scope/category 列，支持 per-category LDA
--   2. video_keywords 新表，存 TF-IDF + TextRank 双算法关键词
-- =============================================================

-- 1. topic_words 改造
--    scope='global'   → 旧数据（video_id=0 全局主题）
--    scope='category' → per-category 主题，category 存 B 站 tname
ALTER TABLE topic_words
    ADD COLUMN IF NOT EXISTS category VARCHAR(64) DEFAULT NULL,
    ADD COLUMN IF NOT EXISTS scope    VARCHAR(16) NOT NULL DEFAULT 'global';

-- 兼容旧 video_id=0 数据（已有 10 行全局主题）
UPDATE topic_words SET scope = 'global', category = NULL
 WHERE scope = 'global' AND video_id = 0;

-- 重建索引（不再单独走 video_id，统一走 scope + category）
DROP INDEX IF EXISTS idx_topic_words_video;
CREATE INDEX IF NOT EXISTS idx_topic_words_scope_category
    ON topic_words (scope, category, topic_id);

-- 唯一约束：按 scope 区分
CREATE UNIQUE INDEX IF NOT EXISTS uq_topic_global
    ON topic_words (topic_id) WHERE scope = 'global';
CREATE UNIQUE INDEX IF NOT EXISTS uq_topic_per_category
    ON topic_words (category, topic_id) WHERE scope = 'category';


-- 2. video_keywords 新表：双算法关键词（TF-IDF / TextRank）
CREATE TABLE IF NOT EXISTS video_keywords (
    id           SERIAL PRIMARY KEY,
    video_id     BIGINT NOT NULL,
    method       VARCHAR(16) NOT NULL,        -- 'tfidf' | 'textrank'
    word         VARCHAR(50) NOT NULL,
    score        DOUBLE PRECISION NOT NULL,
    rank         INT NOT NULL,
    update_time  TIMESTAMP DEFAULT NOW(),
    UNIQUE (video_id, method, word)
);

CREATE INDEX IF NOT EXISTS idx_kw_video_method_rank
    ON video_keywords (video_id, method, rank);
CREATE INDEX IF NOT EXISTS idx_kw_method
    ON video_keywords (method);


-- 3. 验证
-- SELECT scope, category, COUNT(*) FROM topic_words GROUP BY scope, category;
-- SELECT method, COUNT(*) FROM video_keywords GROUP BY method;
