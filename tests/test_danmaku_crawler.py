"""danmaku_crawler.py 单元测试（纯函数：parse_danmaku_xml + get_cid 提取）。"""
from __future__ import annotations

import pytest

from crawler.danmaku_crawler import parse_danmaku_xml


class TestParseDanmakuXml:
    def test_basic_parsing(self, sample_xml):
        result = parse_danmaku_xml(sample_xml)
        assert len(result) == 5
        # 第 1 条
        first = result[0]
        assert first["dmid"] == "2125578711876605952"
        assert first["content"] == "剩余次"   # 截取自真实 XML
        assert first["video_ts"] == pytest.approx(12.582)
        assert first["type"] == 5
        assert first["font_size"] == 25
        assert first["color_hex"] == "#ffffff"
        assert first["user_hash"] == "10989e2e"

    def test_white_color_decoded(self, sample_xml):
        result = parse_danmaku_xml(sample_xml)
        # 找到 color_int=255 的那条 → r=255,g=0,b=0 → #ff0000
        reds = [r for r in result if r["color_hex"] == "#ff0000"]
        assert len(reds) == 1
        assert reds[0]["type"] == 4   # mode 4 = 底部
        assert reds[0]["font_size"] == 18

    def test_color_bgr_order(self):
        """B 站 color_int 是 BGR 编码（color = 0xBBGGRR）。"""
        # 0xFF0000 → r=0,g=0,b=255 → #0000ff (蓝)
        # 0x00FF00 → r=0,g=255,b=0 → #00ff00 (绿)
        # 0x0000FF → r=255,g=0,b=0 → #ff0000 (红)
        xml = ('<?xml version="1.0"?><i>'
               '<d p="1,1,25,16711680,1,0,h,1">blue</d>'    # 0xFF0000
               '<d p="2,1,25,65280,1,0,h,2">green</d>'      # 0x00FF00
               '<d p="3,1,25,255,1,0,h,3">red</d>'          # 0x0000FF
               '</i>').encode()
        out = parse_danmaku_xml(xml)
        assert out[0]["color_hex"] == "#0000ff"
        assert out[1]["color_hex"] == "#00ff00"
        assert out[2]["color_hex"] == "#ff0000"

    def test_different_modes(self, sample_xml):
        result = parse_danmaku_xml(sample_xml)
        modes = {r["type"] for r in result}
        assert 5 in modes   # mode 5 = 顶部
        assert 1 in modes   # mode 1 = 滚动

    def test_strips_whitespace(self, sample_xml):
        result = parse_danmaku_xml(sample_xml)
        # 第 4 条是 "  hello world  "
        hello = [r for r in result if "hello" in r["content"]][0]
        assert hello["content"] == "hello world"

    def test_empty_d_skipped(self, sample_xml):
        result = parse_danmaku_xml(sample_xml)
        # <d p="">  是空 p，p[0]="" 会走 except 跳过
        # 6 个 d 中应有 1 个被跳过（p="" 和 p="bad"）
        assert len(result) == 5

    def test_invalid_xml_returns_empty(self):
        assert parse_danmaku_xml(b"<broken") == []

    def test_empty_input(self):
        assert parse_danmaku_xml(b"") == []

    def test_no_d_tags(self):
        xml = b'<?xml version="1.0"?><i></i>'
        assert parse_danmaku_xml(xml) == []

    def test_realistic_short_burst(self):
        """手写 100 条弹幕，验证稳定性。"""
        xml_lines = ['<?xml version="1.0"?>', '<i>']
        for i in range(100):
            xml_lines.append(
                f'<d p="{i*0.5},1,25,16777215,1780000000,0,hash{i},id{i}">'
                f'弹幕 {i}</d>'
            )
        xml_lines.append('</i>')
        xml = "\n".join(xml_lines).encode()
        result = parse_danmaku_xml(xml)
        assert len(result) == 100
        assert result[50]["content"] == "弹幕 50"
        assert result[50]["video_ts"] == pytest.approx(25.0)
