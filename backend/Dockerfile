# 后端镜像（Django + gunicorn）。多阶段：builder 编依赖，runtime 只留运行期产物，非 root 运行。
# 构建：docker build -t platform-backend ./backend
FROM python:3.12-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONDONTWRITEBYTECODE=1

# mysqlclient / cryptography / grpcio 的编译期依赖只留在 builder，不进最终镜像
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential pkg-config \
        default-libmysqlclient-dev libpq-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY requirements.txt requirements-prod.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install -r requirements.txt -r requirements-prod.txt

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings \
    PATH="/opt/venv/bin:$PATH" \
    GUNICORN_WORKERS=3 \
    GUNICORN_TIMEOUT=120

# 运行期只装共享库：mysqlclient 链接 libmariadb3；curl 供 healthcheck 与人工排查
RUN apt-get update && apt-get install -y --no-install-recommends \
        libmariadb3 libpq5 curl \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . .

# /data：SQLite 卷（DB_ENGINE=sqlite 时 SQLITE_PATH=/data/db.sqlite3）；/app/media：用例证据等运行期文件
RUN mkdir -p /app/media /app/staticfiles /data && chown -R app:app /app /data

USER app
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/health/ >/dev/null || exit 1

# gunicorn 配置：worker 数/超时走 env；access log 也用 JSON（与 apps/core/logging.py 同构），
# 这样容器 stdout 每一行都是可解析 JSON，Loki/ELK 侧 `| json` 即可，不会混进文本行。
RUN printf '%s\n' \
    'import os' \
    'bind = "0.0.0.0:8000"' \
    'workers = int(os.environ.get("GUNICORN_WORKERS", "3"))' \
    'timeout = int(os.environ.get("GUNICORN_TIMEOUT", "120"))' \
    'accesslog = "-"' \
    'errorlog = "-"' \
    'access_log_format = "{\"ts\":\"%(t)s\",\"level\":\"INFO\",\"logger\":\"gunicorn.access\",\"message\":\"%(m)s %(U)s %(s)s\",\"method\":\"%(m)s\",\"path\":\"%(U)s\",\"status\":%(s)s,\"duration_s\":%(L)s,\"request_id\":\"%({x-request-id}i)s\"}"' \
    > /app/gunicorn.conf.py \
    && chown app:app /app/gunicorn.conf.py

# migrate 放启动时（单副本够用）；多副本时把 migrate 拆成独立一次性服务，见 docs/deploy.md
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn -c /app/gunicorn.conf.py config.wsgi:application"]
