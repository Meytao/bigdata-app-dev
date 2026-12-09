-- =============================================================
-- MySQL 迁移：videos 表加 category 列（B 站 tname 分区名）
-- 兼容旧数据：列可空，旧视频 category=NULL，重爬后回填
-- =============================================================

USE bigsys;

-- 1. 加列
ALTER TABLE videos
    ADD COLUMN category VARCHAR(64) DEFAULT NULL
        COMMENT 'B站分区名（popular API tname）'
        AFTER author;

-- 2. 复合索引：(category, danmaku_count DESC) 让「分类页 + 按弹幕量排序」走索引
CREATE INDEX idx_category_danmaku ON videos (category, danmaku_count DESC);

-- 3. 验证
-- SELECT category, COUNT(*) AS n, SUM(danmaku_count) AS total
--   FROM videos GROUP BY category ORDER BY total DESC;
