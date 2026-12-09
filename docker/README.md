# B 站大数据系统 — Docker 一键编排

> 把以前散落在 `~/soft/{kafka,Neo4j,Redis,MySQL,PostgreSQL,flink}/docker-compose.yaml` 的 6 个 compose 文件合并到一个 `docker/docker-compose.yml`,通过 `make` 暴露常用操作。

## 快速开始

```bash
# 1) 首次部署 — 复制环境变量模板
cd docker
cp .env.example .env
# 编辑 .env 改密码(可选,默认值就是 config.py 里硬编码的开发密码)

# 2) 一键启动
make up

# 3) 等待 10s 让所有容器健康,然后
make status        # 容器状态 + scripts/check_all.py 自检
make init-db       # 首次部署:导入项目 SQL schema

# 4) 业务验证
open http://localhost:7474    # Neo4j Browser
open http://localhost:9999    # kafka-ui
cd .. && /opt/conda/envs/bigsys/bin/uvicorn api.main:app --host 0.0.0.0 --port 8000
cd ../web && npm run dev -- --host 0.0.0.0
open http://localhost:5173
```

## 容器清单

| 服务 | 镜像 | 端口 | 数据卷 | 用途 |
|---|---|---|---|---|
| **mysql** | mysql:8.3.0 | 3306 | `mysql_mysql-data` | B 站视频/弹幕元数据 |
| **postgresql** | bitnami/postgresql:latest | 5432 | `postgresql_postgresql_data` | 词频/主题/词云/趋势/关键词/KG |
| **neo4j** | neo4j:5.20-community | 7474 / 7687 | `neo4j_neo4j_data` / `neo4j_neo4j_logs` | 知识图谱(Video/Entity/Sentiment) |
| **redis** | redis:7-alpine | 6379 | `redis_redis_data` | KG 端点 5min 缓存 |
| **kafka** | apache/kafka:3.9.2 (KRaft) | 9092 | `kafka_kafka-data` | 弹幕消息队列 |
| **kafka-ui** | provectuslabs/kafka-ui | 9999 | (无) | Kafka Web 控制台 |
| **flink-jm/tm** | apache/flink 1.x | 8082 | (无) | **可选**,项目已切到 PySpark SS |

## 数据卷说明

**v1.3 起使用 bind mount**,数据直接存在项目 `docker/volumes/<service>/` 目录:

```
docker/volumes/
├── mysql/         # MySQL data (188 MB)
├── postgresql/    # PostgreSQL data (120 MB)
├── neo4j-data/    # Neo4j graph store (516 MB)
├── neo4j-logs/    # Neo4j logs (228 KB)
├── redis/         # Redis RDB (8 KB)
└── kafka/         # Kafka KRaft logs (820 KB)
```

- 数据卷已在 `.gitignore` 排除,不进 git
- 从旧 `~/soft/*` 迁移时,`./start.sh up` 自动停旧容器,数据通过 alpine 容器 rsync 复制到 bind mount
- 新机器首次部署:只需要 `./start.sh up` + `./start.sh init-db`,无需 `docker volume create`

## 旧 Docker Volume 迁移(v1.2 → v1.3 bind mount)

如果还握着旧 `~/soft/*` 的 Docker named volumes:

```bash
# 一键从 named volumes 复制到 bind mount:
for vol in mysql_mysql_data postgresql_postgresql_data neo4j_neo4j_data \
           neo4j_neo4j_logs redis_redis_data kafka_kafka-data; do
  case "$vol" in
    mysql_mysql_data) dst="./volumes/mysql" ;;
    postgresql_postgresql_data) dst="./volumes/postgresql" ;;
    neo4j_neo4j_data) dst="./volumes/neo4j-data" ;;
    neo4j_neo4j_logs) dst="./volumes/neo4j-logs" ;;
    redis_redis_data) dst="./volumes/redis" ;;
    kafka_kafka-data) dst="./volumes/kafka" ;;
  esac
  docker run --rm -v "$vol:/src:ro" -v "$(pwd)/$dst:/dst" \
    alpine sh -c "cp -a /src/. /dst/" && echo "✓ $vol → $dst"
done
```

## Make 命令

| 命令 | 说明 |
|---|---|
| `make up` | 启动 6 个核心容器(mysql/pg/neo4j/redis/kafka/kafka-ui) |
| `make down` | 停止容器(保留数据) |
| `make restart` | 重启 |
| `make status` | 容器状态 + `scripts/check_all.py` 自检 |
| `make logs` | 实时跟踪所有日志 |
| `make logs-x` | 只看 ERROR/WARN/Exception |
| `make ps` | 列出容器 |
| `make clean` | ⚠️ 停容器 + 删数据卷(数据全丢) |
| `make init-db` | 导入 `sql/01~04*.sql` schema |
| `make cli-mysql` | 进入 mysql CLI |
| `make cli-pg` | 进入 psql |
| `make cli-neo4j` | 打印 Neo4j Browser URL |
| `make optional-up` | 启动 Flink(profile: optional) |
| `make optional-down` | 停 Flink |
| `make help` | 命令列表 |

## 关键设计

1. **统一网络 `bigsys`** — 所有服务在一个桥接网络里,kafka-ui 能用 `kafka:9092` 直接找到 broker。
2. **健康检查** — 每个服务都配 `healthcheck:`,`depends_on: condition: service_healthy` 保证依赖顺序(如 kafka-ui 等 kafka ready)。
3. **重启策略 `unless-stopped`** — 系统空闲时容器不会被自动关(配合 v1.1 陷阱 #16 修复)。
4. **时区 `Asia/Shanghai`** — 容器时间和宿主机对齐,Kafka 日志/HDFS 分区时间正确。
5. **MySQL root 远程访问** — 初始化脚本授权 `root@%`,Spark JDBC 跨容器连不会受限。
6. **Neo4j APOC 插件** — 预装,后续 Cypher 高级查询直接用。
7. **Flink 移出默认启动** — `--profile optional`,因为项目用 PySpark SS 替代了 Flink 实时清洗(`flink_jobs/cleaner.py` 实际是 PySpark SS),Flink 容器保留作回退选项。

## 排错

| 现象 | 排查 |
|---|---|
| `make up` 报 `volume ... not found` | 旧部署没数据:`docker volume create <name>` 或用 `sed` 去 external 行 |
| mysql `Access denied` | 改完 `.env` 密码后,旧 mysql-data 里的 root 密码没同步,需 `make clean` 重置 |
| neo4j 卡在 `Starting...` | heap 给太小,改 `NEO4J_dbms_memory_heap_max__size=1024m` |
| kafka `kafka-ui` 连不上 | 看 `kafka:9092` 而非 `localhost:9092` — 容器内 DNS 解析 |
| 容器 Exited 0/255 | 系统空闲回收,`make restart` 即可(已配 restart: unless-stopped) |
| 端口冲突 | `netstat -tlnp \| grep 3306` 看谁占着,`docker stop <id>` 让位 |

## 文件结构

```
docker/
├── docker-compose.yml              # 统一编排
├── Makefile                        # 一键管理
├── .env.example                    # 环境变量模板
├── README.md                       # 本文件
├── mysql/init/
│   └── 01-create-bigsys-db.sql    # MySQL 自动建库 + 授权
├── postgres/init/
│   └── 01-extensions.sql          # PG 扩展 + 权限微调
└── flink/
    ├── conf/                       # Flink 配置(从 ~/soft/flink/my-conf/ 软链或复制)
    └── jars/                       # 自定义 JAR
```
