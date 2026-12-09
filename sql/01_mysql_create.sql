-- =============================================================
-- MySQL：视频元数据（结构化、低更新）
-- 数据库：bigsys
-- 字符集：utf8mb4（支持 emoji 等四字节字符）
-- =============================================================

CREATE DATABASE IF NOT EXISTS bigsys
    DEFAULT CHARACTER SET utf8mb4
    DEFAULT COLLATE utf8mb4_unicode_ci;

USE bigsys;

-- 视频基本信息（一行 = 一个 B 站视频）
CREATE TABLE IF NOT EXISTS videos (
    video_id    BIGINT       PRIMARY KEY          COMMENT 'B站 aid',
    bvid        VARCHAR(20)  NOT NULL UNIQUE      COMMENT 'B站 bvid',
    title       VARCHAR(255) NOT NULL             COMMENT '视频标题',
    author      VARCHAR(100)                      COMMENT 'UP主',
    play_count  BIGINT       DEFAULT 0            COMMENT '播放量',
    danmaku_count BIGINT     DEFAULT 0            COMMENT '弹幕量（爬取时）',
    pub_date    DATE                              COMMENT '发布日期',
    cover_url   VARCHAR(512)                      COMMENT '封面 URL',
    duration    INT          DEFAULT 0            COMMENT '时长（秒）',
    created_at  TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
    updated_at  TIMESTAMP    DEFAULT CURRENT_TIMESTAMP
                                     ON UPDATE CURRENT_TIMESTAMP,
    INDEX idx_play_count   (play_count),
    INDEX idx_danmaku_count (danmaku_count),
    INDEX idx_pub_date     (pub_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='视频元数据';

-- 爬取运行日志（辅助排错与幂等去重）
CREATE TABLE IF NOT EXISTS crawl_log (
    id          BIGINT       PRIMARY KEY AUTO_INCREMENT,
    video_id    BIGINT       NOT NULL,
    source      VARCHAR(32)  NOT NULL             COMMENT 'popular / danmaku',
    status      VARCHAR(16)  NOT NULL             COMMENT 'success / failed',
    msg         TEXT,
    created_at  TIMESTAMP    DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_video_source (video_id, source),
    INDEX idx_created_at  (created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='爬取日志';
