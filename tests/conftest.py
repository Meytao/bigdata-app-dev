"""pytest 共享 fixtures。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# 让 import 能找到顶层模块（config / crawler / spark_jobs / ...）
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


# ---------- 真实 B 站 XML 样本（录制自一次真实抓取） ----------
SAMPLE_DANMAKU_XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="12.582,5,25,16777215,1780479928,0,10989e2e,2125578711876605952">\xe5\x89\xa9\xe4\xbd\x99\xe6\xac\xa1</d>
  <d p="36.555,5,25,16777215,1780479958,0,10989e2e,2125578969088273408">\xe9\xa6\x96\xe6\x97\xb6\xe9\x97\xb4\xe6\x98\xaf\xe6\x8b\xbf\xe5\x87\xba\xe4\xbd\x93\xe6\xb8\xa9\xe8\xae\xa1</d>
  <d p="0.001,1,25,16777215,1780480000,0,abc123,123">1</d>
  <d p="5.0,1,25,16777215,1780480001,0,abc,124">  hello world  </d>
  <d p="100.0,4,18,255,1780480010,0,xyz,125">\xe5\x96\x9c\xe6\xac\xa2\xe5\x95\xa6</d>
  <d p=""></d>
  <d p="bad">\xe6\x97\xa0\xe6\x95\x88</d>
</i>
"""


@pytest.fixture
def sample_xml() -> bytes:
    return SAMPLE_DANMAKU_XML


@pytest.fixture
def sample_popular_raw() -> list[dict]:
    """B站 /popular 接口的典型条目（截取关键字段）。"""
    return [
        {
            "aid": 100001, "bvid": "BV1a1", "title": "高播放高弹幕",
            "owner": {"name": "UP主A"},
            "stat": {"view": 2_000_000, "danmaku": 50_000},
            "pubdate": 1700000000, "pic": "https://i0.hdslb.com/cover.jpg",
            "duration": 300,
        },
        {
            "aid": 100002, "bvid": "BV1a2", "title": "高播放低弹幕",
            "owner": {"name": "UP主B"},
            "stat": {"view": 1_000_000, "danmaku": 5_000},
            "pubdate": 1700000001, "pic": "", "duration": 120,
        },
        {
            "aid": 100003, "bvid": "BV1a3", "title": "低播放高弹幕",
            "owner": {"name": "UP主C"},
            "stat": {"view": 100_000, "danmaku": 30_000},
            "pubdate": 1700000002, "pic": "", "duration": 600,
        },
        {
            "aid": 100004, "bvid": "BV1a4", "title": "都低",
            "owner": {"name": "UP主D"},
            "stat": {"view": 10_000, "danmaku": 100},
            "pubdate": 1700000003, "pic": "", "duration": 60,
        },
    ]


@pytest.fixture
def sample_nav_response() -> dict:
    """B站 /x/web-interface/nav 接口的 wbi_img 段。"""
    return {
        "code": 0,
        "data": {
            "isLogin": False,
            "wbi_img": {
                "img_url": "https://i0.hdslb.com/bfs/wbi/7cd084.jpg",
                "sub_url": "https://i0.hdslb.com/bfs/wbi/4932ca.png",
            },
        },
    }
