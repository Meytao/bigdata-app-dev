"""spark_jobs/danmaku_trend.py 单元测试。"""
from __future__ import annotations

import pytest

from spark_jobs.danmaku_trend import (
    SAMPLE_TREND_INPUT, bucket_ts_expr, compute_trend,
)
from spark_jobs.spark_common import get_spark_session


@pytest.fixture(scope="module")
def spark():
    s = get_spark_session(app_name="test-trend", local_test=True)
    yield s
    s.stop()


class TestBucketTsExpr:
    """bucket_ts_expr 是纯函数构造器，用真实 DataFrame 验证输出。"""

    def test_hour_bucketing(self, spark):
        df = spark.createDataFrame(
            [
                ("1780632000",),  # 2026-06-01 00:00:00 UTC
                ("1780632300",),  # 2026-06-01 00:05:00 UTC
                ("1780635900",),  # 2026-06-01 01:05:00 UTC → 新桶
            ],
            schema="send_time string",
        )
        out = df.select(bucket_ts_expr("send_time", granularity="hour").alias("b"))
        rows = [r["b"] for r in out.collect()]
        assert rows[0] == rows[1]      # 同小时
        assert rows[0] != rows[2]      # 跨小时

    def test_day_bucketing(self, spark):
        df = spark.createDataFrame(
            [
                ("1780632000",),   # 06-01
                ("1780718400",),   # 06-02
                ("1780804800",),   # 06-03
            ],
            schema="send_time string",
        )
        out = df.select(bucket_ts_expr("send_time", granularity="day").alias("b"))
        b = [r["b"] for r in out.collect()]
        assert b[0] != b[1] != b[2]    # 3 天不同

    def test_invalid_granularity_raises(self, spark):
        df = spark.createDataFrame([("1780632000",)], schema="send_time string")
        with pytest.raises(ValueError, match="granularity"):
            df.select(bucket_ts_expr("send_time", granularity="minute"))


class TestComputeTrend:
    """E2E: 输入 SAMPLE_TREND_INPUT 验证聚合结果。"""

    def test_hour_aggregation(self, spark):
        df = spark.createDataFrame(SAMPLE_TREND_INPUT,
                                   schema="video_id long, send_time string")
        out = compute_trend(df, granularity="hour").collect()
        # SAMPLE_TREND_INPUT 9 行，4 视频。
        # 时间戳说明（CST）：
        #   1780632000/300  = 06-05 12:00 CST  → v1/v2 同桶
        #   1780635900      = 06-05 13:00 CST  → v1 跨小时
        #   1780718400      = 06-06 12:00 CST  → v1/v2
        #   1780804800      = 06-07 12:00 CST  → v3/v4 同桶
        #   1780808400      = 06-07 13:00 CST  → v4 跨小时
        # 预期 8 个 (video_id, hour) 桶，9 条总弹幕
        rows = {(r["video_id"], r["bucket_ts"]): r["cnt"] for r in out}
        assert sum(rows.values()) == len(SAMPLE_TREND_INPUT) == 9
        assert len(rows) == 8
        # v1 应有 2+1+1 = 4 条，分布在 3 个小时桶
        v1 = {k[1]: v for k, v in rows.items() if k[0] == 1}
        assert sum(v1.values()) == 4 and len(v1) == 3

    def test_day_aggregation(self, spark):
        df = spark.createDataFrame(SAMPLE_TREND_INPUT,
                                   schema="video_id long, send_time string")
        out = compute_trend(df, granularity="day").collect()
        # 按天聚合后 = 3 天 × 部分视频：
        #   06-05: v1(2) + v2(1)        = 2 桶
        #   06-06: v1(1) + v2(1)        = 2 桶
        #   06-07: v3(1) + v4(2)        = 2 桶
        # 共 6 (video, day) 桶，9 条总弹幕
        rows = {(r["video_id"], r["bucket_ts"]): r["cnt"] for r in out}
        assert sum(rows.values()) == len(SAMPLE_TREND_INPUT) == 9
        assert len(rows) == 6

    def test_min_send_time_filter(self, spark):
        df = spark.createDataFrame(SAMPLE_TREND_INPUT,
                                   schema="video_id long, send_time string")
        # 1780718400 = 2026-06-06 04:00 UTC → 06-06 12:00 CST
        # 过滤后剩：v1(06-06 1) + v1(06-07 0) + v2(06-06 1) + v3(06-07 1) + v4(06-07 2) = 5
        out = compute_trend(df, granularity="day", min_send_time=1780718400).collect()
        total = sum(r["cnt"] for r in out)
        assert total == 5
        # 06-05 桶全被过滤
        dates = {r["bucket_ts"].date().isoformat() for r in out}
        assert "2026-06-05" not in dates

    def test_null_send_time_skipped(self, spark):
        df = spark.createDataFrame(
            [
                (1, "1780632000"),
                (1, None),
                (2, "1780632000"),
            ],
            schema="video_id long, send_time string",
        )
        out = compute_trend(df, granularity="day").collect()
        rows = {(r["video_id"], r["cnt"]) for r in out}
        assert (1, 1) in rows
        assert (2, 1) in rows

    def test_output_columns(self, spark):
        df = spark.createDataFrame(SAMPLE_TREND_INPUT,
                                   schema="video_id long, send_time string")
        cols = compute_trend(df, granularity="hour").columns
        assert cols == ["video_id", "bucket_ts", "cnt"]
