"""Kafka 弹幕数据体检：消息数 / 视频分布 / 长度分布 / 简单分词预览。"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

from kafka import KafkaConsumer

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402


def consume_all(topic: str) -> list[dict]:
    c = KafkaConsumer(
        topic,
        bootstrap_servers=config.KAFKA_BOOTSTRAP,
        auto_offset_reset="earliest",
        consumer_timeout_ms=8000,
        value_deserializer=lambda b: json.loads(b.decode()),
    )
    out = []
    for m in c:
        out.append(m.value)
    c.close()
    return out


def main() -> int:
    msgs = consume_all(config.KAFKA_TOPIC_RAW_DANMAKU)
    print(f"=== Kafka topic '{config.KAFKA_TOPIC_RAW_DANMAKU}' 数据体检 ===\n")
    print(f"总消息数: {len(msgs):,}")

    # 视频分布
    by_video = Counter(m["video_id"] for m in msgs)
    print(f"涉及视频数: {len(by_video)}")
    print("Top 10 视频 (按弹幕数):")
    for vid, n in by_video.most_common(10):
        print(f"  video_id={vid}  弹幕={n:,}")

    # 长度分布
    lens = [len(m["content"]) for m in msgs]
    if lens:
        print(f"\n弹幕文本长度: min={min(lens)} max={max(lens)} "
              f"mean={sum(lens)/len(lens):.1f}")
    empty = sum(1 for m in msgs if not m.get("content", "").strip())
    print(f"空弹幕: {empty} 条 ({empty/len(msgs)*100:.2f}%)")

    # 简单中文分词预览（jieba 试装 + 停用词）
    try:
        import jieba
        # 简单停用词
        STOP = set("的了是我在有不这那和你他就她它们都也啊哦呢吗吧哈嘿嘿哈哈".split())
        words: Counter = Counter()
        for m in msgs:
            for w in jieba.cut(m["content"]):
                w = w.strip()
                if len(w) >= 2 and w not in STOP and not w.isdigit():
                    words[w] += 1
        print(f"\nTop 30 高频词（jieba 简单切，已过滤单字+停用词）:")
        for w, n in words.most_common(30):
            print(f"  {w:<8}  {n:,}")
        print(f"\n不同词数: {len(words):,}")
    except ImportError:
        print("\n未装 jieba，跳过分词预览")

    # 时间戳分布
    if msgs and "send_time" in msgs[0]:
        ts_min = min(m["send_time"] for m in msgs if m["send_time"])
        ts_max = max(m["send_time"] for m in msgs if m["send_time"])
        import datetime as dt
        print(f"\n弹幕时间戳跨度: {dt.datetime.fromtimestamp(ts_min)}  ~  "
              f"{dt.datetime.fromtimestamp(ts_max)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
