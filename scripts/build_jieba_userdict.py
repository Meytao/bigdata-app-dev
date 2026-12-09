"""自动生成 B 站用户词典(jieba + HanLP 双格式)。

数据源:
    MySQL.videos.title  +  author   (主)
    --input-file path/to.csv         (MySQL 不可达时降级)
        接受表头含 title[,author,play_count] 的 csv,author/play_count 列可省略

提炼策略:
    1. 正则 [一-龥]{min_len,max_len} 提取中文字串,按频次聚合
    2. (可选) jieba.analyse.textrank 对高播放量视频标题提取关键词
    3. 与现有 jieba 词典去重,过滤停用词
    4. 按频次降序输出 top N

输出:
    data/jieba_userdict.txt    每行: 词语 词频 词性
    data/hanlp_userdict.txt    格式同上(HanLP 兼容 jieba 词表格式)

使用:
    /opt/conda/envs/bigsys/bin/python scripts/build_jieba_userdict.py
    /opt/conda/envs/bigsys/bin/python scripts/build_jieba_userdict.py --input-file data/titles.csv
    /opt/conda/envs/bigsys/bin/python scripts/build_jieba_userdict.py --min-len 2 --max-len 6 --top 5000
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
import sys
from collections import Counter
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import config  # noqa: E402

log = logging.getLogger("build_userdict")

# 中文字符范围:[一-龥] 覆盖基本汉字 ~2 万字
CN_RE = re.compile(r"[一-龥]+")
# 标题中常见噪音
NOISE_CHARS = set("【】《》（）()[]〔〕〖〗「」『』<>《》!！？?。.,,,::;;\"'""''~～")


def load_stopwords(path: Path) -> set[str]:
    """加载单个停用词文件(每行一词),返回 set。文件不存在返回空 set。"""
    if not path.exists():
        log.warning("停用词文件不存在: %s (跳过停用词过滤)", path)
        return set()
    words: set[str] = set()
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        w = line.strip()
        if w and not w.startswith("#"):
            words.add(w)
    log.info("加载停用词: %s (%d 条)", path.name, len(words))
    return words


def extract_cn_ngrams(text: str, min_len: int, max_len: int) -> list[str]:
    """从文本中提取 2-6 字中文 n-gram,作为"候选词"返回(不去重)。"""
    # 1) 清洗常见噪音符号
    cleaned = "".join(ch for ch in text if ch not in NOISE_CHARS)
    # 2) 切出连续中文片段(整段可能含英文/数字,先聚合再筛)
    cn_chunks = CN_RE.findall(cleaned)
    out: list[str] = []
    for chunk in cn_chunks:
        # 3) 在每段内滑动窗口提取 n-gram(min_len..max_len)
        L = len(chunk)
        for n in range(min_len, max_len + 1):
            if L < n:
                break
            for i in range(0, L - n + 1):
                out.append(chunk[i : i + n])
    return out


def load_existing_jieba_dict() -> set[str]:
    """读取现有 jieba 默认词典,用于去重。"""
    import jieba

    init_words: set[str] = set()
    try:
        for w, _ in jieba.dt.check_paragraph_init_status.__self__.FREQ.items() if hasattr(jieba.dt, "check_paragraph_init_status") else []:
            init_words.add(w)
    except Exception:
        pass
    # 兜底:直接读 dict.txt 路径
    if not init_words:
        try:
            dict_file = Path(jieba.__file__).parent / "dict.txt"
            for line in dict_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                w = line.split(" ", 1)[0].strip()
                if w:
                    init_words.add(w)
        except Exception as e:
            log.warning("读 jieba 默认词典失败: %s (去重效果可能减弱)", e)
    log.info("jieba 默认词典: %d 词", len(init_words))
    return init_words


def fetch_from_mysql(limit: int = 0) -> list[tuple[str, str, int]]:
    """从 MySQL.videos 拉 (title, author, play_count)。失败抛异常。"""
    import pymysql

    m = pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB, charset="utf8mb4",
    )
    sql = (
        "SELECT title, author, COALESCE(play_count, 0) "
        "FROM videos WHERE title IS NOT NULL AND title != '' "
        "ORDER BY COALESCE(play_count, 0) DESC"
    )
    if limit > 0:
        sql += f" LIMIT {int(limit)}"
    with m.cursor() as c:
        c.execute(sql)
        rows = c.fetchall()
    m.close()
    log.info("MySQL 拉到 %d 条视频记录", len(rows))
    return rows  # type: ignore[return-value]


def fetch_from_csv(path: Path) -> list[tuple[str, str, int]]:
    """从本地 csv 读 (title, author, play_count)。表头容错。"""
    rows: list[tuple[str, str, int]] = []
    with path.open(encoding="utf-8", errors="ignore", newline="") as f:
        reader = csv.DictReader(f)
        # 容错大小写 / 缺列
        field_map = {(k or "").lower().strip(): k for k in (reader.fieldnames or [])}
        title_k = field_map.get("title")
        author_k = field_map.get("author") or field_map.get("up") or field_map.get("uploader")
        play_k = field_map.get("play_count") or field_map.get("play") or field_map.get("view")
        if not title_k:
            raise ValueError(f"csv 缺 title 列;字段: {reader.fieldnames}")
        for r in reader:
            t = (r.get(title_k) or "").strip()
            if not t:
                continue
            a = (r.get(author_k) or "").strip() if author_k else ""
            try:
                p = int(r.get(play_k) or 0) if play_k else 0
            except (ValueError, TypeError):
                p = 0
            rows.append((t, a, p))
    log.info("csv 读到 %d 条记录 (%s)", len(rows), path)
    return rows


def textrank_keywords(titles: list[str], top_k: int = 10) -> Counter:
    """对每个标题跑 jieba textrank 提关键词(只对 >20 字的标题),合并频次。"""
    import jieba.analyse

    counter: Counter = Counter()
    try:
        for t in titles:
            if len(t) < 10:
                continue
            try:
                kws = jieba.analyse.textrank(t, topK=top_k, withWeight=False)
                counter.update(kws)
            except Exception:
                continue
    except Exception as e:
        log.warning("textrank 失败(忽略): %s", e)
    log.info("textrank 提取候选关键词: %d unique", len(counter))
    return counter


def write_userdict(path: Path, counter: Counter, with_pos: bool = True) -> int:
    """写 jieba / HanLP 兼容格式(每行: 词语 词频 词性)。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    pos_tag = "n"  # 默认名词,大部分 B 站自定义词是 UP 主/番剧名/专有名词
    with path.open("w", encoding="utf-8") as f:
        for word, freq in counter.most_common():
            if with_pos:
                f.write(f"{word} {freq} {pos_tag}\n")
            else:
                f.write(f"{word} {freq}\n")
    log.info("写出 %s: %d 行", path, len(counter))
    return len(counter)


def main() -> int:
    p = argparse.ArgumentParser(
        description="从 MySQL.videos.title + author 自动生成 jieba / HanLP 用户词典"
    )
    p.add_argument("--input-file", type=Path, default=None,
                   help="MySQL 不可达时用本地 csv(表头需含 title)")
    p.add_argument("--min-len", type=int, default=2, help="最小中文 n-gram 长度 (默认 2)")
    p.add_argument("--max-len", type=int, default=6, help="最大中文 n-gram 长度 (默认 6)")
    p.add_argument("--top", type=int, default=5000, help="输出前 N 个高频词 (默认 5000)")
    p.add_argument("--limit", type=int, default=0, help="最多读 N 条视频记录 (0=不限制)")
    p.add_argument("--no-textrank", action="store_true",
                   help="关闭 jieba textrank 二次提关键词(默认开启)")
    p.add_argument("--jieba-out", type=Path, default=config.JIEBA_USERDICT_PATH,
                   help=f"jieba 词典输出路径 (默认 {config.JIEBA_USERDICT_PATH})")
    p.add_argument("--hanlp-out", type=Path, default=config.HANLP_USERDICT_PATH,
                   help=f"HanLP 词典输出路径 (默认 {config.HANLP_USERDICT_PATH})")
    p.add_argument("--stopwords", type=Path, default=config.JIEBA_STOPWORDS_PATH,
                   help=f"停用词文件 (默认 {config.JIEBA_STOPWORDS_PATH})")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    # ---- 1. 拿数据源 ----
    try:
        if args.input_file:
            log.info("使用 --input-file: %s", args.input_file)
            records = fetch_from_csv(args.input_file)
        else:
            records = fetch_from_mysql(limit=args.limit)
    except Exception as e:
        log.error("数据源拉取失败: %s", e)
        if not args.input_file:
            log.info("降级提示:可指定 --input-file path/to.csv 走本地 csv")
        return 2

    if not records:
        log.error("无记录可处理")
        return 3

    # ---- 2. n-gram 频次聚合 ----
    counter: Counter = Counter()
    for title, author, _play in records:
        counter.update(extract_cn_ngrams(title, args.min_len, args.max_len))
        if author:
            counter.update(extract_cn_ngrams(author, args.min_len, args.max_len))
    log.info("n-gram 候选: %d unique, %d total",
             len(counter), sum(counter.values()))

    # ---- 3. (可选) textrank 二次提关键词 ----
    if not args.no_textrank:
        records_with_play = [(t, p) for t, _, p in records if t]
        titles_sorted = sorted(
            records_with_play,
            key=lambda tp: -tp[1],
        )[:200]  # 只对前 200 高播放标题跑,避免慢
        titles_sorted = [t for t, _ in titles_sorted]
        tr_counter = textrank_keywords(titles_sorted, top_k=8)
        # textrank 出来的词权重在 0-1,放大到整数频次区间,merge
        for w, score in tr_counter.items():
            counter[w] += int(score * 50) + 1
        log.info("textrank 合并后候选: %d unique", len(counter))

    # ---- 4. 去重 + 过滤 ----
    stopwords = load_stopwords(args.stopwords)
    existing = load_existing_jieba_dict()
    before = len(counter)
    filtered: Counter = Counter()
    for w, f in counter.items():
        if w in stopwords:
            continue
        if w in existing:
            continue
        if not (args.min_len <= len(w) <= args.max_len):
            continue
        if not CN_RE.fullmatch(w):
            continue
        # 过滤全相同字(如"啊啊啊啊")
        if len(set(w)) == 1 and len(w) >= 2:
            continue
        filtered[w] = f
    log.info("去重/过滤: %d -> %d (剔除 %d)",
             before, len(filtered), before - len(filtered))

    # ---- 5. 截取 top N ----
    top = filtered.most_common(args.top)
    final: Counter = Counter(dict(top))
    log.info("最终输出 top %d 词", len(final))

    # ---- 6. 写两个词典 ----
    n_jieba = write_userdict(args.jieba_out, final, with_pos=True)
    n_hanlp = write_userdict(args.hanlp_out, final, with_pos=True)

    log.info("=" * 60)
    log.info("完成: jieba=%d 行, hanlp=%d 行, top=%d",
             n_jieba, n_hanlp, len(final))
    return 0


if __name__ == "__main__":
    sys.exit(main())
