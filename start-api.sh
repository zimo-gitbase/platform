#!/bin/sh
# 启动 TS 后端（NestJS + Prisma + PostgreSQL，迁移第三步的新后端）。
# 与 Django 并行运行：Django 默认 8000，新后端默认 8002（API_PORT 可覆盖）。
# 端口被占用时自动顺延（上限 +20），实际端口写入项目根 .api-port，
# 前端 vite 代理据此指向新后端；删除 .api-port 即回滚到 Django 后端。
# 首次：cd api && npm install && cp .env.example .env（改 DATABASE_URL）&& npx prisma db push
cd "$(dirname "$0")/api" || exit 1
npm run build || exit 1
BASE_PORT="${API_PORT:-8002}"
PORT="$BASE_PORT"
i=0
while [ $i -lt 20 ]; do
  if node -e "const s=require('net').createServer();s.once('error',()=>process.exit(1));s.listen($PORT,'127.0.0.1',()=>{s.close();process.exit(0)})" 2>/dev/null; then
    break
  fi
  PORT=$((PORT + 1)); i=$((i + 1))
done
echo "$PORT" > ../.api-port
echo "TS 后端启动： http://127.0.0.1:$PORT （健康检查 /api/health ；端口已写入 .api-port，前端重启 npm run dev 后即指向新后端）"
API_PORT="$PORT" node dist/main.js
