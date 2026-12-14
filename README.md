# wechat-oa-mcp

微信公众号 MCP 服务器：**本地直连微信官方 API，无任何第三方中转**。

给大模型客户端（Claude、Cursor 等）提供公众号草稿创建 / 发布 / 素材管理能力，
AppID、AppSecret、access_token 全程留在服务端。

## 特性

- 🔒 **直连官方接口** — 所有请求直发 `api.weixin.qq.com`，凭据不经过任何第三方
- 🤖 **token 自动管理** — access_token 自动获取、缓存、过期刷新、失效重试，工具调用无需传入
- 🖼️ **正文图自动转图床** — 正文 `<img src>` 外链自动上传微信 `uploadimg` 并替换
  （外链发布后会被微信过滤，详见下文），超 1MB 自动压缩
- 🌐 **streamable-http / stdio / sse** 三种传输，远程接入带 Bearer Token 鉴权
- 📦 **标准 Python 包** — `pip install` 即用，附 Docker 镜像构建与自动化测试

## 快速开始

### 源码运行

```bash
git clone https://github.com/lisz-here/wechat-oa-mcp.git
cd wechat-oa-mcp
python3 -m venv venv && source venv/bin/activate
pip install -e .

cp .env.example .env   # 填入 WECHAT_APPID / WECHAT_APPSECRET / WECHAT_MCP_AUTH_TOKEN
./start.sh             # 默认 3000 端口；./stop.sh 停止，tail -f server.log 看日志
```

### pip 安装

```bash
pip install git+https://github.com/lisz-here/wechat-oa-mcp.git
wechat-oa-mcp --transport streamable-http --port 3000
```

### Docker

```bash
cp .env.example .env   # 填好凭据
docker compose up -d --build
```

### Windows 单文件 exe

在 Windows 上运行 `build_exe.bat`（需要 Python 3.10+），产物在 `dist\wechat-oa-mcp.exe`。
无需安装 Python：把 `.env.example` 复制为 **exe 同目录**的 `.env` 并填入凭据，
双击 exe 即在 `http://127.0.0.1:3000/mcp` 提供服务。

也可以不自己动手：推送 `v*` 标签到 GitHub 后，
CI（[.github/workflows/release.yml](.github/workflows/release.yml)）会在 Windows runner
上自动构建并把 exe 挂到 Release 附件。

## 配置

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `WECHAT_APPID` | ✅ | 公众号 AppID（后台「设置与开发 → 基本配置」） |
| `WECHAT_APPSECRET` | ✅ | 公众号 AppSecret |
| `WECHAT_MCP_AUTH_TOKEN` | 建议配置 | 端点访问令牌，客户端以 `Authorization: Bearer <token>` 传入；生成：`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`。仅本机 localhost 使用时可留空（无鉴权） |

另外需在公众号后台「设置与开发 → 开发接口管理 → **IP 白名单**」中加入服务器的公网出口 IP。

## 工具一览

| 工具 | 说明 |
| --- | --- |
| `WeChat_create_draft` | 创建草稿（自动上传封面、自动转换正文图） |
| `WeChat_publish_draft` | 发布草稿 |
| `WeChat_del_draft` | 删除草稿 |
| `WeChat_del_material` | 删除永久素材 |
| `WeChat_upload_image` | 上传封面图（永久素材），返回 `thumb_media_id` |
| `WeChat_upload_content_image` | 上传正文图（`uploadimg`），返回微信图床 URL |
| `WeChat_get_access_token` | 验证凭据配置（不返回 token 明文） |

## 正文图片（重要）

微信要求正文 `<img src>` 必须是 `uploadimg` 接口返回的 `mmbiz.qpic.cn` 地址，
**外部图片 URL 在正式发布后会被过滤不显示**（草稿本地预览往往正常，容易误判）。

`WeChat_create_draft` 默认自动完成转换：正文里的外链图片由服务端下载 →
上传微信图床 → 替换 src。返回值中可查看结果：

- `content_images_converted`：成功转换的图片数
- `content_image_errors`：失败明细（单图失败不阻断建稿，保留原 URL）

如需关闭，传 `convert_content_images: false`；也可先用 `WeChat_upload_content_image`
手动预处理 HTML。

## MCP 客户端接入

streamable-http（远程）：

```json
{
  "mcpServers": {
    "wechat-oa": {
      "type": "http",
      "url": "http://127.0.0.1:3000/mcp",
      "headers": {
        "Authorization": "Bearer <WECHAT_MCP_AUTH_TOKEN>"
      }
    }
  }
}
```

stdio（本地拉起，无需令牌）：

```json
{
  "mcpServers": {
    "wechat-oa": {
      "command": "wechat-oa-mcp",
      "args": ["--transport", "stdio"]
    }
  }
}
```

完整示例见 [mcp-client-config.example.json](mcp-client-config.example.json)。

## 项目结构

```
├── src/wechat_oa_mcp/
│   ├── server.py       # MCP 工具与微信 API 封装
│   ├── cli.py          # 命令行入口
│   └── __main__.py     # python -m wechat_oa_mcp
├── tests/              # 单元测试（离线）
├── scripts/            # 端到端诊断脚本（需真实凭据）
├── Dockerfile / docker-compose.yml
├── .env.example
└── start.sh / stop.sh  # 手动部署启停（非 systemd）
```

## 开发

```bash
pip install -e ".[dev]"
pytest -q                          # 单元测试，全部离线
python scripts/e2e_mcp_check.py    # 端到端：真实调用微信 API 并自清理测试数据
python scripts/debug_codec.py      # 编解码行为对照实验
```

## 安全说明

- AppID/AppSecret 只存在于服务端 `.env`（已 gitignore），不下发客户端、不出现在工具返回值
- HTTP 传输务必配置 `WECHAT_MCP_AUTH_TOKEN`；公网暴露时建议在防火墙/安全组限制来源 IP
- 工具可发布公众号内容（`WeChat_publish_draft`），请只给可信客户端授权

## License

[MIT](LICENSE)
