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
