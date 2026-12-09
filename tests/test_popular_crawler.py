"""popular_crawler.py 单元测试（纯函数：transform / filter）。"""
from __future__ import annotations

from datetime import date

import pytest

from crawler.popular_crawler import (
    filter_videos, transform, _parse_duration, _strip_em_tags,
    _normalize_cover_url,
)


class TestTransform:
    def test_basic_fields(self):
        raw = {
            "aid": 123456, "bvid": "BV1abc",
            "title": "测试标题", "owner": {"name": "UP主"},
            "stat": {"view": 100000, "danmaku": 5000},
            "pubdate": 1700000000, "pic": "https://i0.hdslb.com/cover.jpg",
            "duration": 300,
        }
        out = transform(raw)
        assert out["video_id"] == 123456
        assert out["bvid"] == "BV1abc"
        assert out["title"] == "测试标题"
        assert out["author"] == "UP主"
        assert out["play_count"] == 100000
        assert out["danmaku_count"] == 5000
        # 1700000000 = 2023-11-14 22:13:20 UTC = 2023-11-15 06:13 CST
        assert out["pub_date"] == date(2023, 11, 15)
        assert out["cover_url"] == "https://i0.hdslb.com/cover.jpg"
        assert out["duration"] == 300

    def test_truncates_long_title(self):
        raw = {"aid": 1, "bvid": "X", "title": "x" * 500, "owner": {},
               "stat": {"view": 0, "danmaku": 0},
               "pubdate": 0, "pic": "", "duration": 0}
        out = transform(raw)
        assert len(out["title"]) == 255

    def test_handles_missing_owner(self):
        raw = {"aid": 1, "bvid": "X", "title": "t",
               "stat": {"view": 0, "danmaku": 0},
               "pubdate": 1700000000, "pic": "", "duration": 0}
        out = transform(raw)
        assert out["author"] == ""
        assert out["pub_date"] == date(2023, 11, 15)

    def test_zero_pubdate_yields_none(self):
        raw = {"aid": 1, "bvid": "X", "title": "t", "owner": {},
               "stat": {"view": 0, "danmaku": 0},
               "pubdate": 0, "pic": "", "duration": 0}
        out = transform(raw)
        assert out["pub_date"] is None


class TestFilterVideos:
    @pytest.fixture
    def videos(self):
        return [
            {"video_id": 1, "play_count": 2_000_000, "danmaku_count": 50_000},  # pass
            {"video_id": 2, "play_count": 1_000_000, "danmaku_count": 5_000},   # fail: danmaku
            {"video_id": 3, "play_count": 100_000,   "danmaku_count": 30_000},  # fail: play
            {"video_id": 4, "play_count": 500_000,   "danmaku_count": 10_000},  # pass (边界)
        ]

    def test_default_thresholds(self, videos):
        out = filter_videos(videos, min_play=500_000, min_danmaku=10_000)
        assert [v["video_id"] for v in out] == [1, 4]

    def test_zero_threshold(self, videos):
        out = filter_videos(videos, min_play=0, min_danmaku=0)
        assert len(out) == 4

    def test_very_high_threshold(self, videos):
        out = filter_videos(videos, min_play=10_000_000, min_danmaku=100_000)
        assert out == []

    def test_empty_input(self):
        assert filter_videos([], min_play=0, min_danmaku=0) == []


class TestParseDuration:
    """B 站搜索 API 返回的 duration 可能是 int(秒)或 "mm:ss" / "h:mm:ss" 字符串。"""

    def test_int_seconds(self):
        assert _parse_duration(100) == 100
        assert _parse_duration(0) == 0
        assert _parse_duration(100.0) == 100

    def test_mm_ss_string(self):
        """B 站搜索 API 实测会返回 '862:22' 这种 mm:ss 格式。"""
        assert _parse_duration("862:22") == 862 * 60 + 22
        assert _parse_duration("30:00") == 1800

    def test_h_mm_ss_string(self):
        assert _parse_duration("1:30:45") == 1 * 3600 + 30 * 60 + 45

    def test_empty_or_none(self):
        assert _parse_duration("") == 0
        assert _parse_duration(None) == 0
        assert _parse_duration(0) == 0

    def test_invalid_string(self):
        """解析失败返 0,不抛异常。"""
        assert _parse_duration("invalid") == 0
        assert _parse_duration("abc:def") == 0
        assert _parse_duration(":::") == 0

    def test_transform_with_mm_ss_duration(self):
        """端到端:搜索 API 返回 '862:22' 的 duration 也能 transform 成功。"""
        raw = {
            "aid": 100001, "bvid": "BV1a1",
            "title": "测试", "owner": {"name": "UP主"},
            "stat": {"view": 100, "danmaku": 10},
            "pubdate": 1700000000, "pic": "",
            "duration": "862:22",          # 搜索 API 的字符串格式
        }
        out = transform(raw)
        assert out["duration"] == 862 * 60 + 22

    def test_transform_with_h_mm_ss_duration(self):
        raw = {
            "aid": 100002, "bvid": "BV1a2",
            "title": "测试", "owner": {"name": "UP主"},
            "stat": {"view": 100, "danmaku": 10},
            "pubdate": 1700000000, "pic": "",
            "duration": "1:30:45",
        }
        out = transform(raw)
        assert out["duration"] == 1 * 3600 + 30 * 60 + 45


class TestStripEmTags:
    """B 站搜索 API 在命中关键词上加 <em class="keyword">...</em> 高亮,入库前剥掉。"""

    def test_strips_single_em(self):
        assert _strip_em_tags('全套<em class="keyword">Python</em>教程') == '全套Python教程'

    def test_strips_multiple_em(self):
        assert (_strip_em_tags('<em class="keyword">Python</em>+AI <em class="keyword">教程</em>')
                == 'Python+AI 教程')

    def test_strips_self_closing_and_no_attr(self):
        assert _strip_em_tags('<em>hi</em>') == 'hi'
        assert _strip_em_tags('<EM class="x">A</EM>') == 'A'

    def test_no_em_passthrough(self):
        assert _strip_em_tags('普通标题') == '普通标题'

    def test_empty_or_none(self):
        assert _strip_em_tags('') == ''
        assert _strip_em_tags(None) is None

    def test_transform_strips_em_in_title_and_author(self):
        """端到端:搜索 API 返回的 <em> 高亮在 transform 中剥干净。"""
        raw = {
            "aid": 200001, "bvid": "BV1x",
            "title": '<em class="keyword">Python</em>教程合集',
            "owner": {"name": 'UP主<em class="keyword">Py</em>'},
            "stat": {"view": 100, "danmaku": 10},
            "pubdate": 1700000000, "pic": "",
            "duration": 600,
        }
        out = transform(raw)
        assert out["title"] == 'Python教程合集'
        assert out["author"] == 'UP主Py'


class TestTransformSearchApiFormat:
    """搜索 API 的字段名和 popular API 不同 — Bug #8:
    - popular: stat.view / stat.danmaku / owner.name / tname
    - search:  play / danmaku / author / typename  (都在顶层,无 stat/owner)
    """

    def test_search_api_format(self):
        """search API 顶层字段也能 transform 出有效行。"""
        raw = {
            "aid": 300001, "bvid": "BV1s",
            "title": '<em class="keyword">Python</em>教程',
            "author": 'B站UP主',           # 顶层 author (不是 owner.name)
            "typename": '科技',              # 顶层 typename (不是 tname)
            "typeid": 231,
            "play": 68246,                  # 顶层 play (不是 stat.view)
            "danmaku": 153,                 # 顶层 danmaku (不是 stat.danmaku)
            "video_review": 153,
            "pic": "//i2.hdslb.com/bfs/cover.jpg",
            "pubdate": 1700000000,
            "duration": "190:9",
        }
        out = transform(raw)
        assert out["video_id"] == 300001
        assert out["bvid"] == "BV1s"
        assert out["title"] == 'Python教程'          # em 已剥
        assert out["author"] == 'B站UP主'
        assert out["category"] == '科技'              # typename 映射到 category
        assert out["play_count"] == 68246
        assert out["danmaku_count"] == 153
        assert out["duration"] == 190 * 60 + 9       # mm:ss 解析
        # 协议相对 URL 自动补全成 https:// (Fix 2 — B 站搜索 API pic 当前返 // 开头)
        assert out["cover_url"] == "https://i2.hdslb.com/bfs/cover.jpg"

    def test_popular_api_format_still_works(self):
        """老的 popular API 路径不受影响(回归)。"""
        raw = {
            "aid": 300002, "bvid": "BV1p",
            "title": '热门视频',
            "owner": {"name": 'PopularUP'},
            "tname": '动画',
            "stat": {"view": 1234567, "danmaku": 5678},
            "pubdate": 1700000000, "pic": "",
            "duration": 300,
        }
        out = transform(raw)
        assert out["author"] == 'PopularUP'
        assert out["category"] == '动画'
        assert out["play_count"] == 1234567
        assert out["danmaku_count"] == 5678

    def test_mixed_missing_fields(self):
        """两种字段都缺时给安全默认值,不抛异常。"""
        raw = {"aid": 300003, "bvid": "BV1m", "title": "x",
               "pubdate": 0, "pic": "", "duration": 0}
        out = transform(raw)
        assert out["author"] == ""
        assert out["category"] is None
        assert out["play_count"] == 0
        assert out["danmaku_count"] == 0


class TestTransformRequiredFields:
    """DDL 必填字段(aid / bvid / title)缺失时,transform 应返 None 让调用方跳过。

    DDL:sql/01_mysql_create.sql:videos 表
    - video_id BIGINT PRIMARY KEY
    - bvid     VARCHAR(20) NOT NULL UNIQUE
    - title    VARCHAR(255) NOT NULL
    """

    def test_missing_aid_returns_none(self):
        assert transform({"bvid": "BV1x", "title": "t"}) is None

    def test_aid_not_int_returns_none(self):
        assert transform({"aid": "abc", "bvid": "BV1x", "title": "t"}) is None
        assert transform({"aid": None, "bvid": "BV1x", "title": "t"}) is None

    def test_missing_bvid_returns_none(self):
        assert transform({"aid": 1, "title": "t"}) is None

    def test_bvid_empty_string_returns_none(self):
        assert transform({"aid": 1, "bvid": "", "title": "t"}) is None
        assert transform({"aid": 1, "bvid": "   ", "title": "t"}) is None

    def test_missing_title_returns_none(self):
        assert transform({"aid": 1, "bvid": "BV1x"}) is None

    def test_title_empty_after_em_strip_returns_none(self):
        """title 全是 <em> 标签或纯空白,剥完为空 → 跳过。"""
        # <em></em> 剥完是 "" → 跳过
        assert transform({"aid": 1, "bvid": "BV1x", "title": "<em></em>"}) is None
        # 纯空白 → 跳过
        assert transform({"aid": 1, "bvid": "BV1x", "title": "   "}) is None
        # <em> 内的内容也剥完为空 → 跳过
        assert transform({"aid": 1, "bvid": "BV1x",
                          "title": "<em>   </em>"}) is None

    def test_all_required_ok_with_minimal_optional(self):
        """只有必填字段也能 transform 成功(其余走默认)。"""
        out = transform({"aid": 5, "bvid": "BV1m", "title": "minimal"})
        assert out is not None
        assert out["video_id"] == 5
        assert out["bvid"] == "BV1m"
        assert out["title"] == "minimal"
        assert out["cover_url"] == ""    # pic 缺 → 空字符串
        assert out["pub_date"] is None  # pubdate=0 → None


class TestNormalizeCoverUrl:
    """B 站搜索 API 当前返协议相对 URL (//i1.hdslb.com/...)。
    _normalize_cover_url 统一补成 https://,避免下游 httpx UnsupportedProtocol。"""

    def test_protocol_relative_prepends_https(self):
        assert _normalize_cover_url("//i1.hdslb.com/x.jpg") == "https://i1.hdslb.com/x.jpg"
        assert _normalize_cover_url("//i0.hdslb.com/bfs/archive/abc.jpg") == \
               "https://i0.hdslb.com/bfs/archive/abc.jpg"

    def test_full_url_passthrough(self):
        assert _normalize_cover_url("http://i1.hdslb.com/x.jpg") == "http://i1.hdslb.com/x.jpg"
        assert _normalize_cover_url("https://i1.hdslb.com/x.jpg") == "https://i1.hdslb.com/x.jpg"

    def test_empty_string_passthrough(self):
        assert _normalize_cover_url("") == ""

    def test_unrelated_path_passthrough(self):
        assert _normalize_cover_url("/relative/path.jpg") == "/relative/path.jpg"
        assert _normalize_cover_url("data:image/png;base64,xxx") == "data:image/png;base64,xxx"
