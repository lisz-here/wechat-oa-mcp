#!/usr/bin/env bash
# 停止 WeChat OA MCP 服务器
cd "$(dirname "$0")"
PIDFILE=".server.pid"
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  kill "$(cat "$PIDFILE")"
  echo "已停止 (PID $(cat "$PIDFILE"))"
  rm -f "$PIDFILE"
else
  echo "未在运行"
  rm -f "$PIDFILE"
fi
