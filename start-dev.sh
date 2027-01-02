#!/bin/sh
# 本地开发启动（免 Docker / 免 MySQL）：SQLite 开发库 + 核心依赖，保证 Mac 上一次跑通。
# 生产环境：安装 backend/requirements-prod.txt 并设置 DB_ENGINE=mysql 后连接 MySQL。
# 端口策略：默认 8000；被占用时自动顺延到下一个空闲端口（多半是上一个后端没关），
# 实际端口写入项目根目录 .backend-port，前端 vite 代理自动读取，前后端不会脱节。
# 固定端口可用环境变量：BACKEND_PORT=8000 sh start-dev.sh
set -e
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT/backend"
VENV_PY="$ROOT/backend/.venv/bin/python"
if [ ! -x "$VENV_PY" ]; then
  PY=$(command -v python3.12 || command -v python3)
  echo "创建 Python 虚拟环境：$PY"
  "$PY" -m venv .venv
fi
# uv 创建的既有虚拟环境可能没有 pip；禁止使用 PATH 上其他 Python 的 pip。
echo "后端 Python: $VENV_PY"
if ! "$VENV_PY" -m pip --version >/dev/null 2>&1; then
  echo "当前虚拟环境缺少 pip，正在初始化"
  "$VENV_PY" -m ensurepip --upgrade
fi
"$VENV_PY" -m pip install -q -r requirements.txt
if ! "$VENV_PY" -c 'import tree_sitter_javascript, tree_sitter_typescript, yaml'; then
  echo "⚠️ 当前环境的源码分析依赖仍不可用；项目与测试管理可运行，源码分析需修复依赖后重启" >&2
fi
DB_ENGINE=sqlite "$VENV_PY" manage.py migrate --noinput

pick_port() {
  "$VENV_PY" - "$1" <<'PYEOF'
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
PLATFORM_LOCAL_DIRECTORY_PICKER="${PLATFORM_LOCAL_DIRECTORY_PICKER:-1}" DB_ENGINE=sqlite "$VENV_PY" manage.py runserver 127.0.0.1:$PORT
