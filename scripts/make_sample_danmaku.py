"""生成用于本地调试的合成弹幕样本 JSONL。

采集到的真实弹幕属于 B 站平台数据，不随仓库分发。本脚本用固定的合成
文本生成一份结构完全一致的样本（字段与 flink_jobs/cleaner.py 的
DANMAKU_SCHEMA 对齐），供 `flink_jobs/cleaner.py --local-test` 使用。

用法:
    python scripts/make_sample_danmaku.py                  # 默认写到 data/sample_danmaku.jsonl
    python scripts/make_sample_danmaku.py --count 200      # 自定义条数
    python scripts/make_sample_danmaku.py -o /tmp/x.jsonl  # 自定义输出路径
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "data" / "sample_danmaku.jsonl"

# 合成弹幕文本：覆盖清洗规则会遇到的各类情况
_TEXTS = [
    "这个视频真好看",
    "哈哈哈哈哈哈",
    "前方高能",
    "泪目了",
    "爷青回",
    "打卡",
    "666",
    "好家伙",
    "awsl",
    "已三连",
    "下饭",
    "笑死",
    "我是来凑数的",
    "这剪辑绝了",
    "音乐好好听",
    "学到了",
    "收藏了",
    "爱了爱了",
    "救命",
    "太强了",
]

# 会被清洗规则过滤掉的样本
_NOISE = [
    "<b>加粗</b>文字",
    "带表情的弹幕😀😀😀",
    "123456789",
    "！！！",
    "   ",
    "http://www.example.com",
]


def build(count: int, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    rows: list[dict] = []
    for i in range(count):
        is_noise = i % 7 == 3
        content = rng.choice(_NOISE) if is_noise else rng.choice(_TEXTS)
        rows.append(
            {
                "video_id": str(1000000 + rng.randint(0, 5)),
                "dmid": str(9000000000000000000 + i),
                "content": content,
                "video_ts": round(rng.uniform(0.0, 600.0), 3),
                "type": "5",
                "font_size": "25",
                "color_hex": "#ffffff",
                "send_time": str(1700000000 + i * 7),
                "user_hash": f"{rng.getrandbits(32):08x}",
                "ingest_ts": str(1700000000000 + i * 7),
            }
        )
    return rows


def main() -> int:
    p = argparse.ArgumentParser(description="生成合成弹幕样本（本地调试用）")
    p.add_argument("-o", "--output", type=Path, default=DEFAULT_OUT, help=f"输出路径（默认 {DEFAULT_OUT}）")
    p.add_argument("--count", type=int, default=500, help="生成条数（默认 500）")
    p.add_argument("--seed", type=int, default=42, help="随机种子（默认 42）")
    args = p.parse_args()

    rows = build(args.count, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    print(f"→ 已写入 {len(rows)} 条合成弹幕到 {args.output}")
    print("  真实弹幕请用 crawler/ 采集；本样本仅供 --local-test 调试。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
