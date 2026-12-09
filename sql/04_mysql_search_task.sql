-- 数据探索任务持久化(对应 api/task_manager.py 的 TaskInfo 最小集)
-- 不存 runtime 字段: step / step_index / step_durations / logs / eta_seconds / queue_position
-- 详见 docs/superpowers/specs/2026-06-11-任务持久化与视图自动刷新-design.md §5

USE bigsys;

CREATE TABLE IF NOT EXISTS search_task (
    task_id        VARCHAR(32)  NOT NULL PRIMARY KEY  COMMENT 'uuid hex[:12]',
    keyword        VARCHAR(255) NOT NULL              COMMENT '搜索关键词',
    max_videos     INT          NOT NULL DEFAULT 10   COMMENT '本次最多爬取视频数',
    status         ENUM('queued','searching','crawling','processing',
                        'done','error','cancelled') NOT NULL DEFAULT 'queued',
    videos_found   JSON         NULL                  COMMENT '本次新增的 video_ids 数组',
    danmaku_total  INT          NOT NULL DEFAULT 0,
    error          TEXT         NULL                  COMMENT 'status=error 时的原因',
    created_at     DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    started_at     DATETIME     NULL                  COMMENT 'worker 取出时',
    finished_at    DATETIME     NULL                  COMMENT '进终态时',
    INDEX idx_created_at  (created_at),
    INDEX idx_status      (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='数据探索任务持久化';
