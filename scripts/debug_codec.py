#!/usr/bin/env python3
r"""编解码诊断：验证微信 API 对 \uXXXX 转义 JSON 的处理。

实验 A: requests.post(json=...)          —— 默认 ensure_ascii=True，中文以 \uXXXX 发送
实验 B: 手工 utf-8 原文 body              —— 中文直接以 UTF-8 字节发送
实验 C: 通过 MCP 工具函数调用（模拟 FastMCP 层）

结束后自动删除测试草稿和素材。
"""
import json
import struct
import sys
import zlib

import requests

from wechat_oa_mcp import server

BASE = server.BASE_URL


def png_solid(w: int = 300, h: int = 300) -> bytes:
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(
            ">I", zlib.crc32(t + d) & 0xFFFFFFFF
        )

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = b"\x00" + b"\x20\x80\xc0" * w  # 每行: 过滤字节 + RGB 像素
    raw = zlib.compress(row * h)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b"")


def parse_json(resp):
    """微信响应常缺 charset 声明，requests 会按 latin-1 猜码；这里强制 utf-8。"""
    return json.loads(resp.content.decode("utf-8"))


def make_draft(token: str, thumb: str, title: str, content: str, raw_utf8: bool):
    payload = {
        "articles": [
            {
                "title": title,
                "author": "",
                "digest": content[:20],
                "content": content,
                "content_source_url": "",
                "thumb_media_id": thumb,
                "need_open_comment": 0,
            }
        ]
    }
    headers = {"Content-Type": "application/json; charset=utf-8"}
    url = f"{BASE}/cgi-bin/draft/add"
    if raw_utf8:
        resp = requests.post(
            url,
            params={"access_token": token},
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            timeout=30,
        )
    else:
        resp = requests.post(
            url, params={"access_token": token}, json=payload, headers=headers, timeout=30
        )
    return parse_json(resp)


def get_draft(token: str, media_id: str):
    resp = requests.post(
        f"{BASE}/cgi-bin/draft/get",
        params={"access_token": token},
        json={"media_id": media_id},
        timeout=30,
    )
    return parse_json(resp)


def main():
    token = server.get_access_token(force=True)
    print("token ok")

    # 上传测试封面
    resp = requests.post(
        f"{BASE}/cgi-bin/material/add_material",
        params={"access_token": token, "type": "image"},
        files={"media": ("cover.png", png_solid(), "image/png")},
        timeout=60,
    )
    thumb = parse_json(resp).get("media_id")
    print("thumb material:", bool(thumb))

    title = "编解码测试标题ABC"
    content = "正文测试：中文ABC123，。！"

    a, b = {}, {}
    try:
        a = make_draft(token, thumb, title, content, raw_utf8=False)
        b = make_draft(token, thumb, title, content, raw_utf8=True)
        print("A(转义JSON) create:", a)
        print("B(UTF-8原文) create:", b)

        for name, res in (("A 转义JSON", a), ("B UTF-8原文", b)):
            mid = res.get("media_id")
            if not mid:
                print(f"{name}: 创建失败，跳过读回")
                continue
            got = get_draft(token, mid)
            item = got.get("news_item", [{}])[0]
            print(f"--- {name} 读回结果:")
            print("  title  :", repr(item.get("title", "")))
            print("  content:", repr(item.get("content", ""))[:80])
    finally:
        # 清理测试草稿与素材
        for res in (a, b):
            mid = res.get("media_id")
            if mid:
                requests.post(
                    f"{BASE}/cgi-bin/draft/delete",
                    params={"access_token": token},
                    json={"media_id": mid},
                    timeout=15,
                )
        if thumb:
            requests.post(
                f"{BASE}/cgi-bin/material/del_media",
                params={"access_token": token},
                json={"media_id": thumb},
                timeout=15,
            )
        print("已清理测试草稿和素材")


if __name__ == "__main__":
    main()
