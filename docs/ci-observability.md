# 可观测性与 CI 集成

对应「项目创建概念图纸 §2.4 按测试标准执行完整测试」的审计要求（证据可回查、结论可复现），
以及 `未完成任务.md` 的缺口 17（部署与可观测性）、缺口 18（CI/CD 与缺陷系统）。

本文只覆盖**已落地**的部分：进程内 HTTP 指标 + Prometheus 抓取端点 + GitHub Actions 基础流水线。
未做的部分在文末逐条列出，不冒充已完成。

---

## 1. 指标

### 1.1 `http_requests_total{method,status}`（counter）

平台 API 的请求总数，按 HTTP 方法与最终状态码分组。

- 采集点：`apps/core/middleware.py` 的 `MetricsMiddleware`，位于 `MIDDLEWARE` 最外层，
  因此 `TokenAuthMiddleware` 直接返回的 401/403、`ApiErrorMiddleware` 兜底后的 404/500
  同样会被计入——看到的数字和用户实际遇到的响应一致。
- 范围：只统计 `/api/` 前缀的请求；`/admin/`、静态文件、`/healthz` 等不计。
- **不统计 `/api/metrics` 自身**：否则抓取频率一变计数器就跟着变，无法区分真实流量与监控流量。
- 标签只有 `method`（GET/POST/…）和 `status`（200/401/500…），**不含路径**：
  避免 `/api/projects/12` 这类带 ID 的路径成为高基数标签，也避免把项目 ID 暴露给监控系统。

### 1.2 `http_request_duration_seconds`（histogram，按 `{method,status}`）

单请求耗时（秒），标准 histogram：

| 序列 | 含义 |
| --- | --- |
| `http_request_duration_seconds_bucket{…,le="0.05"}` | 耗时 ≤ 50ms 的请求数（累计桶） |
| `http_request_duration_seconds_bucket{…,le="+Inf"}` | 总请求数 |
| `http_request_duration_seconds_sum{…}` | 耗时总和（秒） |
| `http_request_duration_seconds_count{…}` | 观测次数 |

桶边界：`0.005 0.01 0.025 0.05 0.1 0.25 0.5 1 2.5 5 10`（秒），覆盖本地 SQLite 快路径
到慢查询/外部调用的量级。平均耗时 = `sum / count`；P95 用 `histogram_quantile()` 估算。

实现限制（诚实说明）：

- **进程内内存计数**，零第三方依赖（只用 `threading.Lock`）。多 worker/多实例部署时各进程
  各自计数，Prometheus 按 `instance` 抓取，用 `sum by (method,status)` 聚合；
- **进程重启归零**，这是 counter 的正常语义，用 `rate()`/`increase()` 而非绝对值判断；
- 没有分位数精确值（histogram 只有桶，P99 误差受桶宽影响）；
- 没有 trace、没有结构化日志聚合、没有告警规则（见 §5）。

---

## 2. 端点 `/api/metrics`

- 方法：`GET`（`HEAD` 允许；其他方法 405）。
- 响应：`text/plain; version=0.0.4; charset=utf-8`，Prometheus text exposition 格式。
- **无需认证**：`TokenAuthMiddleware.ALLOW_PREFIXES` 放行 `/api/metrics`。理由：Prometheus
  抓取器无法走平台登录流程；而该端点只返回「方法 + 状态码」维度的聚合数字，不含路径、
  项目名、用户、请求体，匿名可读不构成业务数据泄露面。
- 视图不查库、不写库：抓取本身不产生 SQL，也不修改任何计数。

示例输出（两次 `GET /api/health/` 之后）：

```text
# HELP http_requests_total 平台 API 请求总数（按方法与状态码）
# TYPE http_requests_total counter
http_requests_total{method="GET",status="200"} 2
# HELP http_request_duration_seconds 平台 API 请求耗时（秒）
# TYPE http_request_duration_seconds histogram
http_request_duration_seconds_bucket{method="GET",status="200",le="0.005"} 1
http_request_duration_seconds_bucket{method="GET",status="200",le="0.01"} 2
...
http_request_duration_seconds_bucket{method="GET",status="200",le="+Inf"} 2
http_request_duration_seconds_sum{method="GET",status="200"} 0.0132
http_request_duration_seconds_count{method="GET",status="200"} 2
```

本机自测：

```bash
cd backend
DB_ENGINE=sqlite .venv/bin/python manage.py runserver 8000 &
curl -s http://127.0.0.1:8000/api/health/ >/dev/null
curl -s http://127.0.0.1:8000/api/health/ >/dev/null
curl -s http://127.0.0.1:8000/api/metrics
```

---

## 3. Prometheus 抓取配置

`prometheus.yml`：

```yaml
scrape_configs:
  - job_name: platform-api
    metrics_path: /api/metrics
    scheme: http
    scrape_interval: 15s
    scrape_timeout: 5s
    static_configs:
      - targets: ["127.0.0.1:8000"]
        labels:
          env: local
          service: platform
```

生产（多实例 + 反向代理）时把每个实例地址列进 `targets`，或改用服务发现；
反向代理需把 `/api/metrics` 原样转发到后端且**不要**叠加 Basic Auth（否则 Prometheus 需要
`basic_auth` 配置）。

### 常用 PromQL

```promql
# 全平台 QPS（按方法）
sum by (method) (rate(http_requests_total[5m]))

# 错误率（5xx 占比）
sum(rate(http_requests_total{status=~"5.."}[5m]))
  / sum(rate(http_requests_total[5m]))

# P95 耗时
histogram_quantile(0.95,
  sum by (le) (rate(http_request_duration_seconds_bucket[5m])))

# 每个状态码的请求量（最近 1 小时增量）
sum by (status) (increase(http_requests_total[1h]))
```

### 告警规则示例（Alertmanager 未在本仓库配置）

```yaml
groups:
  - name: platform-api
    rules:
      - alert: ApiErrorRateHigh
        expr: |
          sum(rate(http_requests_total{status=~"5.."}[5m]))
            / sum(rate(http_requests_total[5m])) > 0.05
        for: 10m
        labels: { severity: page }
        annotations:
          summary: "API 5xx 比例超过 5%（持续 10 分钟）"
      - alert: ApiLatencyP95High
        expr: |
          histogram_quantile(0.95,
            sum by (le) (rate(http_request_duration_seconds_bucket[5m]))) > 1
        for: 10m
        labels: { severity: warning }
        annotations:
          summary: "API P95 耗时超过 1s（持续 10 分钟）"
```

---

## 4. CI（GitHub Actions）

文件：`.github/workflows/ci.yml`。触发：`push`/`pull_request`（main、master）+ 手动
`workflow_dispatch`；同一分支并发时自动取消旧运行；`permissions: contents: read`。

三个并行 job，任一失败整体失败；`ci-status` 汇总 job 作为 PR 必需检查的唯一入口。

| Job | 步骤 | 说明 |
| --- | --- | --- |
| `backend` | checkout → setup-python 3.12（缓存 pip）→ `pip install -r requirements.txt` → `manage.py check` → `manage.py test tests --noinput` | `DB_ENGINE=sqlite`，跑 `backend/tests` 全量用例；无需外部数据库/设备 |
| `frontend` | checkout → setup-node 22（缓存 npm）→ `npm ci` → `npm run build` | Vite 构建产物验证依赖与语法 |
| `api` | checkout → setup-node 22（缓存 npm）→ `npm ci` → `npx prisma generate` → `npm run build` | `tsc` 编译；Prisma client 必须先生成，否则类型缺失会编译失败 |
| `ci-status` | `needs: [backend, frontend, api]`，`if: always()`，任一结果非 `success` 即失败 | 分支保护只需勾选这一个检查 |

缓存键：`backend/requirements*.txt` 与 `frontend|api/package-lock.json`，lock 文件变动才重新下载。

本机等价命令（与 CI 一致）：

```bash
# backend
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py check
DB_ENGINE=sqlite .venv/bin/python manage.py test tests --noinput
DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_metrics --noinput

# frontend
cd frontend && npm ci && npm run build

# api
cd api && npm ci && npx prisma generate && npm run build
```

YAML 可解析性自检：

```bash
python -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml')); print('ok')"
```

---

## 5. 未做（明确不冒充）

- **CD / 部署**：不出镜像、不推 registry、不滚动发布、不管理 K8s/Compose 清单，
  也不做审批与环境隔离。
- **Jira / 缺陷系统双向同步**：仓库内只有外部提交桩（`/api/defects/<id>/submit-external`），
  没有 Jira 状态回写与冲突处理。
- **CI 触发平台自身测试执行**：流水线只跑代码级单测与构建，不启动 runner、不连真机/模拟器、
  不跑 k6 压测（那需要设备与目标环境）。
- **日志与 trace**：没有结构化日志采集（Loki/ELK）、没有 OpenTelemetry trace、没有
  请求 ID 贯穿。
- **告警接入**：只有 PromQL/规则示例，未部署 Alertmanager、未配置通知渠道。
- **多进程指标聚合**：未引入 Prometheus multiprocess 模式，多 worker 由抓取侧按实例求和。
- **数据库/队列指标**：只有 HTTP 层，没有连接池、慢查询、队列积压指标。

以上每一项落地都需要额外基础设施（K8s、Jira 凭据、设备农场、日志后端），属于缺口 17/18
的后续工作，不在本次改动范围。
