"""回填 MySQL.videos.category。

对每条视频调 B 站 view API 拿 tid,用 tid→tname 静态映射 + 标题关键词兜底,
然后 UPDATE 回 MySQL。

使用:
    set -a && source .env && set +a
    python scripts/backfill_video_category.py              # 全量
    python scripts/backfill_video_category.py --only-null # 只回填 category IS NULL
    python scripts/backfill_video_category.py --dry-run   # 不写库,只打印
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import pymysql

from crawler.bilibili_session import BiliSession
import config

log = logging.getLogger("backfill_category")


# ---------- B 站 tid → tname 静态映射 ----------
BILI_TID_TO_TNAME = {
    1: "动画", 24: "MAD·AMV", 25: "MMD·3D", 27: "综合",
    13: "番剧", 33: "连载动画", 32: "完结动画", 168: "国创",
    17: "单机游戏", 65: "网络游戏", 171: "电子竞技",
    36: "知识", 37: "社科·法律·心理", 96: "兴趣·技能",
    39: "人文·历史", 40: "自然·科学", 41: "军事", 75: "财经·商业",
    47: "鬼畜·调教", 119: "鬼畜",
    129: "舞蹈", 130: "音乐", 136: "音游", 137: "明星",
    138: "搞笑", 152: "韩国综艺", 153: "国产综艺", 154: "欧美综艺",
    158: "影视杂谈", 159: "影视剪辑", 199: "影视", 234: "影视",
    160: "生活", 161: "手工", 162: "绘画", 163: "运动", 164: "美食",
    165: "动物", 166: "动物圈", 167: "喵星人", 168: "国创",
    170: "资讯", 172: "资讯", 173: "资讯", 174: "资讯", 175: "资讯",
    176: "汽车", 178: "健身", 188: "科技", 190: "数码", 191: "软件应用",
    192: "计算机", 193: "互联网",
    200: "音乐现场", 201: "音乐教学", 202: "原创音乐",
    208: "校园", 209: "职业", 210: "技能",
    211: "美食", 212: "美食记录", 213: "日常", 214: "萌宠",
    215: "育儿", 217: "家居", 218: "旅行", 219: "户外",
    220: "运动", 221: "篮球", 222: "足球", 223: "健身", 224: "体育", 225: "赛事",
    226: "汽车", 227: "汽车生活",
    228: "二次元", 229: "文化", 231: "科技", 232: "数码", 233: "三农",
    235: "国创", 236: "国创相关", 237: "动画", 238: "动画",
    240: "资讯", 241: "科技", 242: "游戏",
}


# ---------- 标题关键词兜底(用于 tid 是"杂类"时)----------
# 顺序很重要,前面的先匹配
TITLE_KEYWORDS = [
    ("单机游戏", ["单机", "Steam", "PS5", "实机演示", "主机", "古剑", "马里奥", "穿越火线", "鸣潮", "伊莫", "遗忘之海", "鸣潮"]),
    ("游戏", ["游戏", "通关", "攻略", "实况", "LPL", "电竞", "TES", "RNG", "联赛", "穿越", "穿越黑袍", "经纪人"]),
    ("动画", ["动画", "番剧", "新番", "MAD", "AMV", "MMD", "经纪人", "七人组"]),
    ("知识", ["知识", "高考", "考研", "考试", "中考", "学习", "教程", "课堂", "老师", "锐评", "科普", "语文", "数学", "英语", "历史", "三国", "楚汉", "趣谈", "国博", "十万个为什么", "印度", "殖民", "癌症", "新药", "国博", "种树", "沙漠", "移民", "逐帧分析", "腌入味", "不舒服学", "回忆录", "回忆", "我的世界"]),
    ("音乐", ["音乐", "歌曲", "唱歌", "翻唱", "原创音乐", "歌手", "RAP", "rap", "演唱会", "Live", "MV", "摇滚MV"]),
    ("日常", ["日常", "随手拍", "城市", "散步", "大富翁", "街拍", "vlog", "VLOG"]),
    ("明星", ["薛凯琪", "Fiona", "欢迎", "神颜", "粉丝", "王鹤棣", "霸总", "明星", "MV", "演唱会", "道歉", "红毯", "代言", "娱乐"]),
    ("搞笑", ["搞笑", "段子", "沙雕", "幽默", "恶搞", "牢大", "大学生", "论文", "耐熬", "长得帅", "为所欲为"]),
    ("科技", ["科技", "数码", "手机", "电脑", "评测", "AI", "人工智能", "激光雷达", "安全气囊", "雷达", "出货量"]),
    ("美食", ["美食", "做菜", "菜谱", "料理", "烹饪", "食谱", "烘焙", "浓汤宝", "吃席", "婚礼", "巴尔干"]),
    ("旅行", ["旅行", "自驾", "VLOG", "沙漠", "种树", "成华大道", "千里", "奔赴", "婚礼", "遗憾"]),
    ("校园", ["校园", "学生", "大学", "中学", "小学", "论文", "牢大"]),
    ("运动", ["运动", "健身", "篮球", "足球", "跑步", "耐熬", "存活"]),
    ("时尚", ["时尚", "穿搭", "美妆", "化妆"]),
    ("资讯", ["资讯", "新闻", "热点", "事件", "从来不"]),
]


def refine_category(tid: int | None, tname_from_tid: str | None, title: str) -> tuple[str, str]:
    """tid → tname 优先,标题关键词兜底。返回 (final_category, source)。"""
    # 1) tid 直接命中且不是"杂类"(杂类指 tid 在表里但语义太宽,需标题精修)
    UNCLEAR_TNAMES = {"综合", "资讯", "明星"}  # 明星仍保留,明星娱乐是合理分类
    if tid and tname_from_tid and tname_from_tid not in (UNCLEAR_TNAMES - {"明星"}):
        return tname_from_tid, f"tid={tid}"

    # 2) 标题关键词匹配
    title_low = title.lower()
    for cat, kws in TITLE_KEYWORDS:
        for kw in kws:
            if kw.lower() in title_low:
                return cat, f"title:'{kw}'"

    # 3) 兜底:明星/资讯/综合 直接用 tid
    if tname_from_tid:
        return tname_from_tid, f"tid={tid}(fallback)"
    return "其他", "fallback"


def get_tname_for_video(sess: BiliSession, bvid: str) -> tuple[int | None, str | None]:
    """返回 (tid, tname_from_tid)。失败返回 (None, None)。"""
    try:
        d = sess.get_json(
            "https://api.bilibili.com/x/web-interface/view",
            params={"bvid": bvid},
            timeout=10.0,
        )
        tid = d.get("tid")
        tname = BILI_TID_TO_TNAME.get(tid) if tid else None
        return tid, tname
    except Exception as e:
        log.warning("view API 失败: %s err=%s", bvid, e)
        return None, None


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--only-null", action="store_true",
                   help="只处理 category IS NULL 的视频")
    p.add_argument("--dry-run", action="store_true",
                   help="不写库,只打印将要做的改动")
    p.add_argument("--limit", type=int, default=0,
                   help="最多处理 N 条(0=不限制)")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    sess = BiliSession(rps=2.0, cookie=os.environ.get("BILIBILI_COOKIE"))

    m = pymysql.connect(
        host=config.MYSQL_HOST, port=config.MYSQL_PORT,
        user=config.MYSQL_USER, password=config.MYSQL_PASSWORD,
        database=config.MYSQL_DB, charset="utf8mb4",
    )

    where = "category IS NULL OR category = ''" if args.only_null else "1=1"
    with m.cursor() as c:
        c.execute(
            f"SELECT video_id, bvid, title, category "
            f"FROM videos WHERE {where} ORDER BY danmaku_count DESC",
        )
        rows = c.fetchall()
    log.info("共 %d 条待处理", len(rows))
    if args.limit:
        rows = rows[: args.limit]
        log.info("限制处理前 %d 条", args.limit)

    stats = {"updated": 0, "unchanged": 0, "failed": 0, "skipped": 0}
    changes: list[tuple[int, str, str, str]] = []  # (vid, old, new, source)
    start = time.time()

    for i, (vid, bvid, title, old_cat) in enumerate(rows, 1):
        tid, tname_from_tid = get_tname_for_video(sess, bvid)
        if tid is None and tname_from_tid is None:
            stats["failed"] += 1
            if i < len(rows):
                continue
            break
        new_cat, source = refine_category(tid, tname_from_tid, title)
        old_cat = old_cat or ""
        if new_cat == old_cat:
            stats["unchanged"] += 1
            log.info("[%d/%d] %s unchanged cat=%s", i, len(rows), bvid, new_cat)
        else:
            changes.append((vid, old_cat, new_cat, source))
            stats["updated"] += 1
            log.info("[%d/%d] %s %s -> %s (%s) | %s",
                     i, len(rows), bvid, old_cat or "(NULL)", new_cat, source, title[:35])

        if i % 20 == 0:
            elapsed = time.time() - start
            log.info("进度: %d/%d  用时 %.1fs  stats=%s",
                     i, len(rows), elapsed, stats)

    log.info("=" * 60)
    log.info("扫描完成: 耗时 %.1fs,  stats=%s", time.time() - start, stats)

    if not changes:
        log.info("无需更新")
        sess.close()
        m.close()
        return 0

    if args.dry_run:
        log.info("dry-run 模式,不写库。前 %d 条改动:", min(20, len(changes)))
        for vid, old, new, src in changes[:20]:
            log.info("  video_id=%d  %r -> %r  (%s)", vid, old, new, src)
        sess.close()
        m.close()
        return 0

    # 写库
    log.info("开始 UPDATE %d 条到 MySQL...", len(changes))
    with m.cursor() as cur:
        try:
            for vid, _old, new, _src in changes:
                cur.execute(
                    "UPDATE videos SET category=%s WHERE video_id=%s",
                    (new, int(vid)),
                )
            m.commit()
            log.info("✓ 提交 %d 条 UPDATE", len(changes))
        except Exception as e:
            m.rollback()
            log.error("UPDATE 失败,已回滚: %s", e)
            sess.close()
            m.close()
            return 1

    sess.close()
    m.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
