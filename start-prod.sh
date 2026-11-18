#!/bin/sh
# 生产形态（Docker + MySQL）：首次会构建镜像，之后用 docker compose 管理。
# 启动前确认根目录 .env 里已有 magpie 配置；MySQL 密码在 docker-compose.yml 的环境变量里改。
cd "$(dirname "$0")" || exit 1
docker compose up -d --build
echo "后端 http://127.0.0.1:8000/api/health/ · 前端 http://127.0.0.1:5173"
echo "查看日志：docker compose logs -f backend"
