-- =============================================================================
-- MySQL 初始化 — 自动建库(首次启动 docker-entrypoint-initdb.d 执行)
-- 兼容老数据:  bigsys 库若已存在则跳过
-- =============================================================================

CREATE DATABASE IF NOT EXISTS bigsys
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

-- 给 root@localhost 显式授权,允许任意主机连(本地开发够用)
CREATE USER IF NOT EXISTS 'root'@'%' IDENTIFIED BY 'your_password';
GRANT ALL PRIVILEGES ON *.* TO 'root'@'%' WITH GRANT OPTION;
FLUSH PRIVILEGES;
