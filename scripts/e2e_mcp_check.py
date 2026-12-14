r"""全链路复测：MCP 客户端(HTTP) -> 服务器工具 -> 微信 API -> 读回校验中文。

用法: e2e_mcp_check.py   （服务需已在 3000 端口运行）
"""
import asyncio
import json
import struct
import sys
import zlib
from pathlib import Path

import requests
from fastmcp import Client

BASE = "https://api.weixin.qq.com"
ENV = dict(
    line.strip().split("=", 1)
    for line in (Path(__file__).resolve().parents[1] / ".env").read_text().splitlines()
    if "=" in line and not line.startswith("#")
)


def parse_json(resp):
    return json.loads(resp.content.decode("utf-8"))


def png_solid(w=300, h=300):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    row = b"\x00" + b"\x20\x80\xc0" * w
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(row * h)) + chunk(b"IEND", b"")


def get_token():
    r = requests.get(
        f"{BASE}/cgi-bin/token",
        params={"grant_type": "client_credential", "appid": ENV["WECHAT_APPID"], "secret": ENV["WECHAT_APPSECRET"]},
        timeout=10,
    )
    return parse_json(r)["access_token"]


async def main():
    token = get_token()
    r = requests.post(
        f"{BASE}/cgi-bin/material/add_material",
        params={"access_token": token, "type": "image"},
        files={"media": ("cover.png", png_solid(), "image/png")},
        timeout=60,
    )
    thumb = parse_json(r)["media_id"]
    title = "编解码复测标题✅"
    ext_img = "https://avatars.githubusercontent.com/u/9919?s=200&v=4"
    content = f'<p>正文：中文ABC123，。！emoji🎉</p><img src="{ext_img}">'
    draft_id = None
    try:
        async with Client(
            "http://127.0.0.1:3000/mcp", auth=ENV["WECHAT_MCP_AUTH_TOKEN"]
        ) as c:
            res = await c.call_tool(
                "WeChat_create_draft",
                {"title": title, "content": content, "thumb_media_id": thumb},
            )
            print("MCP工具返回:", res.data)
            draft_id = (res.data or {}).get("draft_media_id")
            converted = (res.data or {}).get("content_images_converted")

        if not draft_id:
            print("FAIL: 未取得 draft_id")
            return
        got = parse_json(
            requests.post(
                f"{BASE}/cgi-bin/draft/get",
                params={"access_token": token},
                json={"media_id": draft_id},
                timeout=30,
            )
        )
        item = got.get("news_item", [{}])[0]
        t, c = item.get("title", ""), item.get("content", "")
        print("读回 title  :", repr(t))
        print("读回 content:", repr(c)[:120])
        text_ok = t == title and "正文：中文ABC123，。！emoji🎉" in c
        img_ok = "mmbiz.qpic.cn" in c and ext_img not in c
        print("正文图转换数:", converted)
        print("RESULT:", "PASS ✅ 中文无损" if text_ok else "FAIL ❌ 文本不一致",
              "| 图床转换", "PASS ✅" if img_ok else "FAIL ❌ 外链未转换")
        if not (text_ok and img_ok):
            sys.exit(1)
    finally:
        if draft_id:
            requests.post(
                f"{BASE}/cgi-bin/draft/delete",
                params={"access_token": token},
                json={"media_id": draft_id},
                timeout=15,
            )
        requests.post(
            f"{BASE}/cgi-bin/material/del_media",
            params={"access_token": token},
            json={"media_id": thumb},
            timeout=15,
        )
        print("已清理测试草稿和素材")


if __name__ == "__main__":
    asyncio.run(main())
