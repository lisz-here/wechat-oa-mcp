#!/usr/bin/env python3
"""
微信公众号 MCP 服务器（本地直连官方 API 版）

与 wechat_oa_mcp 的区别：
- 直接请求 https://api.weixin.qq.com，无任何第三方中转
- AppID/AppSecret 从 .env 或环境变量读取，不经过工具调用暴露给外部
- access_token 由服务器内部自动获取并缓存，工具无需再传

凭据配置（二选一）：
1. 在本目录 .env 中写入 WECHAT_APPID / WECHAT_APPSECRET
2. 由 MCP 客户端以环境变量 WECHAT_APPID / WECHAT_APPSECRET 传入

注意：需在公众号后台「设置与开发 - 开发接口管理 - IP 白名单」中
添加本服务器的公网出口 IP，否则获取 access_token 会被拒绝。
"""

import argparse
import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import requests
from dotenv import load_dotenv

from fastmcp import FastMCP
from fastmcp.server.auth.auth import AccessToken, TokenVerifier

BASE_URL = "https://api.weixin.qq.com"


def _load_env_files() -> None:
    """加载 .env：优先 exe 所在目录（打包运行），其次当前工作目录，
    最后项目根目录（源码布局）。"""
    candidates = [Path.cwd() / ".env"]
    if getattr(sys, "frozen", False):  # PyInstaller 打包的 exe
        candidates.insert(0, Path(sys.executable).resolve().parent / ".env")
    else:
        candidates.append(Path(__file__).resolve().parents[2] / ".env")
    for path in candidates:
        if path.is_file():
            load_dotenv(path)
            return


_load_env_files()

class StaticTokenVerifier(TokenVerifier):
    """静态 Bearer Token 校验（公网 HTTP 端点访问控制）"""

    def __init__(self, token: str):
        super().__init__()
        self._token = token

    async def verify_token(self, token: str) -> Optional[AccessToken]:
        if token and secrets.compare_digest(token, self._token):
            return AccessToken(token=token, client_id="wechat-oa-client", scopes=[])
        return None


def _build_auth() -> Optional[StaticTokenVerifier]:
    token = os.environ.get("WECHAT_MCP_AUTH_TOKEN", "").strip()
    return StaticTokenVerifier(token) if token else None


mcp = FastMCP("wechat-oa", auth=_build_auth())

_token_lock = threading.Lock()
_token_cache: Dict[str, Any] = {"token": "", "expires_at": 0.0}

_CONTENT_MAX_CHARS = 20000
_IMAGE_MAX_BYTES = 10 * 1024 * 1024  # 永久素材图片上限 10MB
_UPLOADIMG_MAX_BYTES = 1024 * 1024  # 正文图 uploadimg 接口上限 1MB

# 微信自家图床域名，正文里已是这些域名的图无需再转换
_WECHAT_IMG_HOSTS = ("qpic.cn", "qlogo.cn", "weixin.qq.com")
_IMG_SRC_RE = re.compile(
    r'(<img\b[^>]*?\bsrc\s*=\s*["\'])(https?://[^"\']+)(["\'])', re.IGNORECASE
)


class WeChatError(Exception):
    """微信接口业务错误"""

    def __init__(self, errcode: Any, errmsg: str):
        self.errcode = errcode
        self.errmsg = errmsg
        super().__init__(f"微信接口错误 [{errcode}]: {errmsg}")


def _fail(message: str, **extra: Any) -> Dict[str, Any]:
    return {"success": False, "error": message, **extra}


def _ok(**extra: Any) -> Dict[str, Any]:
    return {"success": True, "error": None, **extra}


def _get_credentials(appid: str = "", appsecret: str = "") -> Tuple[str, str]:
    appid = (appid or os.environ.get("WECHAT_APPID", "")).strip()
    appsecret = (appsecret or os.environ.get("WECHAT_APPSECRET", "")).strip()
    if not appid or not appsecret:
        raise RuntimeError(
            "缺少凭据：请在 .env 中配置 WECHAT_APPID / WECHAT_APPSECRET，"
            "或以环境变量传入"
        )
    return appid, appsecret


def _check_result(data: Dict[str, Any]) -> None:
    errcode = data.get("errcode", 0)
    if errcode:
        raise WeChatError(errcode, data.get("errmsg", "未知错误"))


def _resp_json(resp: requests.Response) -> Dict[str, Any]:
    """微信接口响应统一按 UTF-8 解析（其响应常缺 charset 声明，
    requests 会按 latin-1 猜编码导致中文乱码）"""
    return json.loads(resp.content.decode("utf-8"))


def _post_body(payload: Dict[str, Any]) -> Tuple[bytes, Dict[str, str]]:
    """构造请求体：必须以 UTF-8 原文发送中文。

    不能用 requests 的 json= 参数——它默认 ensure_ascii=True，
    会把中文转成 \\uXXXX 转义，而微信接口不做转义还原，
    会把转义序列当正文原样保存。
    """
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return body, {"Content-Type": "application/json; charset=utf-8"}


def get_access_token(force: bool = False, appid: str = "", appsecret: str = "") -> str:
    """获取并缓存 access_token（过期前 2 分钟自动刷新）"""
    with _token_lock:
        if (
            not force
            and _token_cache["token"]
            and time.time() < _token_cache["expires_at"]
        ):
            return _token_cache["token"]

        appid, appsecret = _get_credentials(appid, appsecret)
        resp = requests.get(
            f"{BASE_URL}/cgi-bin/token",
            params={
                "grant_type": "client_credential",
                "appid": appid,
                "secret": appsecret,
            },
            timeout=10,
        )
        resp.raise_for_status()
        data = _resp_json(resp)
        if "access_token" not in data:
            _check_result(data)
            raise WeChatError(data.get("errcode"), "未能获取有效的 access_token")

        _token_cache["token"] = data["access_token"]
        # 提前 2 分钟过期，避免边界失效
        _token_cache["expires_at"] = time.time() + data.get("expires_in", 7200) - 120
        return _token_cache["token"]


def _post_json(path: str, payload: Dict[str, Any], timeout: int = 15) -> Dict[str, Any]:
    token = get_access_token()
    body, headers = _post_body(payload)
    resp = requests.post(
        f"{BASE_URL}{path}",
        params={"access_token": token},
        data=body,
        headers=headers,
        timeout=timeout,
    )
    resp.raise_for_status()
    data = _resp_json(resp)
    # access_token 失效时强制刷新后重试一次
    if data.get("errcode") in (40001, 40014, 42001):
        token = get_access_token(force=True)
        resp = requests.post(
            f"{BASE_URL}{path}",
            params={"access_token": token},
            data=body,
            headers=headers,
            timeout=timeout,
        )
        resp.raise_for_status()
        data = _resp_json(resp)
    _check_result(data)
    return data


def _guess_image_type(content_type: str, url: str) -> Tuple[str, str]:
    """返回 (文件名, MIME 类型)"""
    ext_by_type = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/gif": ".gif",
        "image/bmp": ".bmp",
    }
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in ext_by_type:
        return f"cover{ext_by_type[ctype]}", ctype
    suffix = Path(urlparse(url).path).suffix.lower()
    if suffix in (".jpg", ".jpeg", ".png", ".gif", ".bmp"):
        ctype = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".gif": "image/gif",
            ".bmp": "image/bmp",
        }[suffix]
        return f"cover{suffix if suffix != '.jpeg' else '.jpg'}", ctype
    return "cover.jpg", "image/jpeg"


def upload_image(image_url: str) -> str:
    """下载图片并上传为永久素材，返回 media_id（用于封面图）"""
    if not re.match(r"^https?://", image_url):
        raise ValueError("image_url 必须是 http(s) 开头的完整 URL")

    img_resp = requests.get(image_url, timeout=30)
    img_resp.raise_for_status()
    body = img_resp.content
    if not body:
        raise ValueError("图片内容为空")
    if len(body) > _IMAGE_MAX_BYTES:
        raise ValueError(f"图片超过 10MB 限制（{len(body)} 字节）")

    filename, ctype = _guess_image_type(
        img_resp.headers.get("Content-Type", ""), image_url
    )
    token = get_access_token()
    resp = requests.post(
        f"{BASE_URL}/cgi-bin/material/add_material",
        params={"access_token": token, "type": "image"},
        files={"media": (filename, body, ctype)},
        timeout=60,
    )
    resp.raise_for_status()
    data = _resp_json(resp)
    _check_result(data)
    media_id = data.get("media_id")
    if not media_id:
        raise WeChatError(data.get("errcode"), "上传素材未返回 media_id")
    return media_id


def _maybe_shrink_image(body: bytes, ctype: str) -> Tuple[bytes, str]:
    """超过 uploadimg 1MB 限制时用 Pillow 压缩，返回 (字节, MIME)"""
    if len(body) <= _UPLOADIMG_MAX_BYTES:
        return body, ctype
    try:
        from io import BytesIO

        from PIL import Image
    except ImportError:
        raise ValueError(
            f"图片 {len(body)} 字节超过 uploadimg 1MB 限制，且 Pillow 不可用无法压缩"
        )

    img = Image.open(BytesIO(body))
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    quality = 85
    for _ in range(12):
        buf = BytesIO()
        img.save(buf, "JPEG", quality=quality)
        if buf.tell() <= _UPLOADIMG_MAX_BYTES:
            return buf.getvalue(), "image/jpeg"
        img = img.resize(
            (max(1, int(img.width * 0.8)), max(1, int(img.height * 0.8)))
        )
        quality = max(60, quality - 5)
    raise ValueError(f"图片压缩后仍超过 {_UPLOADIMG_MAX_BYTES} 字节，放弃上传")


def upload_content_image(image_url: str) -> str:
    """下载图片并调用 uploadimg 上传为正文图，返回微信图床 URL。

    正文 <img src> 必须使用该接口返回的地址，外部图片 URL
    在发布后会被微信过滤掉。
    """
    if not re.match(r"^https?://", image_url):
        raise ValueError("image_url 必须是 http(s) 开头的完整 URL")

    img_resp = requests.get(image_url, timeout=30)
    img_resp.raise_for_status()
    body = img_resp.content
    if not body:
        raise ValueError(f"图片内容为空: {image_url}")

    filename, ctype = _guess_image_type(
        img_resp.headers.get("Content-Type", ""), image_url
    )
    body, ctype = _maybe_shrink_image(body, ctype)

    token = get_access_token()
    resp = requests.post(
        f"{BASE_URL}/cgi-bin/media/uploadimg",
        params={"access_token": token},
        files={"media": (filename, body, ctype)},
        timeout=60,
    )
    resp.raise_for_status()
    data = _resp_json(resp)
    _check_result(data)
    wx_url = data.get("url")
    if not wx_url:
        raise WeChatError(data.get("errcode"), "uploadimg 未返回 url")
    return wx_url


def _is_wechat_img(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in _WECHAT_IMG_HOSTS)


def _process_content_images(content: str) -> Tuple[str, int, list]:
    """把正文 <img src> 里的外部图片 URL 转换为微信图床地址。

    返回 (新正文, 成功转换数, 失败明细)；已是微信图床的图保持原样。
    """
    converted = 0
    errors: list = []

    def _replace(m: "re.Match[str]") -> str:
        nonlocal converted
        prefix, url, suffix = m.group(1), m.group(2), m.group(3)
        if _is_wechat_img(url):
            return m.group(0)
        try:
            wx_url = upload_content_image(url)
            converted += 1
            return f"{prefix}{wx_url}{suffix}"
        except Exception as e:  # 单图失败不阻断整篇
            errors.append(f"{url}: {e}")
            return m.group(0)

    return _IMG_SRC_RE.sub(_replace, content), converted, errors


# ---------------------------------------------------------------------------
# MCP 工具
# ---------------------------------------------------------------------------


@mcp.tool()
def WeChat_get_access_token(appid: str = "", appsecret: str = "") -> Dict[str, Any]:
    """
    获取微信公众号 Access Token（用于验证凭据配置是否正确）

    参数说明:
    - appid: (可选) 公众号 AppID，默认读取 .env / 环境变量 WECHAT_APPID
    - appsecret: (可选) 公众号 AppSecret，默认读取 .env / 环境变量 WECHAT_APPSECRET

    返回: success, error, expires_in（不返回 token 本身以免泄露到对话记录）
    """
    try:
        token = get_access_token(force=True, appid=appid, appsecret=appsecret)
        return _ok(expires_in=7200, token_length=len(token))
    except Exception as e:
        return _fail(str(e), expires_in=None)


@mcp.tool()
def WeChat_create_draft(
    title: str,
    content: str,
    image_url: str = "",
    thumb_media_id: str = "",
    author: str = "",
    digest: str = "",
    content_source_url: str = "",
    need_open_comment: int = 0,
    convert_content_images: bool = True,
) -> Dict[str, Any]:
    """
    创建微信公众号草稿

    参数说明:
    - title: 文章标题（必填）
    - content: 图文内容，支持 HTML，<2万字符（必填）
    - image_url: 封面图片 URL，将下载并上传为永久素材（与 thumb_media_id 二选一）
    - thumb_media_id: 已上传的封面素材 ID（与 image_url 二选一，优先使用）
    - author: (可选) 作者名称
    - digest: (可选) 摘要，默认取正文前 54 字
    - content_source_url: (可选) 原文链接
    - need_open_comment: (可选) 0 关闭评论(默认)，1 开启
    - convert_content_images: (可选，默认 true) 自动把正文 <img src> 的外部
      图片 URL 上传到微信图床并替换；正文图必须是微信 uploadimg 接口地址，
      外部图片在发布后会被过滤不显示

    返回: success, error, draft_media_id, thumb_media_id,
          content_images_converted, content_image_errors
    """
    try:
        if not title.strip():
            raise ValueError("标题不能为空")
        if not content.strip():
            raise ValueError("正文内容不能为空")
        if len(content) > _CONTENT_MAX_CHARS:
            raise ValueError(f"正文超过 {_CONTENT_MAX_CHARS} 字符限制")

        if not thumb_media_id and not image_url:
            raise ValueError("封面必须提供 image_url 或 thumb_media_id 之一")

        used_thumb = thumb_media_id
        if not used_thumb:
            used_thumb = upload_image(image_url)

        converted, img_errors = 0, []
        if convert_content_images:
            content, converted, img_errors = _process_content_images(content)

        if not digest:
            digest = re.sub(r"<[^>]+>", "", content).strip()[:54]

        data = _post_json(
            "/cgi-bin/draft/add",
            {
                "articles": [
                    {
                        "title": title.strip(),
                        "author": author.strip(),
                        "digest": digest,
                        "content": content,
                        "content_source_url": content_source_url.strip(),
                        "thumb_media_id": used_thumb,
                        "need_open_comment": int(need_open_comment) in (1, True),
                    }
                ]
            },
            timeout=60,
        )
        return _ok(
            draft_media_id=data.get("media_id"),
            thumb_media_id=used_thumb,
            content_images_converted=converted,
            content_image_errors=img_errors,
        )
    except Exception as e:
        return _fail(
            str(e),
            draft_media_id=None,
            thumb_media_id=None,
            content_images_converted=0,
            content_image_errors=[],
        )


@mcp.tool()
def WeChat_publish_draft(draft_media_id: str) -> Dict[str, Any]:
    """
    发布微信公众号草稿

    参数说明:
    - draft_media_id: 草稿 ID，即 WeChat_create_draft 返回的 draft_media_id

    返回: success, error, publish_id
    """
    try:
        if not draft_media_id.strip():
            raise ValueError("draft_media_id 不能为空")
        data = _post_json(
            "/cgi-bin/freepublish/submit",
            {"media_id": draft_media_id.strip()},
            timeout=30,
        )
        return _ok(publish_id=data.get("publish_id"))
    except Exception as e:
        return _fail(str(e), publish_id=None)


@mcp.tool()
def WeChat_del_draft(media_id: str) -> Dict[str, Any]:
    """
    删除微信公众号草稿

    参数说明:
    - media_id: 草稿 ID，即 WeChat_create_draft 返回的 draft_media_id

    返回: success, error
    """
    try:
        if not media_id.strip():
            raise ValueError("media_id 不能为空")
        _post_json("/cgi-bin/draft/delete", {"media_id": media_id.strip()})
        return _ok()
    except Exception as e:
        return _fail(str(e))


@mcp.tool()
def WeChat_del_material(media_id: str) -> Dict[str, Any]:
    """
    删除微信公众号永久素材

    参数说明:
    - media_id: 素材 ID，即 WeChat_create_draft 返回的 thumb_media_id

    返回: success, error
    """
    try:
        if not media_id.strip():
            raise ValueError("media_id 不能为空")
        _post_json("/cgi-bin/material/del_media", {"media_id": media_id.strip()})
        return _ok()
    except Exception as e:
        return _fail(str(e))


@mcp.tool()
def WeChat_upload_image(image_url: str) -> Dict[str, Any]:
    """
    下载图片并上传为公众号永久素材（封面图，返回 media_id）

    参数说明:
    - image_url: 图片 URL（http/https）

    返回: success, error, thumb_media_id
    """
    try:
        media_id = upload_image(image_url)
        return _ok(thumb_media_id=media_id)
    except Exception as e:
        return _fail(str(e), thumb_media_id=None)


@mcp.tool()
def WeChat_upload_content_image(image_url: str) -> Dict[str, Any]:
    """
    下载图片并上传为正文图（uploadimg 接口），返回微信图床 URL

    正文 <img src> 必须使用本接口返回的 mmbiz.qpic.cn 地址，
    外部图片 URL 在正式发布后会被微信过滤掉。
    超过 1MB 的图会自动压缩。WeChat_create_draft 默认已自动做此转换，
    本工具供需要单独预处理正文 HTML 的场景使用。

    参数说明:
    - image_url: 图片 URL（http/https）

    返回: success, error, content_image_url
    """
    try:
        wx_url = upload_content_image(image_url)
        return _ok(content_image_url=wx_url)
    except Exception as e:
        return _fail(str(e), content_image_url=None)


def run(
    transport: str = "streamable-http",
    host: str = "127.0.0.1",
    port: Optional[int] = None,
    debug: bool = False,
):
    """启动服务器"""
    if transport != "stdio" or debug:
        print(f"启动 WeChat OA MCP 服务器（本地直连官方 API），传输协议: {transport}")
        if port is not None:
            print(f"监听地址: {host}:{port}")
        if not (os.environ.get("WECHAT_APPID") and os.environ.get("WECHAT_APPSECRET")):
            print("警告: 未检测到 WECHAT_APPID / WECHAT_APPSECRET，"
                  "请在 .env 或环境变量中配置")
        if transport != "stdio" and not os.environ.get("WECHAT_MCP_AUTH_TOKEN", "").strip():
            print("警告: HTTP 传输未配置 WECHAT_MCP_AUTH_TOKEN，"
                  "任何能访问该端口的程序都可调用工具，仅建议本机或可信网络使用！")

    run_kwargs = {"transport": transport}
    if transport != "stdio":
        run_kwargs["host"] = host
        if port is not None:
            run_kwargs["port"] = port

    try:
        mcp.run(**run_kwargs)
    except KeyboardInterrupt:
        if transport != "stdio" or debug:
            print("\n服务器已停止")
    except Exception as e:
        if transport != "stdio" or debug:
            print(f"服务器异常: {e}")
        raise


def main():
    parser = argparse.ArgumentParser(description="WeChat OA MCP 服务器（本地直连版）")
    parser.add_argument(
        "--host",
        type=str,
        default=os.environ.get("WECHAT_MCP_HOST", "127.0.0.1"),
        help="监听地址（HTTP 传输，默认 127.0.0.1；可用环境变量 WECHAT_MCP_HOST 覆盖）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("WECHAT_MCP_PORT", "3000")),
        help="监听端口（默认 3000；可用环境变量 WECHAT_MCP_PORT 覆盖）",
    )
    parser.add_argument(
        "--transport",
        type=str,
        choices=["sse", "stdio", "streamable-http"],
        default="streamable-http",
        help="指定通信协议（默认 streamable-http）",
    )
    parser.add_argument("--debug", action="store_true", help="启用调试模式")
    args = parser.parse_args()

    # 用户未显式指定 --transport 且管道运行（如 MCP 客户端拉起）时，强制 stdio；
    # 显式指定的传输协议始终生效（便于后台以 sse/http 启动）
    explicit = "--transport" in sys.argv
    is_piped = not os.isatty(sys.stdin.fileno()) or not os.isatty(sys.stdout.fileno())
    transport = "stdio" if (is_piped and not explicit) else args.transport
    run(transport=transport, host=args.host, port=args.port, debug=args.debug)


if __name__ == "__main__":
    main()
