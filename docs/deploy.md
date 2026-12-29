# 生产部署（docker compose）

概念图纸「生产化缺口 17」的落地：四个服务各自镜像化（多阶段构建、非 root 运行）、
compose 编排依赖与健康检查、结构化日志带 `request_id` 打通前后端排查。
K8s / TLS / 备份**未做**，边界见 §8。

## 1. 一键启动

```sh
cd /Users/mac/projects/platform
cp .env.example .env          # 至少改 DJANGO_SECRET_KEY、POSTGRES_PASSWORD、RUNNER_TOKEN
docker compose up -d --build  # 首次会构建四个镜像（backend 约 3~5 分钟，runner 要装 Chromium）
docker compose ps             # 等 health 全部 healthy
```

| 入口 | 地址 | 说明 |
| --- | --- | --- |
| 前端 | http://127.0.0.1:5173 | nginx 静态页 + `/api`、`/admin` 反代 `backend:8000` |
| Django 后端 | http://127.0.0.1:8000 | gunicorn，健康检查 `/api/health/` |
| TS 后端（NestJS） | http://127.0.0.1:8002 | 健康检查 `/api/health/` |
| 执行服务（runner） | http://127.0.0.1:8931 | `/health`、`/jobs`；token 走 `RUNNER_TOKEN` |
| postgres / redis / rabbitmq | 仅容器网络内 | 未映射宿主端口，需要本机直连时自行加 `ports:` |

端口都可用环境变量改：`BACKEND_PORT` / `FRONTEND_PORT` / `API_PORT` / `RUNNER_PORT`。

冒烟验证（每条都应在容器里返回 200）：

```sh
curl -fsS http://127.0.0.1:8000/api/health/      # {"status":"ok","database":true}
curl -fsS http://127.0.0.1:5173/healthz         # ok
curl -fsS http://127.0.0.1:5173/api/health/     # 经 nginx 反代到 backend
curl -fsS http://127.0.0.1:8002/api/health/     # 经端口桥到 api
curl -fsS http://127.0.0.1:8931/health          # runner + playwright 版本
curl -sS -D - -o /dev/null http://127.0.0.1:8000/api/health/ | grep -i x-request-id  # 中间件回写的 id
```

日常操作：

```sh
docker compose logs -f backend          # 跟日志（结构化 JSON 一行一条）
docker compose restart backend          # 改完 env 重启某服务
docker compose up -d --build backend    # 只重建后端
docker compose down                     # 停容器，保留数据卷
docker compose down -v                  # 连数据卷一起删（会丢库，慎用）
```

## 2. 环境变量

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | `dev-only-change-me` | Django 密钥，**上线必须换**；也用于凭据加密派生 |
| `DJANGO_DEBUG` | `false` | 生产保持 false |
| `DB_ENGINE` | `postgres` | `postgres` / `mysql` / `sqlite`；sqlite 时库文件在 `backend_data` 卷 `/data/db.sqlite3` |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `platform` / `platform` / `platform` | 后端与 api 共用同一个库实例（schema 不同：Django 自管表，Prisma 自管表） |
| `BACKEND_PORT` / `FRONTEND_PORT` / `API_PORT` / `RUNNER_PORT` | `8000` / `5173` / `8002` / `8931` | 宿主机映射端口 |
| `BACKEND_UPSTREAM` | `backend:8000` | 前端 nginx 反代目标（换后端容器名/端口时改） |
| `GUNICORN_WORKERS` | `3` | gunicorn worker 数，按 CPU 核数调（约 2×核数+1） |
| `PLATFORM_LOG_JSON` | `1` | 1=单行 JSON 日志；0=文本（本地开发观感） |
| `PLATFORM_LOG_LEVEL` | `INFO` | 根 logger 级别 |
| `PLATFORM_AUTH_REQUIRED` | `1` | 0=关闭 Bearer 校验（仅内网调试） |
| `PLATFORM_AUTOFIX` | `1` | 用例失败自动修复开关 |
| `RUNNER_TOKEN` | 空 | runner 的 Bearer token；同时作为 backend/api 的 `EXECUTOR_TS_TOKEN`。内网也建议设 |
| `MAGPIE_API_BASE` / `MAGPIE_API_KEY` / `MAGPIE_MODEL` | 空 | 大模型（不配则 AI 功能明确报未配置） |
| `RABBITMQ_USER` / `RABBITMQ_PASSWORD` | `platform` / `platform` | broker 账号，`RABBITMQ_URL` 由 compose 拼给后端 |
| `REDIS_URL` | `redis://redis:6379/0` | 缓存 |
| `PLATFORM_TAG` | `local` | 镜像 tag（发布到 registry 时用版本号） |

注意：容器内不再读仓库根 `.env`（`.dockerignore` 已排除，避免密钥进镜像），
**所有配置必须经 compose 环境变量传入**。

## 3. 初始化

后端镜像启动时自动执行 `python manage.py migrate --noinput`（单副本够用）。首次还要建管理员：

```sh
docker compose exec backend python manage.py createsuperuser
# 或非交互：
docker compose exec backend python manage.py shell -c \
  "from django.contrib.auth import get_user_model; U=get_user_model(); \
   U.objects.create_superuser('admin', 'admin@example.com', '改成强密码')"
```

TS 后端（api）启动时：`prisma/migrations/` 存在就跑 `prisma migrate deploy`（可追溯），
不存在才退回 `prisma db push --skip-generate`。改 schema 后的标准流程：

```sh
cd api && npx prisma migrate dev --name 你的变更名   # 生成 migration 并提交到仓库
docker compose up -d --build api                     # 容器启动时 migrate deploy 应用它
docker compose exec api npx prisma generate          # 需要重新生成 Client 时
```

数据迁移/备份前的库导出见 §5 卷位置；Django 侧还有 `manage.py backup`（见 docs/production-hardening.md）。

**nginx 上游解析**：模板里用 `set $backend_upstream http://${BACKEND_UPSTREAM};` + `resolver 127.0.0.11`
（Docker 内置 DNS）。好处是后端容器重建换了 IP 能自动跟上，且 nginx 启动不因为上游容器还没起来就退出
（静态 `proxy_pass http://backend:8000` 会在启动期解析 DNS，解析不到直接 1 号退出）。
代价是请求期才解析：后端没起时访问 `/api/*` 得到 502，而不是容器起不来。

**多副本提醒**：backend 扩到 `--scale backend>1` 时，把 migrate 从启动命令里拿出来，
单独跑一次性容器 `docker compose run --rm backend python manage.py migrate`，
命令末尾的 `exec gunicorn ...` 之外的部分可用 `entrypoint` 覆盖。

### 本地 Vite 开发代理
`today` 分支默认使用 Django。前端每次请求读取仓库根目录的 `.backend-port`，由 `sh start-dev.sh` 写入；忽略旧分支遗留的 `.api-port`，不向旧后端回退或重放写请求。后端不可达时返回可操作的 HTTP 502 JSON 提示。确有旧 Go 开发环境时，显式使用 `PLATFORM_DEV_BACKEND=go npm run dev`，或通过 `PLATFORM_DEV_API_PORT` 指定本机端口。生产 nginx 配置不受此更改影响。

## 4. 健康检查

| 服务 | 检查方式 | 依赖它的人 |
| --- | --- | --- |
| postgres | `pg_isready` | backend、api |
| redis | `redis-cli ping` | backend |
| rabbitmq | `rabbitmq-diagnostics -q ping` | backend |
| backend | `curl /api/health/`（内部查 `SELECT 1`，返回 `{status,database}`） | frontend、api |
| frontend | `wget /healthz`（nginx 直接 200） | — |
| api | `fetch /api/health/`（Prisma `SELECT 1`） | — |
| runner | `fetch /health`（返回 playwright 版本） | — |

`depends_on.condition: service_healthy` 只保证**启动顺序**，不做重启联动：
backend 挂了 frontend 的 nginx 会返回 502，容器本身仍 healthy。查看谁不健康：

```sh
docker compose ps
docker inspect --format '{{json .State.Health}}' $(docker compose ps -q backend)
```

## 5. 数据卷

| 卷 | 挂载点 | 内容 |
| --- | --- | --- |
| `pg_data` | postgres `/var/lib/postgresql/data` | 主数据库 |
| `redis_data` | redis `/data` | AOF 持久化 |
| `rabbitmq_data` | rabbitmq `/var/lib/rabbitmq` | 队列/用户定义 |
| `backend_media` | backend `/app/media` | 用例证据、截图、trace |
| `backend_data` | backend `/data` | 仅 SQLite 形态的库文件 |
| `runner_work` | runner `/app/work` | 每次执行的用例文件、`results.json`、trace |

备份 = `docker run --rm -v platform_pg_data:/data -v $PWD:/backup alpine tar czf /backup/pgdata.tgz -C /data .`
（**冷备**：先 `docker compose stop postgres`；热备用 `pg_dump`）。恢复时先 `down` 再解包。
迁移到新机器：`docker save` 四个镜像 + 上述卷打包即可，无外部依赖。

## 6. 日志

结构化日志由 `backend/apps/core/logging.py` + `apps/core/middleware.py` 实现：

- `PLATFORM_LOG_JSON=1` 时每条日志是**单行 JSON**：

  ```json
  {"ts":"2026-11-20T21:13:46.373Z","level":"INFO","logger":"platform.projects.views","message":"查询项目列表","request_id":"trace-2026","project_id":7}
  ```

  字段：`ts`（ISO8601 UTC）/ `level` / `logger` / `message` / `request_id`（有上下文才出现）/
  `exc_info`（异常时的整段 traceback）/ 业务 `extra` 字段。默认文本格式，本地 `manage.py runserver` 观感不变。
- `RequestIdMiddleware` 在 MIDDLEWARE 最外层：透传合法 `X-Request-ID`（nginx 已把 `$http_x_request_id`
  转发进来），缺失或不合法则生成 32 位 uuid4，回写同名响应头。同一次请求的所有日志共用该 id。
- 敏感值不落盘：`password` / `token` / `secret` / `api_key` / `authorization` / `cookie` / `dsn`
  等键的值整值打成 `***`，message 里 `password=xxx` 也打码。

采集：

```sh
docker compose logs -f --no-log-prefix backend | jq -c '{ts,level,request_id,message}'
docker compose logs backend | jq -c 'select(.level=="ERROR")'
```

看某一次请求的全链路（拿着前端报错响应头里的 `X-Request-ID`）：

```sh
docker compose logs backend api runner | grep '"request_id":"<id>"'
```

接日志平台：compose 已给所有服务配 `json-file` 驱动 + 20 MiB × 5 轮转（`docker-compose.yml` 顶部
`x-logging`）。要集中化时把该 anchor 换成 `driver: loki`（需装 Loki 插件）或改用
`fluentd`/`awslogs`，文件不用改结构。日志已按行输出，Loki/ELK 侧只需 `| json` 解析。

三个服务的访问日志也都是 JSON（同一套 `logger`/`status`/`request_id` 字段，方便按请求串起来）：

- backend：`gunicorn.conf.py` 里 `access_log_format` 是 JSON（`logger=gunicorn.access`），
  `request_id` 取自入站 `X-Request-ID` 头；没有该头时是 `"-"`（应用内生成的 id 只在应用日志里，
  从响应头 `X-Request-ID` 拿即可）。
- frontend：nginx `log_format platform_json escape=json`（`logger=nginx.access`），在 server 级
  覆盖了默认 access_log，所以每个请求只有一行 JSON，不会多一行 main 文本格式。
- **预期例外**：容器启动时的 entrypoint 横幅、`manage.py migrate` 输出、gunicorn 启动与
  worker 错误日志仍是文本行（一次性/异常路径），采集侧可忽略非 JSON 行。

## 7. 本地开发 vs 生产形态

| | 本地开发 | 生产形态 |
| --- | --- | --- |
| 起服务 | `sh start-dev.sh` + `sh start-runner.sh` | `docker compose up -d` |
| 后端 | `manage.py runserver`（自动重载） | gunicorn 多 worker，`DJANGO_DEBUG=false` |
| 前端 | vite dev server（HMR） | nginx 静态产物 + 反代 |
| 数据库 | SQLite（WAL） | postgres 16（可切 mysql/sqlite） |
| 日志 | 文本 | 单行 JSON（`PLATFORM_LOG_JSON=1`） |

本地仍按原方式跑；本文件的镜像只吃 `backend` / `frontend` / `api` / `runner` 四个目录，
不改变 `start-*.sh` 的行为。

## 8. 未做 / 已知限制

1. **没有 K8s / Helm**：只有单机 compose。扩缩容、滚动更新、探针分级、PodDisruptionBudget 都没做；
   上 K8s 时需把 compose 里的 env 与卷转成 ConfigMap/Secret/PVC，并补 `readinessProbe` 与 Ingress。
2. **没有 TLS**：nginx 只监听 80，明文 HTTP。生产必须在前置一层终结 TLS（公司网关 / Caddy /
   Traefik / 云 LB），并把 `SECURE_PROXY_SSL_HEADER`、`CSRF_TRUSTED_ORIGINS` 配好；
   当前 `ALLOWED_HOSTS=["*"]`、无 HSTS，不能直接暴露公网。
3. **没有备份自动化**：§5 是手工命令，没有定时 `pg_dump` + 异地存储 + 恢复演练；
   有 `manage.py backup` 但未进 compose 定时器。
4. **静态文件**：`settings.py` 没有 `STATIC_ROOT`，admin 的 CSS/JS 由 `runserver` 提供；
   gunicorn 下 `/admin/` 能登录但样式缺失。要做就补 `STATIC_ROOT` + `collectstatic` + nginx `location /static/`。
5. **migrate 在启动命令里**：多副本会并发 migrate（Django migrate 有锁，通常安全但会拖慢启动），
   见 §3 的拆分说明。
6. **api 端口桥**：上游 `api/src/main.ts` 固定 `listen(port, '127.0.0.1')`，容器发布端口打不进 loopback，
   故 `api/Dockerfile` 用标准库 `net` 在 `0.0.0.0:8002` → `127.0.0.1:8003` 做了一层 TCP 桥。
   上游支持 `API_HOST` 后应删掉桥与对应 env（`API_PUBLISH_PORT`）。
7. **镜像未做漏洞扫描 / 未签名**；基础镜像也没锁 digest（只用 tag），供应链加固未做。
8. **runner 镜像较大**（含 Chromium 与系统依赖，约 1.5 GB），首次构建慢；生产可考虑把浏览器层预构建并推到 registry。
