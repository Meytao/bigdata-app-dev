# =============================================================================
# B 站弹幕大数据分析系统 — Docker 一键管理
# =============================================================================
# 用法:
#   make up         启动 6 个核心容器(mysql/pg/neo4j/redis/kafka/kafka-ui)
#   make down       停止容器(保留数据卷)
#   make restart    重启
#   make status     查看运行状态 + 健康检查
#   make logs       实时跟踪所有日志(Ctrl-C 退出)
#   make logs-x     只看异常/警告
#   make ps         列出容器
#   make clean      停容器 + 删数据卷(危险,丢数据)
#   make init-db    导入项目 SQL schema(01-04,首次部署必跑)
#   make cli-mysql  进入 mysql CLI
#   make cli-pg     进入 psql
#   make cli-neo4j  Neo4j Browser URL
#   make optional-up   启动 Flink(可选,项目已切到 PySpark SS)
#   make help       列出所有命令
# =============================================================================

COMPOSE       = docker compose
COMPOSE_FILE  = docker-compose.yml
PROJECT       = bigsys

.PHONY: help up down restart status logs logs-x ps clean \
        init-db cli-mysql cli-pg cli-neo4j optional-up optional-down

help:
	@echo "B 站大数据系统 — Docker 管理"
	@echo ""
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}'
	@echo ""
	@echo "项目路径: $(PWD)"

up: stop-old ## 启动核心 6 容器(先停旧 ~/soft/* 部署避免容器名冲突)
	@if [ ! -f .env ]; then \
	  echo "⚠️  .env 不存在,从 .env.example 复制"; \
	  cp .env.example .env; \
	fi
	$(COMPOSE) -f $(COMPOSE_FILE) up -d
	@echo ""
	@echo "✅ 启动完成,等待 5s 稳定后运行: make status"

stop-old: ## 停掉旧 ~/soft/* 部署的同名容器(保留数据卷)
	@stopped=0; \
	for name in mysql neo4j redis kafka kafka-ui flink-jobmanager flink-taskmanager; do \
	  cid=$$(docker ps -q -f name=^$$name$$ 2>/dev/null); \
	  if [ -n "$$cid" ]; then \
	    echo "  停旧容器: $$name ($$cid)"; \
	    docker stop $$cid >/dev/null 2>&1 && stopped=$$((stopped+1)); \
	  fi; \
	done; \
	if [ $$stopped -gt 0 ]; then \
	  echo "  共停 $$stopped 个旧容器(数据卷保留)"; \
	else \
	  echo "  无旧容器冲突"; \
	fi

down: ## 停止容器(保留数据卷)
	$(COMPOSE) -f $(COMPOSE_FILE) down

restart: ## 重启
	$(COMPOSE) -f $(COMPOSE_FILE) restart

status: ## 容器状态 + 健康检查
	@echo "=== 容器状态 ==="
	@docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}" \
	  --filter "name=mysql|postgresql|neo4j|redis|kafka|flink"
	@echo ""
	@echo "=== 自检 (scripts/check_all.py) ==="
	@cd .. && /opt/conda/envs/bigsys/bin/python scripts/check_all.py 2>&1 | tail -20

logs: ## 实时跟踪日志(Ctrl-C 退出)
	$(COMPOSE) -f $(COMPOSE_FILE) logs -f --tail=100

logs-x: ## 只看异常/警告
	$(COMPOSE) -f $(COMPOSE_FILE) logs -f --tail=200 | \
	  grep -E "ERROR|WARN|FAIL|Exception|panic" --color=always || true

ps: ## 列出容器(同 docker compose ps)
	$(COMPOSE) -f $(COMPOSE_FILE) ps

clean: ## ⚠️ 危险:停容器 + 删数据卷(所有 MySQL/PG/Neo4j/Redis/Kafka 数据清零)
	@echo "⚠️  这将删除: mysql-data / postgresql-data / neo4j-data / neo4j-logs / redis-data / kafka-data"
	@read -p "确认删除? 输入 YES 继续: " ans && [ "$$ans" = "YES" ]
	$(COMPOSE) -f $(COMPOSE_FILE) down -v

init-db: ## 导入项目 SQL schema(01-04,首次部署必跑)
	@echo "=== MySQL schema ==="
	@cd .. && \
	  for f in sql/01_mysql_create.sql sql/03_mysql_category.sql; do \
	    echo "  → $$f"; \
	    docker exec -i mysql mysql -uroot -p$$(grep MYSQL_ROOT_PASSWORD .env | cut -d= -f2) bigsys < $$f; \
	  done
	@echo "=== PostgreSQL schema ==="
	@cd .. && \
	  for f in sql/02_postgres_create.sql sql/03_postgres_keywords.sql sql/knowledge_graph.sql; do \
	    echo "  → $$f"; \
	    docker exec -i postgresql-postgresql-1 psql -U myuser -d mydb < $$f; \
	  done
	@echo ""
	@echo "✅ Schema 导入完成"

cli-mysql: ## MySQL CLI
	docker exec -it mysql mysql -uroot -p$$(grep MYSQL_ROOT_PASSWORD .env | cut -d= -f2) bigsys

cli-pg: ## psql CLI
	docker exec -it postgresql-postgresql-1 psql -U myuser -d mydb

cli-neo4j: ## Neo4j Browser URL
	@echo "→ http://localhost:7474"
	@echo "  凭据: $$grep NEO4J_AUTH .env | cut -d= -f2)"

optional-up: ## 启动 Flink(可选 profile)
	$(COMPOSE) -f $(COMPOSE_FILE) --profile optional up -d flink-jobmanager flink-taskmanager

optional-down: ## 停 Flink
	$(COMPOSE) -f $(COMPOSE_FILE) --profile optional down
