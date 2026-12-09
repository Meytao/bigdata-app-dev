-- =============================================================
-- PostgreSQL：分析结果（词频、主题词、词云 JSON）
-- 数据库：mydb（与 docker-compose 中 POSTGRES_DB 一致）
-- 模式：public
-- =============================================================

-- 注意：BIGINT 引用 MySQL 的 video_id 仅为业务关联（弱约束），不强 FK
--       以便两端可独立扩缩

-- 1. 词频：每行 = (video_id, word) 的出现次数
CREATE TABLE IF NOT EXISTS word_freq (
    id          BIGSERIAL    PRIMARY KEY,
    video_id    BIGINT       NOT NULL,
    word        VARCHAR(64)  NOT NULL,
    freq        INTEGER      NOT NULL DEFAULT 0,
    update_time TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (video_id, word)
);
CREATE INDEX IF NOT EXISTS idx_word_freq_video   ON word_freq (video_id);
CREATE INDEX IF NOT EXISTS idx_word_freq_freq    ON word_freq (video_id, freq DESC);
CREATE INDEX IF NOT EXISTS idx_word_freq_update  ON word_freq (update_time DESC);

-- 2. 主题词：每行 = 一个视频的一个主题（K 个主题 / 视频）
--    words / weights 用 TEXT[] 与 FLOAT[] 平行存储
CREATE TABLE IF NOT EXISTS topic_words (
    id          BIGSERIAL    PRIMARY KEY,
    video_id    BIGINT       NOT NULL,
    topic_id    INTEGER      NOT NULL,
    words       TEXT[]       NOT NULL,
    weights     FLOAT[]      NOT NULL,
    update_time TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (video_id, topic_id)
);
CREATE INDEX IF NOT EXISTS idx_topic_words_video ON topic_words (video_id);

-- 3. 词云：每行 = 一个视频的词云 JSON（前端直接渲染）
--    data 形如：[{name: "哈哈", value: 500}, ...]
CREATE TABLE IF NOT EXISTS wordcloud_data (
    video_id    BIGINT       PRIMARY KEY,
    data        JSONB        NOT NULL,
    update_time TIMESTAMP    NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_wordcloud_update ON wordcloud_data (update_time DESC);

-- 4. 弹幕趋势：按天 / 小时聚合（可选，前端折线图用）
CREATE TABLE IF NOT EXISTS danmaku_trend (
    id          BIGSERIAL    PRIMARY KEY,
    video_id    BIGINT       NOT NULL,
    bucket_ts   TIMESTAMP    NOT NULL,
    cnt         INTEGER      NOT NULL DEFAULT 0,
    UNIQUE (video_id, bucket_ts)
);
CREATE INDEX IF NOT EXISTS idx_trend_video_ts ON danmaku_trend (video_id, bucket_ts);
