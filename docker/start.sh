#!/usr/bin/env bash
# =============================================================================
# B 站大数据系统 — Docker 一键管理(纯 bash 版,不依赖 make)
# =============================================================================
# 用法:
#   ./start.sh up           启动 6 个核心容器
#   ./start.sh down         停止
#   ./start.sh restart      重启
#   ./start.sh status       状态 + 自检
#   ./start.sh logs         跟踪日志
#   ./start.sh logs-x       只看错误
#   ./start.sh ps           列出容器
#   ./start.sh clean        ⚠️ 停容器 + 删数据卷
#   ./start.sh init-db      导入 SQL schema
#   ./start.sh mysql        进入 mysql CLI
#   ./start.sh pg           进入 psql
#   ./start.sh neo4j        打印 Neo4j Browser URL
#   ./start.sh opt-up       启动 Flink(可选)
#   ./start.sh opt-down     停 Flink
#   ./start.sh help         命令列表
# =============================================================================

set -euo pipefail

cd "$(dirname "$0")"
COMPOSE="docker compose"
COMPOSE_FILE="docker-compose.yml"

stop_old() {
  local stopped=0
  for name in mysql neo4j redis kafka kafka-ui flink-jobmanager flink-taskmanager; do
    local cid
    cid=$(docker ps -q -f name="^${name}$" 2>/dev/null || true)
    if [ -n "$cid" ]; then
      echo "  停旧容器: $name ($cid)"
      docker stop "$cid" >/dev/null 2>&1 && stopped=$((stopped + 1))
    fi
  done
  if [ "$stopped" -gt 0 ]; then
    echo "  共停 $stopped 个旧容器(数据卷保留)"
  else
    echo "  无旧容器冲突"
  fi
}

cmd_up() {
  if [ ! -f .env ]; then
    echo "⚠️  .env 不存在,从 .env.example 复制"
    cp .env.example .env
  fi
  stop_old
  $COMPOSE -f "$COMPOSE_FILE" up -d
  echo ""
  echo "✅ 启动完成,等待 5s 稳定后运行: $0 status"
}

cmd_down()        { $COMPOSE -f "$COMPOSE_FILE" down; }
cmd_restart()     { $COMPOSE -f "$COMPOSE_FILE" restart; }
cmd_logs()        { $COMPOSE -f "$COMPOSE_FILE" logs -f --tail=100; }
cmd_logs_x()      { $COMPOSE -f "$COMPOSE_FILE" logs -f --tail=200 | grep -E "ERROR|WARN|FAIL|Exception|panic" --color=always || true; }
cmd_ps()          { $COMPOSE -f "$COMPOSE_FILE" ps; }
cmd_optional_up() { $COMPOSE -f "$COMPOSE_FILE" --profile optional up -d flink-jobmanager flink-taskmanager; }
cmd_optional_down(){ $COMPOSE -f "$COMPOSE_FILE" --profile optional down; }

cmd_status() {
  echo "=== 容器状态 ==="
  docker ps --format "table {{.Names}}\t{{.Status}}\t{{.Ports}}" \
    --filter "name=mysql|postgresql|neo4j|redis|kafka|flink"
  echo ""
  echo "=== 自检 (scripts/check_all.py) ==="
  cd ..
  if /opt/conda/envs/bigsys/bin/python scripts/check_all.py 2>&1 | tail -20; then
    cd - >/dev/null
  else
    cd - >/dev/null
  fi
}

cmd_clean() {
  echo "⚠️  这将删除: mysql-data / postgresql-data / neo4j-data / neo4j-logs / redis-data / kafka-data"
  read -rp "确认删除? 输入 YES 继续: " ans
  if [ "$ans" = "YES" ]; then
    $COMPOSE -f "$COMPOSE_FILE" down -v
    echo "✅ 已清理"
  else
    echo "已取消"
  fi
}

cmd_init_db() {
  echo "=== MySQL schema ==="
  cd ..
  local mysql_pw
  mysql_pw=$(grep MYSQL_ROOT_PASSWORD docker/.env | cut -d= -f2)
  for f in sql/01_mysql_create.sql sql/03_mysql_category.sql; do
    echo "  → $f"
    docker exec -i mysql mysql -uroot -p"$mysql_pw" bigsys < "$f"
  done
  echo "=== PostgreSQL schema ==="
  for f in sql/02_postgres_create.sql sql/03_postgres_keywords.sql sql/knowledge_graph.sql; do
    echo "  → $f"
    docker exec -i postgresql-postgresql-1 psql -U myuser -d mydb < "$f"
  done
  cd - >/dev/null
  echo ""
  echo "✅ Schema 导入完成"
}

cmd_mysql() {
  local mysql_pw
  mysql_pw=$(grep MYSQL_ROOT_PASSWORD .env | cut -d= -f2)
  docker exec -it mysql mysql -uroot -p"$mysql_pw" bigsys
}

cmd_pg() {
  docker exec -it postgresql-postgresql-1 psql -U myuser -d mydb
}

cmd_neo4j() {
  local auth
  auth=$(grep NEO4J_AUTH .env | cut -d= -f2)
  echo "→ http://localhost:7474"
  echo "  凭据: $auth"
}

cmd_help() {
  sed -n '2,30p' "$0" | sed 's/^# //; s/^#//'
}

case "${1:-help}" in
  up)         cmd_up ;;
  down)       cmd_down ;;
  restart)    cmd_restart ;;
  status)     cmd_status ;;
  logs)       cmd_logs ;;
  logs-x)     cmd_logs_x ;;
  ps)         cmd_ps ;;
  clean)      cmd_clean ;;
  init-db)    cmd_init_db ;;
  mysql)      cmd_mysql ;;
  pg)         cmd_pg ;;
  neo4j)      cmd_neo4j ;;
  opt-up)     cmd_optional_up ;;
  opt-down)   cmd_optional_down ;;
  help|*)     cmd_help ;;
esac
