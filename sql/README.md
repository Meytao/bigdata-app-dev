# SQL 脚本说明

| 文件 | 目标 | 执行方式 |
|---|---|---|
| `01_mysql_create.sql` | 建 `bigsys` 库 + `videos` / `crawl_log` 表 | `mysql -h <host> -uroot -p < sql/01_mysql_create.sql` |
| `02_postgres_create.sql` | 建 `word_freq` / `topic_words` / `wordcloud_data` / `danmaku_trend` 表 | `psql -h <host> -U myuser -d mydb -f sql/02_postgres_create.sql` |

## 一次性初始化（用项目自带 Python 工具）

```bash
conda activate bigsys
python - <<'PY'
import pymysql, psycopg2
from pathlib import Path
import config

# MySQL
sql_my = Path("sql/01_mysql_create.sql").read_text(encoding="utf-8")
conn = pymysql.connect(host=config.MYSQL_HOST, port=config.MYSQL_PORT,
                       user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
                       autocommit=True)
with conn.cursor() as cur:
    for stmt in sql_my.split(";"):
        s = stmt.strip()
        if s:
            cur.execute(s)
conn.close()
print("[mysql] done")

# PostgreSQL
sql_pg = Path("sql/02_postgres_create.sql").read_text(encoding="utf-8")
conn = psycopg2.connect(host=config.PG_HOST, port=config.PG_PORT,
                        user=config.PG_USER, password=config.PG_PASSWORD, dbname=config.PG_DB)
conn.autocommit = True
with conn.cursor() as cur:
    cur.execute(sql_pg)
conn.close()
print("[postgres] done")
PY
```
