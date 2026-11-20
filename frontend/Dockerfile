# 前端镜像：node 构建 Vue 产物 → nginx（非 root，unprivileged 变体）静态托管 + /api 反代 Django。
# 构建：docker build -t platform-frontend ./frontend
FROM node:20-alpine AS build

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS runtime

# 上游由 compose 注入（BACKEND_UPSTREAM=backend:8000）；模板在容器启动时由 nginx 官方 entrypoint envsubst
ENV BACKEND_UPSTREAM=backend:8000

# 去掉默认站点，写一份模板：静态资源 + /api 反代 + /healthz 给健康检查
# 单引号包住每一行，构建期的 shell 不会展开 ${...} / $host，留给运行期 envsubst 与 nginx 自己
RUN rm -f /etc/nginx/conf.d/default.conf \
    && mkdir -p /etc/nginx/templates \
    && printf '%s\n' \
    'server {' \
    '    listen 8080;' \
    '    server_name _;' \
    '    root /usr/share/nginx/html;' \
    '    index index.html;' \
    '    client_max_body_size 64m;' \
    '' \
    '    location = /healthz { access_log off; return 200 "ok\n"; }' \
    '' \
    '    # 用变量 + Docker 内置 DNS（127.0.0.11）：后端容器重建换 IP 能跟着解析，' \
    '    # 且 nginx 启动不因上游暂不可达而直接退出（静态 proxy_pass 会在启动期做 DNS 解析并 1 号退出）' \
    '    resolver 127.0.0.11 valid=10s ipv6=off;' \
    '    set $backend_upstream http://${BACKEND_UPSTREAM};' \
    '' \
    '    # 4xx/5xx 也走 JSON 的后端错误体，前端 axios 才能解析' \
    '    location /api/ {' \
    '        proxy_pass $backend_upstream;' \
    '        proxy_http_version 1.1;' \
    '        proxy_set_header Host $host;' \
    '        proxy_set_header X-Real-IP $remote_addr;' \
    '        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;' \
    '        proxy_set_header X-Forwarded-Proto $scheme;' \
    '        proxy_set_header X-Request-ID $http_x_request_id;' \
    '        proxy_read_timeout 300s;' \
    '        proxy_send_timeout 300s;' \
    '    }' \
    '' \
    '    location /admin/ {' \
    '        proxy_pass $backend_upstream;' \
    '        proxy_set_header Host $host;' \
    '        proxy_set_header X-Request-ID $http_x_request_id;' \
    '    }' \
    '' \
    '    # SPA：刷新子路由不 404' \
    '    location / { try_files $uri $uri/ /index.html; }' \
    '}' \
    > /etc/nginx/templates/default.conf.template

COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1
