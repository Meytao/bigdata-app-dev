"""集中配置：6 个端点的连接信息，支持 .env / 环境变量覆盖。

加载优先级（高 → 低）：
    1. 进程环境变量（os.environ）
    2. 项目根 .env 文件（python-dotenv）
    3. 本文件中的默认值
"""
import os
from pathlib import Path

# 让 .env 加载支持
try:
    from dotenv import load_dotenv
    _PROJECT_ROOT = Path(__file__).resolve().parent
    load_dotenv(_PROJECT_ROOT / ".env", override=False)  # 环境变量优先
except ImportError:  # dotenv 未装时回退
    _PROJECT_ROOT = Path(__file__).resolve().parent
    _HAS_DOTENV = False
else:
    _HAS_DOTENV = True

PROJECT_ROOT = _PROJECT_ROOT

# ---------- Kafka ----------
KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "localhost:9092")
KAFKA_TOPIC_RAW_DANMAKU = os.getenv("KAFKA_TOPIC_RAW_DANMAKU", "raw_danmaku")
KAFKA_TOPIC_CLEANED = os.getenv("KAFKA_TOPIC_CLEANED", "cleaned_danmaku")
KAFKA_NUM_PARTITIONS = int(os.getenv("KAFKA_NUM_PARTITIONS", "4"))
KAFKA_REPLICATION = int(os.getenv("KAFKA_REPLICATION", "1"))

# ---------- MySQL（视频元数据） ----------
MYSQL_HOST = os.getenv("MYSQL_HOST", "localhost")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "your_password")
MYSQL_DB = os.getenv("MYSQL_DB", "bigsys")
MYSQL_URL = (
    f"mysql+pymysql://{MYSQL_USER}:{MYSQL_PASSWORD}"
    f"@{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}?charset=utf8mb4"
)
# Spark JDBC 专用:走 com.mysql.cj.jdbc.Driver
MYSQL_JDBC_URL = (
    f"jdbc:mysql://{MYSQL_HOST}:{MYSQL_PORT}/{MYSQL_DB}"
    f"?useSSL=false&allowPublicKeyRetrieval=true&serverTimezone=UTC"
)

# ---------- PostgreSQL（分析结果） ----------
PG_HOST = os.getenv("PG_HOST", "localhost")
PG_PORT = int(os.getenv("PG_PORT", "5432"))
PG_USER = os.getenv("PG_USER", "myuser")
PG_PASSWORD = os.getenv("PG_PASSWORD", "your_password")
PG_DB = os.getenv("PG_DB", "mydb")
PG_URL = (
    f"postgresql+psycopg2://{PG_USER}:{PG_PASSWORD}"
    f"@{PG_HOST}:{PG_PORT}/{PG_DB}"
)
PG_JDBC_URL = f"jdbc:postgresql://{PG_HOST}:{PG_PORT}/{PG_DB}"

# ---------- HDFS ----------
HDFS_NAMENODE = os.getenv("HDFS_NAMENODE", "hdfs://localhost:9000")
HDFS_WEBUI = os.getenv("HDFS_WEBUI", "http://localhost:9870")
HDFS_RAW_PATH = os.getenv("HDFS_RAW_PATH", "/bigsys/raw_danmaku")
HDFS_CLEAN_PATH = os.getenv("HDFS_CLEAN_PATH", "/bigsys/cleaned_danmaku")

# ---------- Spark ----------
SPARK_MASTER = os.getenv("SPARK_MASTER", "spark://mpc:7077")
SPARK_MASTER_WEBUI = os.getenv("SPARK_MASTER_WEBUI", "http://localhost:8080")
SPARK_APP_NAME = os.getenv("SPARK_APP_NAME", "bigsys")

# ---------- Flink ----------
FLINK_REST = os.getenv("FLINK_REST", "http://localhost:8082")
FLINK_PARALLELISM = int(os.getenv("FLINK_PARALLELISM", "2"))

# ---------- 业务参数 ----------
BILIBILI_POPULAR_API = "https://api.bilibili.com/x/web-interface/popular"
BILIBILI_SEARCH_API = "https://api.bilibili.com/x/web-interface/wbi/search/type"  # 必须带 /wbi/ 前缀,旧 /search/type 已被 WAF 封
BILIBILI_VIEW_API = "https://api.bilibili.com/x/web-interface/view"
BILIBILI_DANMAKU_XML = "https://comment.bilibili.com/{cid}.xml"
BILIBILI_DANMAKU_SEG = "https://api.bilibili.com/x/v2/dm/web/seg.so"
BILIBILI_DANMAKU_HISTORY = "https://api.bilibili.com/x/v2/dm/web/history/seg.so"
BILIBILI_NAV_API = "https://api.bilibili.com/x/web-interface/nav"
MIN_PLAY_COUNT = int(os.getenv("MIN_PLAY_COUNT", "500000"))   # 50 万
MIN_DANMAKU_COUNT = int(os.getenv("MIN_DANMAKU_COUNT", "10000"))  # 1 万

# ---------- B 站鉴权（从 .env 读取） ----------
BILIBILI_COOKIE = os.getenv("BILIBILI_COOKIE", "").strip()
BILIBILI_HAS_COOKIE = bool(BILIBILI_COOKIE and "SESSDATA=" in BILIBILI_COOKIE)

# 常用 User-Agent（不要随机，会触发风控）
BILIBILI_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# ---------- 中文分词 ----------
# 停用词来源目录（load_stopwords 会加载该目录下所有 .txt）
STOPWORDS_DIR = PROJECT_ROOT / "stopwords"
# 兼容旧 API：单文件路径（默认指向 stopwords/stopword.txt）
JIEBA_STOPWORDS_PATH = STOPWORDS_DIR / "stopword.txt"
# jieba 用户词典（不存在则跳过加载；可用 MySQL videos.title/author 自动生成）
JIEBA_USERDICT_PATH = PROJECT_ROOT / "data" / "jieba_userdict.txt"
# 词性过滤：保留的 jieba pos tag（jieba.posseg 标注集）
JIEBA_VALID_POS = ("n", "v", "a", "vn", "an", "nr", "ns", "nt")  # 名/动/形/名动/形名/人名/地名/机构名
LDA_TOPICS = int(os.getenv("LDA_TOPICS", "10"))
LDA_TOP_WORDS = int(os.getenv("LDA_TOP_WORDS", "20"))

# ---------- HanLP (NER) ----------
# 模型下载/加载根目录(首次使用会下载 ~600MB)
HANLP_HOME = os.getenv("HANLP_HOME", str(Path.home() / ".hanlp"))
# HanLP 兼容格式词典(每行: 词语 词频 词性,词性可省;与 jieba_userdict.txt 兼容)
HANLP_USERDICT_PATH = PROJECT_ROOT / "data" / "hanlp_userdict.txt"
# 情感词典
SENTIMENT_LEXICON_POS = STOPWORDS_DIR / "sentiment_pos.txt"
SENTIMENT_LEXICON_NEG = STOPWORDS_DIR / "sentiment_neg.txt"
# NER 输出类型集合(HanLP mt 输出): nr/ns/nt/nz
NER_ENTITY_TYPES = ("nr", "ns", "nt", "nz")

# ---------- Neo4j (图数据库) ----------
NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "bigsys_neo4j")
NEO4J_DATABASE = os.getenv("NEO4J_DATABASE", "neo4j")

# ---------- Redis (缓存) ----------
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
REDIS_TTL_SECONDS = int(os.getenv("REDIS_TTL_SECONDS", "300"))  # 5 分钟

# ---------- 知识图谱 ----------
KG_MAX_NODES = int(os.getenv("KG_MAX_NODES", "300"))            # 端点默认节点上限
KG_CSV_DIR = PROJECT_ROOT / "data" / "kg_csv"                  # Spark 写出的 Neo4j 装载 CSV
KG_CSV_DIR.mkdir(parents=True, exist_ok=True)


def as_dict() -> dict:
    """导出全部配置（便于打印/调试）。隐藏敏感字段。"""
    out = {k: str(v) for k, v in globals().items() if k.isupper()}
    if "BILIBILI_COOKIE" in out and out["BILIBILI_COOKIE"]:
        # 仅显示前 30 字符 + "***"
        c = out["BILIBILI_COOKIE"]
        out["BILIBILI_COOKIE"] = c[:30] + "***" + f" (len={len(c)})"
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(as_dict(), indent=2, ensure_ascii=False))
