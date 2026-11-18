#!/bin/sh
# 本地开发启动（免 Docker / 免 MySQL）：SQLite 开发库 + 核心依赖，保证 Mac 上一次跑通。
# 生产环境：安装 backend/requirements-prod.txt 并设置 DB_ENGINE=mysql 后连接 MySQL。
# 端口策略：默认 8000；被占用时自动顺延到下一个空闲端口（多半是上一个后端没关），
# 实际端口写入项目根目录 .backend-port，前端 vite 代理自动读取，前后端不会脱节。
# 固定端口可用环境变量：BACKEND_PORT=8000 sh start-dev.sh
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT/backend"
PY=$(command -v python3.12 || command -v python3)
echo "使用 Python: $PY"
"$PY" -m venv .venv 2>/dev/null || true
. .venv/bin/activate
pip install -q -r requirements.txt
DB_ENGINE=sqlite python manage.py migrate

pick_port() {
  "$PY" - "$1" <<'PYEOF'
import socket, sys
start = int(sys.argv[1])
for p in range(start, start + 20):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", p))
    except OSError:
        s.close()
        continue
    s.close()
    print(p)
    break
else:
    sys.exit(1)
PYEOF
}

if [ -n "$BACKEND_PORT" ]; then
  PORT=$BACKEND_PORT
else
  PORT=$(pick_port 8000) || { echo "8000-8019 全部被占用，无法启动后端，请先关掉占用端口的程序"; exit 1; }
fi
echo "$PORT" > "$ROOT/.backend-port"
if [ "$PORT" != "8000" ]; then
  echo "⚠️ 默认端口 8000 已被占用（多半是上一个后端进程没关），自动改用 $PORT"
fi
echo "后端启动： http://127.0.0.1:$PORT （另开终端在 frontend/ 执行 npm install && npm run dev 打开 http://127.0.0.1:5173）"
echo "提示：前端若已经开着，重启一次 npm run dev，它会按 .backend-port 把 /api 代理指向 $PORT"
DB_ENGINE=sqlite python manage.py runserver 127.0.0.1:$PORT
