# Danmaku Insights · B 站弹幕大数据分析系统

一套从采集到图谱可视化的端到端视频内容分析平台。

自动采集 B 站热门视频与弹幕，经消息队列与 Spark 批 / 流计算完成分词、词频、词云、TF-IDF / TextRank 关键词、LDA 主题、情感分析、命名实体识别与实体共现；结果写入关系型数据库与 Neo4j 知识图谱，再由 FastAPI 提供 REST 接口、Vue 3 前端完成视频浏览、趋势对比、分类聚合与图谱可视化。支持在页面上直接输入关键词，触发「搜索 → 采集 → 全流水线分析 → 装载图谱」的一键任务。

---

## 功能特性

**数据采集**：`crawler/` 调用 B 站热门页与 WBI 签名搜索接口检索视频（带限速与指数退避），按播放量 / 弹幕量阈值过滤后幂等写入 MySQL；再拉取 `comment.bilibili.com/{cid}.xml` 弹幕，逐条投递到 Kafka topic `raw_danmaku`。

**离线与流式计算**（`spark_jobs/`、`flink_jobs/`）：

| 计算任务 | 说明 | 落地表 |
| --- | --- | --- |
| `flink_jobs/cleaner.py` | PySpark Structured Streaming 消费 Kafka：去 HTML / emoji / 纯数字 / 纯标点、过滤长度 < 2、按 `(video_id, content)` 去重，分区写 HDFS Parquet | HDFS `/bigsys/cleaned_danmaku` |
| `word_freq.py` / `wordcloud.py` | jieba 分词 + 停用词 + 词性过滤，产出词频与词云 | PG `word_freq`、`wordcloud_data` |
| `keyword_extract.py` / `textrank_keywords.py` | Spark `HashingTF + IDF` 与 NetworkX PageRank TextRank | PG `video_keywords` |
| `lda_topics.py` | Spark ML LDA，支持全局 / 按分类两种 scope 与 K 值范围自动搜索 | PG `topic_words` |
| `danmaku_trend.py` | 按小时 / 天时间桶聚合弹幕量 | PG `danmaku_trend` |
| `ner_sentiment.py` | HanLP 命名实体识别（nr / ns / nt / nz）+ 情感词典打分 | PG `entity`、`entity_mention`、`video_sentiment` |
| `cooccurrence.py` | 同一视频内实体两两共现统计，同时导出 Neo4j 装载 CSV | PG `entity_cooccurrence` |

**后端 API**（`api/main.py`，共 20 个 `/api` 端点，另有根路径 `/` 与 FastAPI 自带的 `/docs`；图谱与实体端点走 Redis 缓存，默认 5 分钟 TTL，响应头 `X-Cache: HIT/MISS/BYPASS`，Redis 不可用时自动降级为直查）：

| 端点 | 说明 |
| --- | --- |
| `GET /api/videos` | 视频列表：分页 + 按 `danmaku_count` / `play_count` / `pub_date` 排序 + 分类过滤 |
| `GET /api/health` | 连通性自检（api / mysql / pg） |
| `GET /api/videos/{id}/keywords`、`/api/videos/{id}/sentiment` | 单视频关键词（`method=tfidf\|textrank`）与情感分布（正 / 中 / 负 / 总数） |
| `GET /api/danmaku_stats/{id}` | 词频 TopN + 词云 + 汇总统计 |
| `GET /api/topics/{id}` | LDA 主题词，`scope=auto\|video\|category\|global` |
| `GET /api/trend` | 多视频弹幕量时序对比（最多 20 个，`hour` / `day`） |
| `GET /api/categories`、`/api/categories/{name}/videos`、`/api/categories/{name}/trend` | 分类聚合、分类视频列表、分类内时序 |
| `GET /api/cover/{id}` | 封面代理（B 站 CDN 拒绝外站 referer），带内存 LRU 缓存 |
| `GET /api/knowledge_graph/search\|expand\|full` | 图谱全文检索 + 1 跳邻域、N 跳邻域展开（1~3 跳）、按度数取 Top N 节点首屏 |
| `GET /api/entities/top` | 高频实体 Top N，可按类型过滤 |
| `POST /api/search/crawl`、`DELETE /api/search/crawl/{id}` | 提交 / 取消关键词搜索爬取任务（FIFO 队列，提交永不拒绝） |
| `GET /api/search/status\|results\|active` | 任务进度、结果与活跃任务查询 |

**前端**（`web/`，Vue 3）：8 个路由页面 —— 视频列表、视频详情、趋势对比、分类列表、分类详情、数据探索（关键词搜索爬取）、搜索结果、知识图谱。ECharts 词云 / 柱状图 / 折线图与 AntV G6 力导向图谱；Pinia 管理视频、图谱与主题三份 store，支持亮色 / 暗色切换；搜索面板实时轮询任务状态机（排队 → 搜索 → 采集 → 处理 → 完成），展示分步耗时、日志与 ETA，支持取消，历史记录持久化到 localStorage。

---

## 系统架构

```
B 站 API ──crawler/(WBI 签名·限速·退避)──► MySQL videos/crawl_log/search_task
                                        └► Kafka topic: raw_danmaku
                                                 │
      flink_jobs/cleaner.py ──────────────────────┘ 清洗 → HDFS Parquet /bigsys/cleaned_danmaku
      spark_jobs/* ────────────────────────────────┘ 词频·词云·TF-IDF·TextRank·LDA·趋势·NER+情感·共现
                                    ├─► PostgreSQL（分析结果表）
                                    └─► data/kg_csv/*.csv ─► scripts/neo4j_incremental.py ─► Neo4j
                                                       (Video/Entity/Sentiment/Keyword 节点
                                                        + MENTIONS/CO_OCCUR/BELONGS_TO 关系)
          FastAPI (api/) ◄──读── MySQL + PostgreSQL + Neo4j，Redis 5min 缓存图谱/实体
                 └─► Vue 3 前端 (web/)   Vite dev server 把 /api 代理到 :8000
```

四个关键设计：

| 设计点 | 说明 |
| --- | --- |
| 双库分工 | MySQL 存结构化低频元数据，PostgreSQL 存离线批量计算结果 |
| 队列模式 | 搜索任务进 FIFO 队列、单 worker 串行，提交接口永不拒绝，排队位置由 `queue_position` 返回 |
| 流水线可观测 | 9 步（数据清洗 → 词频统计 → 词云生成 → TF-IDF 关键词 → TextRank 关键词 → 弹幕趋势 → NER + 情感分析 → 实体共现 → 知识图谱装载）逐步记录耗时与日志并对外暴露 |
| 幂等 | 图谱装载全用 Cypher `MERGE`，Spark 写库前先清同批次旧结果，可反复重跑 |

---

## 项目结构

```
bigdata-app-dev/
├── api/                      # FastAPI 后端
│   ├── main.py               #   应用入口 + 全部 REST 路由
│   ├── db.py                 #   MySQL / PostgreSQL 连接封装
│   ├── cache.py              #   Redis 缓存（TTL + orjson）
│   ├── neo4j_client.py       #   Neo4j Bolt 客户端
│   ├── schemas.py            #   Pydantic 响应模型
│   ├── task_manager.py       #   搜索爬取任务队列与流水线编排
│   └── test_main.py          #   API 端点测试
├── crawler/                  # B 站采集：bilibili_session.py(WBI 签名/限速/退避)
│                             #   · popular_crawler.py(热门视频 → MySQL)
│                             #   · danmaku_crawler.py(弹幕 → Kafka) · pipeline.py(端到端)
├── spark_jobs/               # PySpark 离线计算任务：spark_common.py · nlp_common.py · word_freq.py
│                             #   · wordcloud.py · keyword_extract.py · textrank_keywords.py
│                             #   · lda_topics.py · danmaku_trend.py · ner_sentiment.py · cooccurrence.py
├── flink_jobs/cleaner.py     # 实时弹幕清洗（PySpark Structured Streaming）
├── scripts/                  # 运维与一次性脚本：check_all · inspect_kafka · neo4j_incremental
│                             #   · neo4j_import · backfill_video_category · build_jieba_userdict
│                             #   · crawl_missing_danmaku · download_hanlp_models · load_test_search
│                             #   · make_sample_danmaku（生成本地调试用的合成弹幕样本）
├── web/                      # Vue 3 前端：package.json · vite.config.js · index.html
│                             #   src/(main.js · App.vue · router/ · api/client.js · stores/ ·
│                             #        components/ · views/)
├── sql/                      # DDL：MySQL / PostgreSQL / 知识图谱表
├── tests/                    # pytest 套件（18 个 test_*.py + conftest.py）
├── docker/                   # docker-compose.yml + Makefile + start.sh
├── data/                     # 运行时产物目录（见「数据与产物」一节，产物不入库）
├── stopwords/                # 通用/广告/色情/政治/违法/网址 停用词 + 情感词典
└── config.py  pytest.ini  .env.example
```

---

## 技术栈

| 分类 | 组件 | 用途 |
| --- | --- | --- |
| 后端框架 | FastAPI、Uvicorn、Pydantic v2、httpx | REST 服务、校验、异步 HTTP |
| 数据库 | `pymysql`（MySQL）、`psycopg2`（PostgreSQL） | 直连驱动，未使用 ORM |
| 缓存 | `redis` + `orjson` | 图谱 / 实体接口缓存（5 分钟 TTL） |
| 图数据库 | `neo4j` 官方驱动 | 知识图谱读写 |
| 消息队列 | `kafka-python` | 弹幕生产者 |
| 计算 | Apache Spark（PySpark SQL + ML：`LDA`、`HashingTF`/`IDF`、`CountVectorizer`） | 离线批处理 |
| NLP | jieba、HanLP（分词 / 词性 / NER）、NetworkX（TextRank PageRank） | 分词、实体识别、关键词 |
| 采集 | `requests`、`python-dotenv` | 爬虫会话、配置加载 |
| 前端 | Vue 3.5、Vue Router 4、Pinia 2、Axios | 界面、路由、状态管理 |
| 前端图表 | ECharts 5 + echarts-wordcloud、AntV G6 4.8 | 词云 / 图表、力导向图谱 |
| 前端构建 | Vite 6、Vitest 4 + @vue/test-utils | 开发服务器、单元测试 |

**存储与服务**（见 `docker/docker-compose.yml`）：

| 服务 | 版本 | 用途 |
| --- | --- | --- |
| MySQL | 8.3 | 视频元数据 |
| PostgreSQL | — | 全部分析结果 |
| Neo4j | 5.20-community（预装 APOC） | 知识图谱 |
| Redis | 7（256MB + allkeys-lru） | 缓存 |
| Kafka | 3.9.2（KRaft 单节点） | 弹幕队列 |
| kafka-ui | — | Web 控制台 |
| Flink | 1.x（`optional` profile，默认不启动） | 流式计算 |

---

## 快速开始

### 1. 启动依赖服务（Docker）

```bash
cd docker
cp .env.example .env          # 按需修改 MySQL / PostgreSQL / Neo4j 密码
make up                       # 启动 mysql / postgresql / neo4j / redis / kafka / kafka-ui
make status                   # 容器状态 + scripts/check_all.py 自检
make init-db                  # 首次部署：导入 sql/ 下的 schema
```

等价写法（不依赖 make）：`./start.sh up` → `./start.sh init-db`；可选 `make optional-up` 启动 Flink 集群。

**环境变量**：根目录 `.env.example` 提供 B 站登录 Cookie（WBI 密钥会在首次爬取时自动获取并缓存到 `.wbi_cache.json`，通常无需手动填写）。`config.py` 中所有连接信息（Kafka / MySQL / PostgreSQL / HDFS / Spark / Flink / Neo4j / Redis）均支持环境变量与 `.env` 覆盖，优先级为：进程环境变量 > 项目根 `.env` > 代码内默认值。

### 2. 启动后端

```bash
pip install fastapi uvicorn pydantic httpx pymysql psycopg2 redis orjson neo4j kafka-python requests python-dotenv
uvicorn api.main:app --reload --port 8000
```

### 3. 启动前端

```bash
cd web
npm install
npm run dev                   # vite dev server
```

Vite 已配置 `/api` → `http://localhost:8000` 代理，无需额外处理跨域。

| 服务 | 命令 | 地址 |
| --- | --- | --- |
| 后端 API | `uvicorn api.main:app --reload --port 8000` | <http://localhost:8000> |
| 接口文档 | 同上 | <http://localhost:8000/docs> |
| 健康检查 | `GET /api/health` | <http://localhost:8000/api/health> |
| 前端开发服务器 | `npm run dev` | <http://localhost:5173> |
| 前端构建预览 | `npm run preview` | <http://localhost:5174> |
| Neo4j Browser | — | <http://localhost:7474> |
| kafka-ui | — | <http://localhost:9999> |

其他前端脚本：`npm run build`（产物 `dist/`）、`npm run test:unit`（Vitest）。

### 4. 采集与分析

先跑采集，再按「离线与流式计算」表逐个执行 `python -m spark_jobs.<模块名>`（各计算任务均支持 `--local-test`，本地小规模跑通且不写库），最后装载知识图谱：

```bash
python -m crawler.pipeline --pages 10 --limit 20 --workers 5   # 热门/搜索 → MySQL → 弹幕 → Kafka
python -m flink_jobs.cleaner --mode batch                      # 清洗 → HDFS
python scripts/neo4j_incremental.py                            # 装载知识图谱
```

> HDFS 与 Spark standalone 集群需自行部署（`HDFS_NAMENODE` / `HDFS_CLEAN_PATH`），`docker-compose.yml` 未包含这两项。

---

## 数据与产物

**MySQL**：`videos`（视频元数据与分类）、`crawl_log`（抓取日志）、`search_task`（搜索任务）。
**PostgreSQL**：`word_freq`、`topic_words`、`wordcloud_data`、`danmaku_trend`、`video_keywords`、`entity`、`entity_mention`、`entity_cooccurrence`、`video_sentiment`。
**Neo4j**：节点 `Video`（BV 号）、`Entity`（实体 id）、`Sentiment`（positive / neutral / negative）、`Keyword`；关系 `(Video)-[:MENTIONS {count}]->(Entity)`、`(Entity)-[:CO_OCCUR {count, video_count}]->(Entity)`、`(Video)-[:BELONGS_TO]->(Sentiment)`。

`data/` 目录下的文件是**本地运行后生成的产物**，不在版本库里，需要时按下面的方式生成：

| 文件 | 内容 | 如何生成 |
| --- | --- | --- |
| `kg_csv/entities.csv` | 实体节点导出（`entity_id,name,type`） | `python -m spark_jobs.ner_sentiment` |
| `kg_csv/mentions.csv` / `kg_csv/sentiments.csv` | 视频—实体提及边、视频—情感分布导出 | `python -m spark_jobs.ner_sentiment` |
| `kg_csv/edges_cooccur.csv` | 实体共现边导出（`entity_a,entity_b,count,video_count`） | `python -m spark_jobs.cooccurrence` |
| `jieba_userdict.txt` / `hanlp_userdict.txt` | jieba 与 HanLP 用户词典，依据视频标题 / 作者生成 | `python scripts/build_jieba_userdict.py` |
| `sample_danmaku.jsonl` | 弹幕 JSONL 样本，供离线调试与 `--local-test` 使用 | `python scripts/make_sample_danmaku.py`（合成数据） |

> 真实弹幕与真实视频元数据来自 B 站公开接口，仅存在于你自己的 MySQL / Kafka / HDFS 中。`scripts/make_sample_danmaku.py` 生成结构一致的合成样本，用于在无网络、无平台数据的情况下跑通 `--local-test` 链路。

`stopwords/` 目录：`stopword.txt`（通用停用词）与 `广告.txt`、`色情类.txt`、`政治类.txt`、`涉枪涉爆违法信息关键词.txt`、`网址.txt` 五类过滤词表，以及情感词典 `sentiment_pos.txt` / `sentiment_neg.txt`（这两个文件不参与停用词加载）。停用词由 `spark_jobs/spark_common.py:load_stopwords()` 统一加载。

---

## 测试

Python 侧使用 pytest，配置见 `pytest.ini`（`testpaths = tests api`）：

```bash
pip install pytest httpx
pytest                        # 跑全部测试
pytest tests/                 # 只跑 tests/ 目录
pytest -m "not integration"   # 排除需要真实 Kafka/MySQL/PG 的集成测试
pytest -m network             # 运行需要真实网络的用例
```

覆盖范围：爬虫纯函数（热门 / 弹幕 / 会话签名）、Spark 计算任务核心算法（词频、词云、TF-IDF、TextRank、LDA、共现）、实时清洗规则、分词与词性过滤、停用词加载、NLP 公共模块、任务队列状态机与取消、API 端点（`FastAPI TestClient`，含知识图谱与搜索接口）。

前端使用 Vitest：`cd web && npm run test:unit`。

---

## 注意事项

- `api/task_manager.py`、`spark_jobs/ner_sentiment.py`、`docker/Makefile` 与 `docker/start.sh` 中存在硬编码的 Python 解释器绝对路径，迁移到新环境前请改成本机路径（或改为 `python` / `python3`）。`docker/volumes/` 下的数据目录，以及 `.env`、`.wbi_cache.json` 同属运行时产物，不应提交到版本库。
- 仓库未提供 `requirements.txt`，上文依赖清单由源码 import 反推得到；各服务版本以 `docker/docker-compose.yml` 为准。
- `scripts/neo4j_import.py` 是尚未实现的占位脚本（抛出 `NotImplementedError`），实际装载请使用 `scripts/neo4j_incremental.py`。
- 采集时请遵守平台规则与 robots 协议，控制请求频率。
