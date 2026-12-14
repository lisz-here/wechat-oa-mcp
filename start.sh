#!/usr/bin/env bash
# 启动 WeChat OA MCP 服务器（streamable-http）
# 用法: ./start.sh [端口]   默认 3000
# 可用环境变量 PYTHON 指定解释器（默认优先 /root/deploy/venv/bin/python）
set -e
cd "$(dirname "$0")"
PORT="${1:-3000}"
PIDFILE=".server.pid"
LOG="server.log"

if [ -z "$PYTHON" ]; then
  if [ -x /root/deploy/venv/bin/python ]; then
    PYTHON=/root/deploy/venv/bin/python
  else
    PYTHON=$(command -v python3)
  fi
fi

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "已在运行 (PID $(cat "$PIDFILE"))"
  exit 0
fi

nohup "$PYTHON" -m wechat_oa_mcp \
  --transport streamable-http --host 0.0.0.0 --port "$PORT" >>"$LOG" 2>&1 &
echo $! >"$PIDFILE"
sleep 1
echo "已启动: http://<服务器IP>:${PORT}/mcp  (PID $(cat "$PIDFILE"), 日志 $(pwd)/$LOG)"
