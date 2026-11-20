# 效果度量基准（归因准确率 + 历史 BUG 复现）

回答两个问题：

1. **平台的失败归因准不准？** —— 归因基准：人工标签 vs 平台归因，算准确率/误报率/漏报率。
2. **已经修过的 BUG，现在还能不能复现？** —— 复现基准：把历史 BUG 的复现步骤固化成 HTTP 步骤序列，逐条真打。

两条基准都**只做度量**：不打分、不补数、失败不自动建 BUG。样本不足时明确返回“样本不足”。

| 项 | 位置 |
| --- | --- |
| 实现 | `backend/apps/projects/benchmarks.py` |
| 模型 | `backend/apps/projects/models.py`：`BenchmarkRun`、`ReproductionCase` |
| 接口 | `backend/config/urls.py` 4 条 `benchmarks` / `reproductions` 路由 |
| 前端 | `frontend/src/views/Benchmark.vue`，路由 `/benchmark/:projectId`，导航「质量结论 → 度量基准」 |
| 测试 | `backend/tests/test_benchmarks_extra.py` |
| 迁移 | `0019_reproductioncase_benchmarkrun`（建表）+ `0020_seed_bmusic_reproduction_cases`（种子） |

---

## 1. 归因准确率基准

### 数据与口径

标签由人工给（`expected_category`），预测取 `ExecutionResult.attribution["category"]`
（执行计划落库时由 `executions/attribution.py` 规则/AI 归因写入）。

类别集合固定 5 类：`product` / `data` / `environment` / `contract` / `flaky`。
平台给出 `unknown`、`device` 等其他取值时记为 `other`：**算错，但不算“判 product”**
（否则会把“没判断”算成“误判成产品缺陷”，指标失真）。

| 指标 | 公式 | 分母为 0 时 |
| --- | --- | --- |
| accuracy 准确率 | 归因与标签一致的样本 / 有标签且有归因的样本 | — |
| false_positive_rate 误报率 | 标签非 product 但判 product 的样本 / **机器判 product 的总数** | `null` |
| false_negative_rate 漏报率 | 标签是 product 但机器未判 product 的样本 / **标签为 product 的总数** | `null` |

`product` 为正类：误报 = 把不是产品缺陷的判成产品缺陷（噪音进缺陷库）；
漏报 = 真产品缺陷被判成环境/数据/契约（真问题被放过）。两者分母不同，不能互相推算。

被跳过的标签单独计数，不参与任何分母：`invalid_labels`（不是对象）、
`invalid_category`（类别不在 5 类内）、`unknown_execution`（执行结果不存在或不属于该项目）、
`no_attribution`（该执行结果还没有归因）。

### 样本门槛

`MIN_SAMPLES = 5`（接口可传 `min_samples` 覆盖）。有效样本低于门槛时返回
`{"status": "insufficient", "samples": n, ...}`，**不落 BenchmarkRun**，所有指标为 `null`。
理由：2 条样本算出的“准确率 50%”比没有数字更误导。

### 接口

`POST /api/projects/<id>/benchmarks/attribution`

```json
{"labels": [{"execution_id": 12, "expected_category": "product"}], "min_samples": 5}
```

返回 200：`{"status": "ok" | "insufficient", "total", "correct", "accuracy",
"false_positive", "false_negative", "false_positive_rate", "false_negative_rate",
"confusion", "definition", "benchmark_id"?}`。
`labels` 缺失/为空/非数组 → 400。

## 2. 历史 BUG 复现基准

### 用例结构

`ReproductionCase.steps = [{method, path, body, expect_status, expect_json_path}]`

- `path` 必须是相对路径（单个 `/` 开头），禁止整站 URL —— 防止绕过白名单；
- `expect_status` 必须 100–599；
- `expect_json_path` 支持 `a.b.c`（要求路径存在）与 `a.b.c==期望值`（要求值相等）；
- 单条用例最多 20 步（`MAX_STEPS`）。

### 运行

`POST /api/reproductions/<id>/run`，body 可带 `{"base_url": "http://127.0.0.1:8840"}`（也可用用例上的 base_url）。

1. 白名单校验复用 `security_scan.host_allowed`（项目 `allowed_hosts` 或本机/内网）——不通过返回 **403**，不落度量；
2. 逐步发真实 HTTP（10s 超时），记录实际状态码、`duration_ms`、响应摘要（前 300 字符）、错误原因；
3. 全部步骤满足才 `passed`，否则 `failed`；结果写回 `case.status` 与 `case.last_result`；
4. 落一条 `BenchmarkRun(kind="reproduction")`：`total=步骤数`、`correct=满足步骤数`、`false_negative=失败步骤数`。

**不会创建 Defect。** 复现失败多半说明回归，但也可能是环境没起/被测服务没跑；
让复现基准自动建单会把缺陷库灌满噪音，是否建单交给人。

### 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/projects/<id>/reproductions` | 列表 + `needs_manual_steps`/`hint` |
| POST | `/api/projects/<id>/reproductions` | 创建；body 带 `{"seed_from_defects": true}` 时从历史缺陷派生 |
| POST | `/api/reproductions/<id>/run` | 运行（403 白名单外） |
| GET | `/api/projects/<id>/benchmarks` | BenchmarkRun 列表 + 最新归因摘要 |

### 从历史缺陷派生（不编造）

`derive_cases_from_defects()` 只采信缺陷描述里**已经写明**的信息：

- `curl -X <METHOD> <URL>` → 方法与路径，期望状态码取描述里的 `expected 405`；
- 用例源码片段 `BASE_URL + "/api/search", { method: "GET" }` → 路径与方法，
  期望状态码取 `Expected: 200`；
- **路径必须命中该项目的 `DiscoveredApi`**，否则整条跳过；
- 拿不到明确路径或期望状态码的缺陷不生成用例。

当前 bili-music 项目（key=`BMUSIC`）由迁移 `0020` 派生 3 条（全部命中真实存在的接口）：

| 用例 | 方法&路径 | 期望 | 来源 |
| --- | --- | --- | --- |
| BUG-108 | `TRACE /api/lyric` | 405 | 缺陷描述：不支持的方法返回 500，应 405 |
| BUG-109 | `GET /api/search` | 200 | 缺陷描述：期望 200 实际 400 |
| BUG-112 | `GET /api/candidates` | 200 | 缺陷描述：期望 200 实际 400 |

其余缺陷（安全扫描文件行号、性能阈值）没有可提取的接口步骤，不会生成用例；
前端在这种情况下显示「需人工补充复现步骤」。

## 3. 前端

`/benchmark/:projectId`（导航「质量结论 → 度量基准」）：

- 归因基准卡片：样本不足 / 准确率 / 误报率 / 漏报率 + 混淆矩阵；可粘贴标签 JSON 直接导入计算；
- 复现用例列表：展开看步骤定义与上次运行结果，行内填 base_url 点「运行」；
- 无步骤时提示「需人工补充复现步骤」；
- 基准运行记录表：每次计算/运行一条快照（谁都没法事后改数字）。

## 4. 验收

```bash
cd backend
DB_ENGINE=sqlite .venv/bin/python manage.py makemigrations projects   # 无变更
DB_ENGINE=sqlite .venv/bin/python manage.py migrate projects
DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_benchmarks_extra --noinput
cd ../frontend && npx vite build
```

测试覆盖：标签计算（含误报/漏报/other 归因/无归因跳过）、样本不足不造假、
复现运行（本机真实 HTTP 服务）、失败不建缺陷、白名单 403、创建校验 400、
派生只认真实路径且幂等、迁移建表。

## 5. 已知边界

- 归因基准只衡量“规则/AI 归因与人工标签的一致度”，不含人工复核耗时；
- 复现基准度量的是“当前服务是否还符合历史期望”，不是“BUG 是否被修复”的因果证明；
- `expect_json_path` 只做存在性/等值校验，不做 schema 全量比对（那是契约层的活）；
- 复现请求会真实打到被测服务，只对白名单目标开放，且不发送破坏性载荷。
