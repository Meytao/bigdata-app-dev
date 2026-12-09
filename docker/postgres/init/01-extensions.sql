-- =============================================================================
-- PostgreSQL 初始化 — bitnami 镜像已在 POSTGRES_DB/USER/PASSWORD 创建 mydb/myuser
-- 这里放项目专用扩展(若有需要)和权限微调
-- =============================================================================

-- 项目当前 schema 不依赖扩展,留空壳;未来加 vector/pg_trgm 之类时改这里
-- CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
-- CREATE EXTENSION IF NOT EXISTS "pg_trgm";

-- 允许 myuser 从任意 host 连(本地开发;生产应限定子网)
GRANT ALL PRIVILEGES ON DATABASE mydb TO myuser;
GRANT ALL ON SCHEMA public TO myuser;
ALTER SCHEMA public OWNER TO myuser;
