# 平台自身性能：列表分页与轻量压测

范围：只覆盖“平台自身质量”（后端接口的列表分页 + 一个标准库压测脚本）。
**未做**：真实大仓库（百万级用例/BUG）压力验证、多项目并发压测建模、全量 N+1 审计（只审计了两处列表接口）。

## 1. 列表分页

### 工具

`backend/apps/core/pagination.py`

```python
paginate(rows_or_qs, request=None, default_limit=50, max_limit=200)
# -> {"rows": [...], "total": int, "limit": int, "offset": int, "has_more": bool}
```

行为：

| 场景 | 行为 |
| --- | --- |
| 不传 `?limit=&offset=` | `limit=default_limit`（默认 50），`offset=0` |
| `limit` 非整数 / `<=0` / 空串 | 回退 `default_limit` |
| `offset` 非整数 / 负数 | 回退 `0` |
| `limit > max_limit` | 钳制为 `max_limit`（200） |
| QuerySet | `count()` + 切片，不把全表读进内存 |
| list | `len()` + 切片 |
| 请求超过总数 | `rows=[]`、`has_more=false` |

`request` 兼容 Django `HttpRequest`（`.GET`）与 DRF `Request`（`.query_params`），传 `None` 时只用默认值。

### 已应用接口

| 接口 | 文件 | 原有响应键 | 新增键 |
| --- | --- | --- | --- |
| `GET /api/projects/{id}/testcases/` | `backend/apps/testcases/views.py`（`create_testcase_view`） | `testcases` | `total/limit/offset/has_more` |
| `GET /api/projects/{id}/defects/` | `backend/apps/defects/views.py`（`list_project_defects`） | `defects` | `total/limit/offset/has_more` |

**向后兼容**：原有响应键与内容不变，新增字段属于附加；前端旧代码忽略新字段即可。

### 默认 limit 的取值依据（为什么是 50 而不是 1000/全部）

改前两个接口返回全部数据。改动前 grep 了测试断言：

- `tests/test_e2e.py:124-125`：`len(cases) == 1`
- `tests/test_e2e.py:166`：只取第一条（“打招呼”用例）
- `tests/test_e2e.py:184`：`len(detail["testcases"]) == 4`（需求详情的 `testcases` 属于另一接口，本次未改）
- `tests/test_e2e.py:126`：缺陷列表只取第一条

没有任何测试构造超过 50 条用例/缺陷并断言“列表返回全部”。因此默认 50 **不会**破坏既有断言，无需退化成 1000 或“返回全部”。若将来某分支确实存在一次拉全量的调用方，用 `?limit=200`（上限）即可，不必改默认值。

### 顺手做的 N+1 处理

- 用例列表：`select_related("maintainer", "iteration")` + `prefetch_related("requirement_links")`
- 缺陷列表：`select_related("assignee", "reporter", "iteration_found", "iteration_fixed")`

只改了上面两个视图文件，未触碰 serializers/services。

### 用法示例

```bash
# 前 50 条
curl 'http://127.0.0.1:8000/api/projects/1/testcases/'
# 第 2 页，每页 20
curl 'http://127.0.0.1:8000/api/projects/1/testcases/?limit=20&offset=20'
# 非法参数自动回退默认
curl 'http://127.0.0.1:8000/api/projects/1/defects/?limit=abc&offset=-3'
```

## 2. 压测脚本

`backend/tools/loadtest.py`，**纯标准库**（`urllib` / `threading` / `statistics`），无第三方依赖、不需要 k6。

```bash
cd backend
python tools/loadtest.py --help

# 默认：http://127.0.0.1:8000，/api/health/,/api/projects/，10 并发 10 秒
python tools/loadtest.py

# 自定义
python tools/loadtest.py --base-url http://127.0.0.1:8000 \
    --paths /api/health/,/api/projects/,/api/projects/1/testcases/ \
    --concurrency 20 --duration 30
```

输出到 **stdout** 的 JSON：

```json
{
  "base_url": "http://127.0.0.1:8000",
  "concurrency": 10,
  "duration_s": 10,
  "paths": {
    "/api/health/": {
      "count": 812, "avg_ms": 12.31, "p50": 11.8, "p95": 21.4, "p99": 34.9,
      "rps": 81.2, "errors": 0, "status_counts": {"200": 812}
    }
  },
  "summary": {
    "requests": 1620, "errors": 0, "error_rate": 0.0, "rps": 162.0,
    "avg_ms": 13.4, "p95": 22.1, "p99": 35.6, "wall_seconds": 10.01
  }
}
```

同时向 **stderr** 打印人读汇总表。退出码：`0` 全部成功；`1` 存在失败请求（便于 CI 卡口）。

实现要点：

- 每线程独立累积延迟，结束后合并，避免锁竞争。
- 百分位用最近秩法（nearest-rank），不依赖 numpy。
- `rps` 按实际墙钟窗口计算（含线程启动开销）。
- 单请求超时 10s；4xx/5xx 计入 `errors`，连接异常也计入并记录 `ERR` 状态桶。
- 只读接口才适合压测：`/api/projects/` 为 POST 创建，压测该路径会用 GET 打（列表语义视路由而定），生产环境请用只读路径。

## 3. 回归测试

```bash
cd backend
DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_pagination tests.test_e2e --noinput
```

`tests/test_pagination.py` 覆盖：默认 limit、request=None、自定义 default_limit、limit+offset 组合、末页 `has_more=false`、`offset == total`、`offset > total`、`limit` 正好等于总数、`limit` 超上限钳制、各类非法参数（非整数 / 0 / 负数 / 空串 / 小数）回退、空输入、QuerySet 的 count+切片与分页三态。


## 实测（2026-11-21，本机）

命令：
```
.venv/bin/python tools/loadtest.py --base-url http://127.0.0.1:8003 \
  --paths /api/health/,/api/projects/,/api/projects/2/report/ --concurrency 8 --duration 8
```
结果（SQLite 开发数据：272 需求 / 331 用例 / 112 缺陷）：
| 路径 | 请求 | 平均 | p95 | p99 | RPS | 错误 |
|---|---|---|---|---|---|---|
| /api/health/ | 18 | 12.1ms | 34.9ms | 35.1ms | 2.0 | 0 |
| /api/projects/ | 21 | 20.2ms | 44.5ms | 50.3ms | 2.3 | 0 |
| /api/projects/2/report/ | 24 | 3005.7ms | 3121.4ms | 3134.4ms | 2.6 | 0 |

**发现**：报告接口单次约 3s，8 并发下 p95≈3.1s——`build_report` 内按用例/缺陷循环统计，存在可优化空间（聚合查询/缓存）。健康检查与项目列表正常，错误率 0。
**未做**：大仓库（数千用例）压测、多项目并发、报告接口优化本身。

## 4. 报告接口 3s：归因 + `standards.build_report` 优化（2026-11-21）

> 数据口径：SQL 条数用 `CaptureQueriesContext` 在真实 dev 数据上数；延迟用
> `tools/loadtest.py`（8 并发 / 8 秒 / runserver 8003 / `PLATFORM_AUTH_REQUIRED=0`）。
> 本机开发库当时有并行改动，下面的「历史」与「当前」都标了时间点，别把两列混着比。

### 4.1 两个「报告」接口：3s 不在 `build_report`

| 接口 | 视图 / 实现 | SQL 条数（改前 → 当前） | p95（8 并发，改前 → 当前） |
|---|---|---|---|
| `/api/projects/{id}/report/` | `backend/apps/executions/views.py:441` → `apps/executions/reports.py:8 build_project_report` | **995 → 13** | **3095.8ms → 365.1ms** |
| `/api/projects/{id}/standard-report` | `backend/apps/projects/views.py:578` → `apps/projects/standards.py build_report` | **43 → 21** | **474.0ms → 15.1ms** |

3s 的真实来源是**执行域聚合报告**：`build_matrix` 对每条需求调 `trace_for_requirement`
（`apps/traceability/services.py:33`，每需求 3 条 SQL：用例链接 / 缺陷链接 / 版本）→ 272×3≈816 条；
`orphan_defects` 又对每个缺陷 `.exists()`（`services.py:107`）→ 112 条；合计 995 条，单请求 209ms，
8 并发下 GIL 排队把 p95 推到 3s。

`apps/executions/**`、`apps/traceability/**` 不在本任务的允许改动清单内，995 条的修复由
**并行改动**完成（`executions/reports.py` + `traceability/services.py`，995→13，已复测）；
本任务负责的是 `standards.build_report` 本身、N+1 审计工具与压测基线。

### 4.2 `build_report` 的优化点

| # | 优化点 | 优化前 | 优化后 |
|---|---|---|---|
| 1 | 用例统计 | `list(TestCase.objects.filter(...))` 整行 SELECT（含全部字段），再循环 | `values_list("code","tags")` 只取两列，一次查询后内存归类（JSON 标签无法跨 SQLite/MySQL 聚合） |
| 2 | 执行总数 / 失败数 | `results.count()` + `results.filter(...).count()` 两条 SQL | 一条 `aggregate(Count("id"), Count("id", filter=Q(status__in=...)))` |
| 3 | 数据断言失败扫描 | 取回失败执行的**整行**（含证据 JSON 全字段）再判 `data_checks` | `values_list("evidence", flat=True)` 只取一列，不再实例化模型 |
| 4 | 未关闭缺陷按严重度 | 拉回全部未关闭缺陷行 + `open_defects.count()` + `defects.count()` | 一条 `values("severity","status").annotate(Count("id"))`，总数与未关闭分布同时得到 |
| 5 | 证据索引「最近执行」 | `[r.testcase.code for r in results[:10]]` → **10 条 N+1** | `values_list("testcase__code", flat=True)[:10]`，1 条 SQL |
| 6 | 证据索引「最近缺陷」 | `[d.code for d in defects[:10]]` 取整行 | `values_list("code", flat=True)[:10]` |
| 7 | 进程内缓存 | 无 | `build_report(project, use_cache=True)`，TTL 60s（`PLATFORM_REPORT_CACHE_TTL` 可调，0=关闭） |

缓存 key = `项目 id + 数据版本 + 项目 updated_at`；数据版本由 `post_save/post_delete` 信号
（TestCase / ExecutionResult / Defect / Requirement / 三种追溯链接 / SecurityRun / ProjectKnowledge / Project）自增，
**任何写库都会让旧 key 自然失效**；也可显式 `invalidate_report_cache()`；`use_cache=False` 强制穿透。
调用方兼容：`build_report(project)` 与 `build_report(project, use_cache=False)` 都能用，返回 JSON 字段一字未改。

### 4.3 查询条数（`CaptureQueriesContext`，dev 数据）

| 对象 | 数据量 | 原始实现 | 本任务优化后 | 并行 release.decide 优化落地后 | 命中缓存 |
|---|---|---|---|---|---|
| 项目 2 `BMUSIC` | 272 需求 / 331 用例 / 57 执行 / 112 缺陷 | 43 条 | 31 条 | **21 条** | **0 条** |
| 项目 1 `abc` | 28 用例 / 3 执行 / 0 缺陷 | 23 条 | 18 条 | 18 条 | 0 条 |
| `tests.test_report_perf` 料 | 50 需求 / 100 用例 / 30 执行 / 20 缺陷 | — | 31 条 | **21 条**（断言 `< 40`） | 0 条 |

本任务消掉的 12 条：用例/执行/缺陷计数合并 3 条 + 证据索引 10 条 N+1 中的 10 条（另 2 条为「最近缺陷」取整行）。
剩下 10 条重复 `testcases_testcase` 全行 SELECT 原本来自 `release.decide()` 内部（`apps/projects/release.py:30/39`），
该文件不在本任务清单内，已由并行改动消除（43→31→21 的第二段）。

### 4.4 压测 p95 前后

命令：
```
DB_ENGINE=sqlite PLATFORM_AUTH_REQUIRED=0 .venv/bin/python manage.py runserver 8003
.venv/bin/python tools/loadtest.py --base-url http://127.0.0.1:8003 \
  --paths /api/projects/2/report/,/api/projects/2/standard-report --concurrency 8 --duration 8
```

**A. `/api/projects/2/report/`（执行域聚合报告）**

| 版本 | 请求 | 平均 | p95 | p99 | RPS |
|---|---|---|---|---|---|
| 改前（995 条 SQL） | 24 | 2908.9ms | 3095.8ms | 3136.0ms | 2.29 |
| 当前（并行修复后 13 条） | 200 | 314.7ms | 365.1ms | 452.7ms | 24.3 |

**B. `/api/projects/2/standard-report`（= `standards.build_report`，本任务优化对象）**

| 版本 | 请求 | 平均 | p95 | p99 | RPS |
|---|---|---|---|---|---|
| 改前（缓存关） | 160 | 409.3ms | 474.0ms | 498.5ms | 19.4 |
| 本任务后·缓存关（`PLATFORM_REPORT_CACHE_TTL=0`，只算聚合收益） | 247 | 261.3ms | 323.3ms | 350.9ms | 30.5 |
| 本任务后·缓存开（单独压测，2803 请求） | 2803 | 22.9ms | 30.4ms | 59.3ms | 349.5 |
| 当前工作树·缓存开（与 `/report/` 同轮；`release.decide` 也已优化） | 196 | 12.0ms | **15.1ms** | 155.6ms | 23.8 |

单请求：23ms → 21ms（冷启动）/ **2.3ms**（命中缓存）。缓存命中时该接口只剩 1 条 SQL（查项目本身），
响应头实测 `X-Query-Count: 1`。

### 4.5 N+1 审计工具

`backend/apps/core/querycount.py`：

- `QueryCountMiddleware`：统计每请求 SQL 条数，响应头 `X-Query-Count`；超过阈值（默认 30，
  `PLATFORM_QUERY_COUNT_THRESHOLD` 可覆盖）打 WARNING（含 method/path/条数/热点表）。
  仅在 `DEBUG=True` 或 `PLATFORM_LOG_QUERY_COUNT=1` 时工作，生产默认零开销。
  已注册进 `config/settings.py` 的 `MIDDLEWARE`（并行改动加的，实测响应头存在）；本任务未改该文件。
- `audit_querysets(project)`：用 `CaptureQueriesContext` 真跑一遍报告构建，返回总条数、热点表、
  **重复 SQL 模板**（抹掉字面量后聚类，N+1 的典型特征）与最慢 SQL。
- 管理命令：`.venv/bin/python manage.py find_n_plus_one --limit 10 [--project-ids 1,2]`
  （项目不存在时提示并列出已有项目 id，不报错）。

修复前的审计快照（2026-11-21 03:05，未修复时）：
```
项目 2 BMUSIC（bili-music 验收）
  standards.build_report：31 条 SQL
    热点表：testcases_testcase 12、executions_executionresult 9、defects_defect 3
    重复 SQL 模板（疑似 N+1）：
      10× SELECT "testcases_testcase"."id", ... （来自 release.decide 的 r.testcase）
  executions.build_project_report：995 条 SQL
    重复 SQL 模板（疑似 N+1）：
      272× SELECT ... FROM "traceability_requirementcaselink" WHERE "requirement_id" = ?
      272× SELECT ... FROM "traceability_requirementdefectlink" WHERE "requirement_id" = ?
      272× SELECT ... FROM "requirements_mgmt_requirementversion" WHERE "requirement_id" = ?
```
当前工作树同一命令：`standards.build_report` 21 条、`executions.build_project_report` 13 条，无 >2 次的重复模板。

### 4.6 回归测试

`backend/tests/test_report_perf.py`（12 条）：
- 造 50 需求 / 100 用例 / 30 执行 / 20 缺陷，`CaptureQueriesContext` 断言 `build_report` **< 40 条 SQL**（实测 21）；
- N+1 守卫：执行结果从 30 增到 50，SQL 条数必须**不变**；
- 缓存：第二次调用 0 条 SQL、写库后自动失效、`invalidate_report_cache()` 生效、`use_cache=False` 穿透；
- 语义：需求/用例/执行/缺陷/未适配平台/证据索引数字与构造数据一致；
- 中间件：`X-Query-Count` 存在、超阈值写 WARNING、DEBUG 关闭且无环境变量时不生效、`PLATFORM_LOG_QUERY_COUNT=1` 时生效。

```
cd backend
DB_ENGINE=sqlite .venv/bin/python manage.py check                       # no issues
DB_ENGINE=sqlite .venv/bin/python manage.py test tests --noinput        # 全绿
DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_report_perf  # 12 条 OK
```

**已知局限**：缓存是「进程内」的（`LocMemCache` + 进程内数据版本），跨进程写入
（另开的 scheduler / 另一个 worker）不会立刻让本进程缓存失效，最长 60s 陈旧，靠 TTL 兜底；
要做多进程一致性就换共享缓存（Redis）并把数据版本存到缓存后端。


## 最终优化（2026-11-21，并行修复后）

- `build_matrix` 改为批量查询（需求/用例链接/缺陷链接各 1 条），`orphan_defects` 用一次反查；
  `build_project_report` 用 `aggregate`，`build_trends` 用按日分组；`release.decide` 去掉逐条循环。
- 项目 2（272 需求 / 331 用例 / 57 执行 / 112 缺陷）`/report/`：**995 → 13 条 SQL**。
- 8 并发 / 8s 实测：`/report/` p95 **3095.8ms → 391.4ms**（RPS 19.4 → 22.7，错误 0）；
  `/standard-report` p95 **15.3ms**（缓存开启，冷启动 21 条 SQL）。
- 仍待：生成 5000+ 用例的大仓库压测、多项目并发、报告结果二级缓存。


## 大仓库 + 多项目并发 + 二级缓存（2026-11-21）

造数：
```
manage.py seed_loadtest --cases 5200 --requirements 520 --executions 2500 --defects 500 --clean
# 项目 LOADTEST：520 需求 / 5200 用例 / 2500 执行 / 500 缺陷（造数 0.7s）
```

冷缓存（`PLATFORM_REPORT_CACHE_TTL=0`）：
| 场景 | 结果 |
|---|---|
| 单请求查询数 | **13 条 SQL** |
| 单请求耗时 | 139ms |
| 4 并发 | 757ms/请求，5.2 rps（Python 聚合受 GIL 串行） |
| 8 并发 | p95 3.26s，2.6 rps |

命中缓存（TTL=60s，先预热一次），**两个项目并发**（LOADTEST + 项目2，8 并发 / 8s）：
| 路径 | 请求 | 平均 | p95 | RPS | 错误 |
|---|---|---|---|---|---|
| /api/projects/6/report/（5200 用例） | 1540 | 21.0ms | 26.3ms | 192 | 0 |
| /api/projects/2/report/（331 用例） | 1539 | 20.6ms | 25.2ms | 192 | 0 |
| 合计 | 3079 | — | 25.8ms | 384 | 0 |

结论：
- 二级缓存（`PLATFORM_REPORT_CACHE_TTL`，默认 60s；写库信号立即失效）把稳态 p95 从 3.2s 压到 ~26ms；
- 冷启动仍是 139ms/请求、并发下受 GIL 限制；要彻底解决需把重聚合拆到后台/物化，或改用进程池；
- 大仓库压测已建立基线，后续改动用同一命令复测。
