"""Spark 公共模块：Session 工厂、停用词加载、分词工具。"""
from __future__ import annotations

import logging
import os
import re
import sys
from functools import lru_cache
from pathlib import Path

import jieba

import config

# 把项目根加到 driver / executor 的 PYTHONPATH
# （pickle 序列化 UDF 时 worker 也要能找到 spark_jobs 包）
_PROJECT_ROOT = str(config.PROJECT_ROOT)
os.environ["PYTHONPATH"] = f"{_PROJECT_ROOT}:{os.environ.get('PYTHONPATH', '')}"
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

log = logging.getLogger("spark_jobs.common")

# 预置一份兜底停用词（即使 stopwords/ 下文件全空也能用）
FALLBACK_STOPWORDS = {
    "的", "了", "是", "我", "在", "有", "和", "就", "不", "人", "都", "一",
    "一个", "上", "也", "很", "到", "说", "要", "去", "你", "会", "着", "没有",
    "看", "好", "自己", "这", "那", "里", "就是", "还", "把", "被", "让", "给",
    "啊", "吧", "嗯", "哦", "呢", "吗",
    "哈", "哈哈", "哈哈哈", "哈哈哈哈",
    "嘻嘻", "嘿嘿", "呵呵", "咯咯",
    "the", "a", "an", "is", "are", "was", "i", "you", "he", "she", "it",
    "this", "that", "to", "of", "in", "on", "and", "or", "but",
}

# 匹配：纯标点、纯空白、纯数字、emoji 区段
_NON_WORD_RE = re.compile(
    r"^[\s\W\d]+$|"
    r"[\U0001F300-\U0001FAFF\U0001F600-\U0001F64F"
    r"\U0001F900-\U0001F9FF☀-➿]+"
)

# 保留的 jieba 词性集合（从 config 读）
VALID_POS: frozenset[str] = frozenset(config.JIEBA_VALID_POS)


@lru_cache(maxsize=1)
def load_stopwords() -> frozenset[str]:
    """加载停用词表，叠加内置兜底集合。

    来源：config.STOPWORDS_DIR 下所有 .txt 文件 + FALLBACK_STOPWORDS。
    这样 stopwords/ 下 6 个文件（广告/色情/政治/网址/违法/通用）17k+ 行
    全部生效，而不是只走单文件路径（容易路径写错导致全空）。
    """
    words: set[str] = set(FALLBACK_STOPWORDS)
    d = config.STOPWORDS_DIR
    # sentiment_pos.txt / sentiment_neg.txt 是情感词典，不是停用词 — 必须排除
    EXCLUDE_FROM_STOPWORDS = {"sentiment_pos.txt", "sentiment_neg.txt"}
    if d.exists() and d.is_dir():
        for f in sorted(d.glob("*.txt")):
            if f.name in EXCLUDE_FROM_STOPWORDS:
                continue
            try:
                for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
                    w = line.strip()
                    if w and not w.startswith("#"):
                        words.add(w)
            except Exception as e:
                log.warning("停用词加载失败 %s: %s", f, e)
    # 兼容：JIEBA_STOPWORDS_PATH 单文件路径如果指向不同位置也读一下
    p = config.JIEBA_STOPWORDS_PATH
    if p.exists() and p.is_file() and p.parent != config.STOPWORDS_DIR:
        try:
            for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                w = line.strip()
                if w and not w.startswith("#"):
                    words.add(w)
        except Exception as e:
            log.warning("停用词加载失败 %s: %s", p, e)
    log.info("停用词加载完成: 共 %d 条 (dir=%s)", len(words), d)
    return frozenset(words)


def load_user_dict() -> int:
    """加载 jieba 用户词典（领域词不被切碎）。返回加载的词条数。

    文件格式：每行 "词语 [词频] [词性]"，jieba 官方格式。
    典型来源：MySQL videos.title + videos.author 自动生成。
    """
    p = config.JIEBA_USERDICT_PATH
    if not p.exists():
        log.info("用户词典不存在,跳过: %s", p)
        return 0
    try:
        jieba.load_userdict(str(p))
        n = sum(1 for _ in p.open(encoding="utf-8", errors="ignore") if _.strip())
        log.info("jieba 用户词典加载完成: %s (%d 条)", p, n)
        return n
    except Exception as e:
        log.warning("用户词典加载失败 %s: %s", p, e)
        return 0


def is_valid_token(token: str, min_len: int = 2, max_len: int = 20) -> bool:
    """判断是否为有效分词结果。"""
    if not token or len(token) < min_len or len(token) > max_len:
        return False
    if _NON_WORD_RE.match(token):
        return False
    if token.isdigit():
        return False
    return True


def _pos_ok(flag: str) -> bool:
    """jieba.posseg 词性判断：取 flag 的第一段（主类）是否在保留集。"""
    if not flag:
        return False
    primary = flag.split("/")[0].split(",")[0]
    return primary in VALID_POS


def tokenize(text: str, stopwords: frozenset[str] | None = None,
             use_pos: bool = True) -> list[str]:
    """jieba 切词 + 过滤停用词 + 无效 token。纯函数，便于单测。

    Args:
        text: 待切词文本
        stopwords: 停用词集合；None 时 lazy load
        use_pos: True 用 jieba.posseg 做词性过滤（更干净，慢 3-5x）；
                 False 用 jieba.cut（更快，但语气词混入）
    """
    if not text:
        return []
    sw = stopwords if stopwords is not None else load_stopwords()
    out: list[str] = []
    if use_pos:
        # 延迟 import：jieba.posseg 启动比 cut 慢，仅在需要时引入
        import jieba.posseg as pseg
        for tok in pseg.cut(text):
            w = tok.word.strip()
            if not w or w in sw or not is_valid_token(w):
                continue
            if _pos_ok(tok.flag):
                out.append(w)
    else:
        for w in jieba.cut(text):
            w = w.strip()
            if w and w not in sw and is_valid_token(w):
                out.append(w)
    return out


# ---- SparkSession 工厂 ----
def get_spark_session(app_name: str | None = None,
                      master: str | None = None,
                      extra_conf: dict | None = None,
                      local_test: bool = False):
    """构造 SparkSession。

    local_test=True: 用 local[1] + 不连 Kafka 包，单元测试用。
    默认：用 config.SPARK_MASTER (spark://mpc:7077) + 拉 Kafka 0.10 + PG JDBC。
    """
    from pyspark.sql import SparkSession

    app_name = app_name or config.SPARK_APP_NAME
    builder = SparkSession.builder.appName(app_name)

    if local_test:
        builder = builder.master("local[1]") \
            .config("spark.sql.shuffle.partitions", "2") \
            .config("spark.ui.enabled", "false") \
            .config("spark.driver.bindAddress", "127.0.0.1") \
            .config("spark.driver.host", "127.0.0.1")
    else:
        master = master or config.SPARK_MASTER
        builder = builder.master(master)
        # Kafka 0.10 connector + PostgreSQL JDBC + MySQL JDBC
        builder = builder.config(
            "spark.jars.packages",
            "org.apache.spark:spark-sql-kafka-0-10_2.12:3.5.1,"
            "org.postgresql:postgresql:42.7.4,"
            "com.mysql:mysql-connector-j:8.4.0"
        )
        # 关键：让 executor 用 bigsys conda 的 Python（含 jieba / kafka / psycopg2）
        _pyspark_python = sys.executable  # /opt/conda/envs/bigsys/bin/python
        builder = builder \
            .config("spark.pyspark.python", _pyspark_python) \
            .config("spark.executorEnv.PYTHONPATH", _PROJECT_ROOT) \
            .config("spark.executorEnv.PYSPARK_PYTHON", _pyspark_python)
    if extra_conf:
        for k, v in extra_conf.items():
            builder = builder.config(k, v)

    sess = builder.getOrCreate()
    # driver 端加载 jieba 用户词典（executor 端 jieba 初始化时也会自动 load，
    # 因 load_user_dict 模块级副作用只对当前进程生效；executor 走 PYTHONPATH
    # 同样能 import spark_common，所以 executor 第一次 import 时也会触发加载）
    load_user_dict()
    return sess
