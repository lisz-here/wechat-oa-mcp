"""wechat_oa_mcp 单元测试（全部离线，不访问网络和微信 API）。"""

import asyncio
import io
import os
from types import SimpleNamespace

from wechat_oa_mcp import server


class TestPostBody:
    def test_keeps_chinese_unescaped(self):
        body, headers = server._post_body({"content": "中文ABC，。！"})
        text = body.decode("utf-8")
        assert "中文ABC，。！" in text
        assert "\\u" not in text  # ensure_ascii 必须为 False

    def test_declares_utf8(self):
        _, headers = server._post_body({"a": 1})
        assert "charset=utf-8" in headers["Content-Type"]


class TestRespJson:
    def test_forces_utf8_when_charset_missing(self):
        resp = SimpleNamespace(content='{"errmsg":"中文错误"}'.encode("utf-8"))
        assert server._resp_json(resp) == {"errmsg": "中文错误"}


class TestWechatImgDetection:
    def test_wechat_hosts(self):
        assert server._is_wechat_img("https://mmbiz.qpic.cn/mmbiz_png/xx")
        assert server._is_wechat_img("https://mmbiz.qlogo.cn/xx")
        assert server._is_wechat_img("https://mp.weixin.qq.com/xx")

    def test_external_hosts(self):
        assert not server._is_wechat_img("https://example.com/a.png")
        assert not server._is_wechat_img("http://evil-qpic.cn/a.png")  # 域名须完整匹配


class TestProcessContentImages:
    def test_rewrites_external_and_keeps_wechat(self, monkeypatch):
        calls = []
        monkeypatch.setattr(
            server,
            "upload_content_image",
            lambda u: calls.append(u) or "https://mmbiz.qpic.cn/converted",
        )
        content = (
            '<img src="https://ex.com/a.png">'
            '<img src="https://mmbiz.qpic.cn/keep.png">'
        )
        new, n, errs = server._process_content_images(content)
        assert n == 1
        assert errs == []
        assert calls == ["https://ex.com/a.png"]
        assert "https://mmbiz.qpic.cn/converted" in new
        assert "https://mmbiz.qpic.cn/keep.png" in new

    def test_collects_errors_without_blocking(self, monkeypatch):
        def boom(url):
            raise ValueError("下载失败")

        monkeypatch.setattr(server, "upload_content_image", boom)
        content = '<img src="https://ex.com/b.png"><p>正文保留</p>'
        new, n, errs = server._process_content_images(content)
        assert n == 0
        assert len(errs) == 1 and "https://ex.com/b.png" in errs[0]
        assert "正文保留" in new and "https://ex.com/b.png" in new  # 失败时保留原 URL

    def test_ignores_relative_and_data_src(self, monkeypatch):
        monkeypatch.setattr(
            server, "upload_content_image", lambda u: (_ for _ in ()).throw(AssertionError(u))
        )
        content = '<img src="/local.png"><img src="data:image/png;base64,xxx">'
        _, n, errs = server._process_content_images(content)
        assert n == 0 and errs == []


class TestShrinkImage:
    def test_small_image_passthrough(self):
        body = b"x" * 100
        assert server._maybe_shrink_image(body, "image/png") == (body, "image/png")

    def test_oversized_image_compressed_under_limit(self):
        from PIL import Image

        # 随机噪声图 PNG 压缩率极低，可稳定构造 >1MB 的输入
        img = Image.frombytes("RGB", (1600, 1600), os.urandom(1600 * 1600 * 3))
        buf = io.BytesIO()
        img.save(buf, "PNG")
        big = buf.getvalue()
        assert len(big) > 1024 * 1024

        out, ctype = server._maybe_shrink_image(big, "image/png")
        assert len(out) <= 1024 * 1024
        assert ctype == "image/jpeg"


class TestStaticTokenVerifier:
    def test_accepts_correct_token(self):
        v = server.StaticTokenVerifier("secret-token")
        assert asyncio.run(v.verify_token("secret-token")) is not None

    def test_rejects_wrong_or_empty_token(self):
        v = server.StaticTokenVerifier("secret-token")
        assert asyncio.run(v.verify_token("wrong")) is None
        assert asyncio.run(v.verify_token("")) is None
