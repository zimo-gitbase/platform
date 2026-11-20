# TS 后端镜像（NestJS + Prisma）。多阶段：builder 编译 + prisma generate，runtime 非 root（node 用户）。
# 构建：docker build -t platform-api ./api
FROM node:20-slim AS deps

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

FROM node:20-slim AS build

# prisma 引擎依赖 openssl（slim 镜像默认没带）
RUN apt-get update && apt-get install -y --no-install-recommends openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npx prisma generate && npm run build

FROM node:20-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV NODE_ENV=production \
    API_PORT=8003 \
    API_PUBLISH_PORT=8002

WORKDIR /app
COPY package.json package-lock.json ./
# 生产依赖 + prisma CLI（启动时 db push 用；prisma 是 devDependency，得单独补装）
RUN npm ci --omit=dev \
    && npm install --no-save --no-package-lock prisma@^6.2.1 \
    && npm cache clean --force

COPY --from=build /app/dist ./dist
COPY --from=build /app/prisma ./prisma
COPY --from=build /app/node_modules/.prisma ./node_modules/.prisma
COPY --from=build /app/node_modules/@prisma ./node_modules/@prisma

# 上游 app 只监听 127.0.0.1（api/src/main.ts 的 listen(port, '127.0.0.1')），
# 容器发布端口打不进 loopback，故用标准库 net 做一次 0.0.0.0:8002 → 127.0.0.1:8003 的端口桥。
# 改的是启动方式，不动上游源码；等上游支持 API_HOST 后删掉本文件与 CMD 里的前半段即可。
RUN printf '%s\n' \
    '// 0.0.0.0:API_PUBLISH_PORT -> 127.0.0.1:API_PORT 的 TCP 端口桥（容器网络需要）' \
    'const net = require("net");' \
    'const upstreamPort = Number(process.env.API_PORT || 8003);' \
    'const publishPort = Number(process.env.API_PUBLISH_PORT || 8002);' \
    'net.createServer((client) => {' \
    '  const upstream = net.connect(upstreamPort, "127.0.0.1");' \
    '  client.pipe(upstream).pipe(client);' \
    '  const close = () => { client.destroy(); upstream.destroy(); };' \
    '  client.on("error", close).on("close", close);' \
    '  upstream.on("error", close).on("close", close);' \
    '}).listen(publishPort, "0.0.0.0", () => {' \
    '  console.log("[api-port-bridge] 0.0.0.0:" + publishPort + " -> 127.0.0.1:" + upstreamPort);' \
    '});' \
    > /app/docker-port-bridge.js \
    && chown -R node:node /app

USER node
EXPOSE 8002

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:8002/api/health/').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

# 启动脚本：有 prisma/migrations 用 migrate deploy（可追溯、可回滚），没有才退回 db push；
# 然后拉起端口桥与 Nest 主进程。exec 保证 node 是 PID 1 的替代者，信号能正常转发。
RUN printf '%s\n' \
    '#!/bin/sh' \
    'set -e' \
    'if [ -d /app/prisma/migrations ]; then' \
    '  echo "[entrypoint] prisma migrate deploy"' \
    '  npx prisma migrate deploy' \
    'else' \
    '  echo "[entrypoint] no migrations dir, fallback prisma db push"' \
    '  npx prisma db push --skip-generate' \
    'fi' \
    'node /app/docker-port-bridge.js &' \
    'exec node /app/dist/main.js' \
    > /app/docker-entrypoint.sh \
    && chmod +x /app/docker-entrypoint.sh

CMD ["sh", "/app/docker-entrypoint.sh"]
