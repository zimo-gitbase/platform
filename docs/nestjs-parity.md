# NestJS ↔ Django 接口对齐（parity）说明

> 迁移路线：绞杀者模式。Django 仍在提供全部接口；NestJS 按域逐步原生接管，
> 未接管的先经 `src/parity/` 反向代理。本文件只记「哪些已原生、哪些仍代理、差在哪、下一步」。
>
> 最近更新：insights 域（效果基准 / 测试计划 / 过程审计）原生移植。

## 1. 原生 vs 仍代理清单

| 路由 | 状态 | NestJS 实现 | Django 对应 |
|---|---|---|---|
| `GET /api/projects/:id/effectiveness` | **原生** | `src/insights/`（`effectiveness`） | `apps/projects/benchmark.py::historical_defect_recall` |
| `GET /api/projects/:id/test-plan` | **原生** | `src/insights/`（`test-plan`） | `apps/projects/standards.py::build_test_plan` |
| `GET /api/projects/:id/process-audit` | **原生** | `src/insights/`（`process-audit`） | `apps/projects/standards.py::process_audit` |
| `GET /api/projects/:id/capability-audit` | **仍代理** | `src/parity/parity.controller.ts` | `apps/projects/audit.py::audit` |
| `GET|POST /api/projects/:id/test-levels` | 仍代理 | `src/parity/` | `apps/projects/views.py::test_levels_view` |
| 其余 `assertions/generate`、`exploratory/*`、`members`、`scenarios/generate`、`environment-check`、`testcases/:id/assertions/*`、`requirements/:id/regenerate`、`maintenance`、`exploratory-runs/:id` | 仍代理 | `src/parity/` | 见 `backend/config/urls.py` |

「仍代理」意味着请求原样转发到 `DJANGO_BASE_URL`（默认 `http://127.0.0.1:8000`），
**不是**空实现、也不是假数据：Django 没起时返回 502 并说明后端不可达。

### 1.1 为什么 capability-audit 没有一起原生

`audit.py::audit` 的一整页行（知识资产 5 行、适配能力 N 行）都来自
`ProjectKnowledge.sections`（`requirements` / `apis` / `data_model` / `code_map` /
`elements` / `stack_profile` / `capability_matrix` / `history` / `gate`），
其余行来自**宿主机能力探测**：`EXECUTOR_TS_URL` 健康检查、`apps.executions.drivers` 的
macOS `osascript` 驱动、`APPIUM_URL`（Appium）、`apps.executions.envcheck.check_all()`。

- `prisma/schema.prisma` **没有 `ProjectKnowledge` 模型**（`grep -c ProjectKnowledge` = 0），
  NestJS 侧无任何数据源可算这些行；
- 驱动探测在 NestJS 侧也没有对应实现（`src/executions/` 只做编排与 provision）。

两项都缺 ⇒ 无法等价重算。按「宁可代理也不要假数据」的原则保留代理，待 `ProjectKnowledge`
进 schema、且 `EXECUTOR_TS_URL`/Appium 探测有明显复用价值时再接管。

## 2. 模块结构

```
api/src/insights/
├── insights.module.ts      # 注册 InsightsModule（PrismaModule 是 @Global，无需 import）
├── insights.controller.ts  # GET effectiveness / test-plan / process-audit
├── insights.service.ts     # Prisma 查询 + 组装；只依赖 db.ts 里的方法（可注入 fake）
├── db.ts                   # 用到的 Prisma 委托子集（结构化接口）
├── effectiveness.ts        # benchmark.historical_defect_recall 的纯函数实现
├── test-plan.ts            # build_test_plan + render_test_plan
├── process-audit.ts        # process_audit
├── release.ts              # release.decide 的只读子集（test-plan 的发布判断结论）
└── util.ts                 # round1 / asArray / asObject / djangoIso / dateOnly
```

约定：

- 输出 **键与 Django 完全一致**（顶层、`summary`、`groups[]`、`rows[]`、`levels[]`、
  `schedule[]`、`plans[]`、`roles[]`），缺数据时给 `[]` / `0` / `''`，不新增字段、不改字段名；
- 无统一包封：Django `ok()` 返回裸 JSON，NestJS 直接返回对象（与其它已移植域一致）；
- 错误口径：项目不存在 → 404 `{"error": "资源不存在：请检查 ID 是否正确"}`（`notFound()`），
  非整数 id → 404（`parseId()`，对齐 Django `<int:>` 转换器）；
- 聚合在内存完成（单项目级数据量），一次事务外只读，无缓存：Django 侧 60s 缓存只是性能优化，
  不改变返回结构。

## 3. 字段差异（不改 prisma schema，用已有字段近似并注明）

| Django 有 | Prisma schema 现状 | 原生实现的处理 | 影响的键 |
|---|---|---|---|
| `Defect.source`（execution/fuzz/exploratory/security/perf/taskcheck/manual） | **无** `source` 字段 | 走 Django 自身的 legacy 兜底分支：按标题前缀正则分组（`^用例 .*执行失败$`→执行失败、`^\[接口Fuzz\]`→接口 Fuzz、`^\[探索式\]`、`^\[安全\]`、`^\[性能\]`、`^\[(契约\|接口)\]`、`^\[(数据\|并发\|幂等)\]`），无匹配时 `external_id` 非空→外部导入，否则→手工/导入 | `rows[].group`、`groups[].group`（其余统计不受影响） |
| `ProjectKnowledge`（sections/stats/version/created_at） | **无模型** | test-plan 的 `scope.platforms=[]`、`scope.capabilities={}`、`environments=[]`；process-audit 的「测试计划」条款按无快照判 `missing`（与 Django 零快照时**同文案**） | `scope.platforms`、`scope.capabilities`、`environments`、`rows[1]` |
| `TestLevelRun`（unit/integration JUnit 导入） | **无模型** | `levels[0..1].covered=false`，证据串固定为 Django 的「无导入」分支；process-audit 执行条款证据固定为「未导入 JUnit 报告（缺口）」 | `levels[0..1]`、`rows[6].evidence` |
| `CaseReview` | **无模型** | `reviews=0` ⇒ 「评审与反哺」条款 `missing` +「无用例评审记录」（与 Django 零评审时同文案） | `rows[10]` |
| `TestCase.tags` | **无** `tags` 字段 | ① release 判断里「平台未适配用例 → 降级 review」的规则无法计算，已从 `release.ts` 移除；② process-audit 的报告风险项只剩安全高危一条 | `exit_criteria[3]`（发布判断结论）、`rows[3].status` |
| `Project.gate_enabled` / `gate_min_coverage` / `gate_interval_hours` / `db_url` | **无** | 用 Django 字段默认值 `false` / `0.8`：`exit_criteria[0]=需求覆盖率 ≥ 80%（门禁阈值）`、`levels[3].evidence` 含「发布门禁 未启用」 | `exit_criteria[0]`、`levels[3].evidence` |
| `risk.ranking(project, limit=8)`（standards.py:298 调用） | — | Django `risk.py` 只有 `rank()`，`ranking` 不存在 ⇒ `AttributeError` 被 `try/except` 吞掉 ⇒ Django 的 `risks` **恒为 `[]`**。原生实现同样返回 `[]`（等价优先，不趁机"修好"） | `risks` |
| `datetime.isoformat()`（`+00:00`）/ `DateField.__str__()`（`YYYY-MM-DD`） | Prisma `DateTime`（JS `Date`） | `util.djangoIso()` 输出 `2026-11-22T02:00:00+00:00`；`util.dateOnly()` 输出 `2026-11-01`；空值 `''` | `plans[].next_run`、`schedule[].start/end` |

未受影响的字段（Prisma 与 Django 一一对应，直接取值）：`TestCase`(code/title/kind/currentVersion/status)、
`TestCaseVersion.testData`、`TestCodeArtifact`/`CodeVersion.content`、`CaseDefectLink`、
`ExecutionResult`(status/evidence/createdAt)、`Requirement`/`RequirementCaseLink`、
`Iteration`、`TestPlan`、`SecurityRun.findings`、`Defect`(code/title/severity/status/externalId)、`Project.owner`。

### 3.1 已知的可见差异（不粉饰）

1. **效果基准分组**：若历史缺陷 `source='fuzz'` 但标题没有 `[接口Fuzz]` 前缀，Django 分到「接口 Fuzz」，
   原生实现会落到「手工/导入」。`Defect.source` 进 schema 后即消除（见 4.2）。
2. **测试计划平台/能力**：知识库未迁移前 `scope.platforms` 为空 → markdown 的「平台：未识别」、
   「## 3. 环境」段为空。数据缺失导致，不是代码错。
3. **门禁阈值文案**：项目若在 Django 里把 `gate_min_coverage` 改成非 0.8，NestJS 仍显示 80%（字段未迁移）。
4. **发布判断结论**：`TestCase.tags` 缺失 ⇒ 不再因「用例属于未适配平台」降级为 review，结论可能比 Django 乐观。
   `process-audit` 的「风险与决策」相应更容易落 `partial`。

## 4. 校验与后续

### 4.1 契约自检脚本（无需数据库、无需测试框架）

```bash
cd api
npm run build                 # 必需：脚本跑编译产物，不引 ts-node
node scripts/check-insights.js
# 退出码：0=全通过，1=有断言失败，2=缺 dist/运行异常
```

`scripts/check-insights.js` 用一个 fake Prisma（`project/defect/caseDefectLink/testCase/
testCaseVersion/testCodeArtifact/codeVersion/executionResult/requirement/requirementCaseLink/
iteration/testPlan/securityRun`）注入 `InsightsService`，覆盖：

- 三个接口的**键集合**与 Django 逐键比对（顶层 + `summary` + 数组元素）；
- 真实取值：`summary.total/with_case/assertion_backed/executed/link_rate`、`gap_total`、四种分组标签、
  断言来源（`data_checks` 与代码 `expect(` 两条路径）、`executed` 判定；
- test-plan：`scope` 计数、四级 `covered`、`exit_criteria` 门禁文案与发布结论、`next_run` 的
  Django isoformat、`schedule` 的 `YYYY-MM-DD`、markdown 九个章节与缺口表行；
- process-audit：11 条条款、`summary` 计数自洽、各条款证据串；
- 未知项目 → 404。

想加新的真实数据回归时，只需把 fake 换成 `new InsightsService(new PrismaService())` 并连测试库，
断言逻辑可原样复用。

### 4.2 后续移植顺序（建议）

1. **`ProjectKnowledge` 进 schema**（`sections`/`stats`/`sources`/`version`/`status`/`builtAt`）
   → 直接解锁 `capability-audit` 原生 + test-plan 的 `platforms`/`capabilities` +
   process-audit 的「测试计划」条款。工作量最大、收益也最大（一次解锁三个差集）。
2. **`Defect.source` 进 schema** → 效果基准按结构化来源分组，删掉 legacy 标题推断分支
   （`benchmark.py` 也就能去掉兜底，两边同时收敛）。
3. **`TestLevelRun` 进 schema** → 单元/集成级真实覆盖 + process-audit 的 JUnit 证据；
   `src/insights/insights.service.ts::levelRuns` 的 TODO 即为接入点。
4. **`CaseReview` 进 schema** → 「评审与反哺」条款。
5. **`TestCase.tags` + `Project.gate_*` 进 schema** → release 降级规则与门禁文案对齐；
   同时可把「风险与决策」的 `TestCase.tags` 两条风险项补齐。
6. 以上就绪后，按 `backend/config/urls.py` 顺序继续接管其余代理路由
   （`test-levels`、`environment-check`、`members`、`scenarios/generate` …），
   每接管一条就删掉 `src/parity/parity.controller.ts` 里对应的一行。

### 4.3 未做 / 明确不在本次范围

- 不改 `backend/`、`frontend/`、`prisma/schema.prisma`、其它既有模块；
- 不新增测试框架，不做真实 Django↔NestJS 双跑 diff（需要两边同一份数据，属于验收阶段的工作）；
- 不复制 Django 的 60s 报告缓存与 `post_save` 失效机制（只影响性能，不影响契约）；
- 不复制 `ai_summary`/LLM 相关分支（这三个接口都不依赖大模型）。
