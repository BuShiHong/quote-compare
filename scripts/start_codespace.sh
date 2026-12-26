#!/usr/bin/env bash
# GitHub Codespaces 启动脚本：8010 端口没有服务时，后台启动报价比价系统。
# 账号密码从 Codespaces secrets（KLD_USERNAME / KLD_PASSWORD / ITDIDA_USERNAME / ITDIDA_PASSWORD）读取。
set -e

cd "$(dirname "$0")/.."
PORT="${PORT:-8010}"
LOG="/tmp/quote-compare.log"

if python - "$PORT" <<'PY'
import socket, sys
s = socket.socket()
s.settimeout(1)
sys.exit(0 if s.connect_ex(("127.0.0.1", int(sys.argv[1]))) == 0 else 1)
PY
then
  echo "报价比价系统已在端口 ${PORT} 运行"
  exit 0
fi

nohup python -m uvicorn app:app --host 0.0.0.0 --port "$PORT" > "$LOG" 2>&1 &
echo "报价比价系统已在后台启动：端口 ${PORT}，日志 ${LOG}"
echo "查看日志：tail -f ${LOG}"
