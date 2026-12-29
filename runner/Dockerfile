# TS 执行服务镜像（Playwright Test runner）。多阶段：builder 编译 dist；runtime 装 Chromium，非 root（node 用户）。
# 构建：docker build -t platform-runner ./runner
FROM node:20-bookworm-slim AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:20-bookworm-slim AS runtime

ENV NODE_ENV=production \
    PORT=8931 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright

WORKDIR /app
# 运行期需要 full node_modules：src/server.ts 会调用 typescript 的 tsc 做用例类型检查，
# 也会直接 spawn @playwright/test 的 cli.js，缺 devDependency 会跑不起来。
COPY --from=build /app ./

# Chromium 与其系统依赖（apt 需要 root，装在切用户之前）；浏览器落在 PLAYWRIGHT_BROWSERS_PATH
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
    && npx playwright install --with-deps chromium \
    && npm cache clean --force \
    && chown -R node:node /app /ms-playwright

USER node
EXPOSE 8931

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:8931/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "dist/server.js"]
