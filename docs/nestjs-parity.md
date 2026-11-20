# NestJS ↔ Django 接口对齐（parity）说明

> 迁移路线：绞杀者模式。Django 仍在提供全部接口；NestJS 按域逐步原生接管，
> 未接管的先经 `src/parity/` 反向代理。本文件只记「哪些已原生、哪些仍代理、差在哪、下一步」。
>
> 最近更新：能力自评（`GET /api/projects/:id/capability-audit`）原生移植，parity 代理删除；
> 同时补 `ProjectKnowledge` / `TestCase.tags` / `Defect.source` / `Project.gate*` / `TestLevelRun` / `CaseReview`
> 数据模型，并用「导出/导入夹具」做 Django ↔ Nest 的数据同步（无运行时耦合）。

## 1. 原生 vs 仍代理清单

| 路由 | 状态 | NestJS 实现 | Django 对应 |
|---|---|---|---|
| `GET /api/projects/:id/effectiveness` | **原生** | `src/insights/`（`effectiveness`） | `apps/projects/benchmark.py::historical_defect_recall` |
| `GET /api/projects/:id/test-plan` | **原生** | `src/insights/`（`test-plan`） | `apps/projects/standards.py::build_test_plan` |
| `GET /api/projects/:id/process-audit` | **原生** | `src/insights/`（`process-audit`） | `apps/projects/standards.py::process_audit` |
| `GET /api/projects/:id/members` | **原生** | `src/projects/project-members.controller.ts` | `apps/projects/views.py::project_members_view` |
| `GET /api/projects/:id/environment-check` | **原生** | `src/insights/environment-check.ts`（`checkAll` + `EnvironmentCheckService`） | `apps/executions/envcheck.py::check_all` |
| `POST /api/projects/:id/members` | **原生** | `src/projects/`（`update_or_create` 语义，201/200） | 同上 |
| `DELETE /api/projects/:id/members` | **原生** | `src/projects/`（`{removed}`） | 同上 |
| `GET /api/projects/:id/capability-audit` | **原生** | `src/insights/capability-audit.ts`（`buildCapabilityAudit` + `InsightsService.capabilityAudit`） | `apps/projects/audit.py::audit` |
| `GET|POST /api/projects/:id/test-levels` | 仍代理 | `src/parity/` | `apps/projects/views.py::test_levels_view` |
| 其余 `assertions/generate`、`exploratory/*`、`scenarios/generate`、`testcases/:id/assertions/*`、`requirements/:id/regenerate`、`maintenance`、`exploratory-runs/:id` | 仍代理 | `src/parity/` | 见 `backend/config/urls.py` |

「仍代理」意味着请求原样转发到 `DJANGO_BASE_URL`（默认 `http://127.0.0.1:8000`），
**不是**空实现、也不是假数据：Django 没起时返回 502 并说明后端不可达。

### 1.1 capability-audit 现在为什么能原生

`audit.py::audit` 的一整页行来自两处事实：

1. `ProjectKnowledge.sections`（`requirements` / `apis` / `data_model` / `code_map` / `elements` /
   `stack_profile` / `capability_matrix` / `history` / `gate`）；
2. **宿主机能力探测**：`EXECUTOR_TS_URL/health`、`osascript`（macOS）、`APPIUM_URL/status`、
   `envcheck.check_all()` 的平台摘要。

本次把两处都补齐了：

- `prisma/schema.prisma` 新增 `ProjectKnowledge(projectId @unique, sections, sources, status, version)`，
  即「Django 版本化快照」在 Nest 侧只保留最新一份（`projectId unique` 的取舍见 4.4）；
- 探测侧复用 `src/insights/environment-check.ts::checkAll` 的 `EnvProbes` 注入点
  （executor/macOS/Appium/本机环境同一套探针），不再另写一套；
- `capability_matrix` 缺失时按 `stack_profile` 重算（`capability-audit.ts::evaluateCapabilities`
  与 `apps/projects/capabilities.py::evaluate` 同表同键）。

跨库同步用**夹具**而不是运行时耦合：Django 侧 `manage.py export_nest_fixtures` 导出 JSON，
Nest 侧 `scripts/import-fixtures.js` 用 Prisma upsert 幂等导入（详见 4.4）。

### 1.2 项目成员已经原生（本次）

`/api/projects/:projectId/members` 的 GET/POST/DELETE 全部由 `src/projects/` 原生提供，
`src/parity/parity.controller.ts` 里对应的 `@All('projects/:projectId/members')` 已删除。

```
api/src/projects/
├── projects.controller.ts        # 既有：项目列表/创建
├── project-members.controller.ts # 新增：GET/POST/DELETE members（:projectId → parseId）
├── project-members.service.ts    # 新增：权限判定 + update_or_create + 错误文案
├── project-members.db.ts         # 新增：用到的 Prisma 委托子集（fake 可注入）
└── projects.module.ts            # 注册 ProjectMembersController / ProjectMembersService
```

权限口径与 Django 逐字一致（`views.py:803`）：

```
can_manage = project.ownerId === operator.id
             or operator.isSuperuser                      # Django operator.is_superuser
             or 成员且 role ∈ {owner, admin}
```

- GET：`can_manage or membership` 否则 403「无权查看该项目成员」；
- POST/DELETE：`can_manage` 否则 403「只有 Owner/管理员可以管理成员」（**先判权限**，
  所以 tester 提交非法 role 得到的是 403 而不是 400，与 Django 同序）；
- 认证：`req.user ?? auth.operator()`（与 `projects.controller.ts` 一致）；拿不到操作者时 403。

Django 的 `int()`/`or` 真值语义由 `pyInt`/`pyStr`/`pyOrZero` 复刻，因此：

| 入参 | Django | 原生 |
|---|---|---|
| `{"user_id": "4"}` | `int("4")` → 4 | `removed: 4` |
| `{"user_id": 缺省/""}` | `0` → 删不到 → 404 | 404「该用户不是项目成员」 |
| `{"user_id": "abc"}` | `ValueError` → 500 | 500「服务器内部错误：invalid literal for int() …」 |
| `{"role": ""}` / 缺省 | `"tester"` | `"tester"` |
| `{"role": "boss"}` | 400「role 不合法」 | 400「role 不合法」 |

### 1.3 已知差异（members）

1. **其它方法的状态码**：Django 对 `PUT/PATCH` 返回 405「仅支持 GET/POST/DELETE」，
   NestJS 未注册这些动词 ⇒ 框架返回 404。前端只用到 GET/POST/DELETE，影响为零。
2. **未登录的状态码**：无效 Bearer Token 由全局 `AuthGuard` 返回 401
   （与 Django `TokenAuthMiddleware` 同口径）；服务层只在「完全拿不到操作者」时返回 403。
   在 `PLATFORM_AUTH_REQUIRED=0` 或系统未初始化时，`auth.operator()` 会像 Django
   `current_operator` 一样兜底到首个用户，因此权限判定仍能生效。

### 1.4 环境自检已经原生（本次）

`GET /api/projects/:projectId/environment-check?os=&appium_url=` 由 `src/insights/environment-check.ts`
原生提供，`src/parity/parity.controller.ts` 里对应的 `@All('projects/:projectId/environment-check')` 已删除。

- **路由**：`@Controller('projects/:projectId')` + `@Get('environment-check')` ⇒ 完整路径
  `/api/projects/:projectId/environment-check`；查询参数 `os`、`appium_url` 直接透传给 `checkAll`。
- **项目校验**：先 `prisma.project.findUnique({ select: { id: true } })`，不存在 404（对齐 Django
  `get_object_or_404(Project, id=project_id)`）；非整数 id 由 `parseId()` 404（对齐 `<int:>`）。
- **契约**：顶层 `generated_at / os / host_os / guide_overridden / appium_url / platforms / summary`；
  `platforms` 顺序 `executor / macos / android / ios / windows / appium`；每项
  `platform / label / available / reason / checks[{name,ok,detail}] / instructions / docs / os`，
  appium 行另带 `drivers`（与 Django 同）。`instructions` 按 `?os=` 选 darwin/linux/windows 三套之一
  （未知/缺省回落宿主系统），Windows 那套是可复制的 PowerShell 命令。
- **探测（只用 Node 内置 `node:child_process` / `node:fs` / `node:http(s)` / `node:net` / `node:os`）**：

  | 平台 | 探测方式 | 判定 |
  |---|---|---|
  | executor | `GET ${EXECUTOR_TS_URL \|\| http://127.0.0.1:8931}/health`（2s） | `status < 400`（Django 用 urlopen，4xx/5xx 抛异常） |
  | appium | TCP 连 `${?appium_url= \|\| APPIUM_URL \|\| http://127.0.0.1:4723}`（1.5s），连通后 `GET /status`、`GET /appium/drivers` | TCP 连通即 `available`；`/status`、驱动只做信息补充 |
  | macos | `which osascript / screencapture / open`（`execFileSync('which')`，失败再查常见目录） | 三项全在 PATH 才可用 |
  | android | `adb`（PATH → `~/Library/Android/sdk/platform-tools/adb` → `/opt/homebrew/bin/adb`）+ `adb devices`（10s） | 有 `device` 状态行才可用，解析出设备名 |
  | ios | `xcrun simctl list devices booted`（15s），非 darwin 直接给「需要 macOS 执行机」 | 有 `Booted` 行才可用 |
  | windows | `process.platform === 'win32'` 或 `WINAPPDRIVER_URL`（配了就探测 `/status`） | 见下方差异 2 |

- **探针可注入**：`checkAll({ probes })` 的 `EnvProbes` 把 `platform / env / homedir / which / exists /
  run / httpGet / tcpConnect / now` 全部替换掉，`scripts/check-environment.js` 靠它做离线校验（不连库、不碰网络）。

已实测的等价性：在本机同时跑 Django `check_all()` 与原生 `checkAll()`，剔除 `generated_at` 与新增的
`Appium /status` 一项后 **JSON 逐行 0 差异**（executor 的 `HTTP 200 · url`、macos 的三条绝对路径、
adb 设备名、iOS Booted 设备、docs/instructions/os 全部一致）。

与 Django 的可见差异（有意为之，不粉饰）：

1. **appium 多一项 `Appium /status` 检查**（任务要求探测 `/status`）。`available` 仍只由 TCP 连通性决定；
   旧版 Appium 没有 `/status` 时该项 `ok=true` 并注明「不影响连通性」——与 Django 对
   `/appium/drivers` 的兜底同思路。
2. **windows 配了 `WINAPPDRIVER_URL` 时**会探测 `${WINAPPDRIVER_URL}/status`，连通则 `available=true`
   （与 `apps/executions/drivers.py::WindowsDriver.available` 同口径）；Django envcheck **恒 false**。
   未配置时与 Django 逐字一致：`reason=当前主机不是 Windows` / `WinAppDriver: 尚未接入（阶段 6 后续）`。
3. **错误文案与时间格式**：Django 直接 `str(exc)`（`[Errno 61] Connection refused`），原生给 Node 的
   `connect ECONNREFUSED 127.0.0.1:4723`；`generated_at` 用 `util.djangoIso()`（无微秒位）。

## 2. 模块结构

```
api/src/insights/
├── insights.module.ts      # 注册 InsightsModule（PrismaModule 是 @Global，无需 import）
├── insights.controller.ts  # GET effectiveness / test-plan / process-audit / capability-audit / environment-check
├── insights.service.ts     # Prisma 查询 + 组装；只依赖 db.ts 里的方法（可注入 fake）
├── db.ts                   # 用到的 Prisma 委托子集（结构化接口）
├── effectiveness.ts        # benchmark.historical_defect_recall 的纯函数实现
├── test-plan.ts            # build_test_plan + render_test_plan
├── process-audit.ts        # process_audit
├── environment-check.ts    # envcheck.check_all：平台/驱动探测 + EnvironmentCheckService（可注入 EnvProbes）
├── capability-audit.ts     # audit.audit：知识资产/执行能力/适配矩阵/质量闭环/执行环境（可注入 EnvProbes）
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

## 3. 字段差异（schema 已补齐，剩余差异如下）

`insights_parity` 迁移（`20261120211101_insights_parity`）之后，Django 侧以下字段/模型在 Prisma 已有一等公民，
不再是「用已有字段近似」：

| Django 有 | Prisma schema | 状态 |
|---|---|---|
| `ProjectKnowledge`（sections/sources/status/version/created_at） | `ProjectKnowledge(projectId @unique, sections, sources, status, version, createdAt, updatedAt)` | **已补**（Nest 只留最新一份） |
| `TestCase.tags` | `TestCase.tags Json @default("[]")` | **已补** |
| `Defect.source` | `Defect.source String @default("manual")` | **已补** |
| `Project.gate_enabled` / `gate_interval_hours` / `gate_min_coverage` | `gateEnabled` / `gateIntervalHours` / `gateMinCoverage` | **已补** |
| `TestLevelRun`（unit/integration JUnit） | `TestLevelRun(projectId, level, source, total, passed, failed, skipped, durationMs, createdAt)` | **已补** |
| `CaseReview` | `CaseReview(caseId, action, note, reviewerId?, createdAt)` | **已补** |
| `Project.db_url`（加密 DSN） | 仍无 | 不同步（敏感凭据，导出也不含） |

注意：**字段进 schema ≠ 旧代码自动改用**。`effectiveness` / `test-plan` / `process-audit` 里此前为兼容缺字段
而写的兜底分支（按标题前缀归组、`levels` 固定「无导入」、`reviews=0`）本次**刻意不动**，
它们属于那三个域自己的对齐工作；`capability-audit` 只读 `knowledge.sections`，因此不受影响。

剩余差异（仍与 Django 不同）：

| Django 有 | Prisma schema 现状 | 原生实现的处理 | 影响的键 |
|---|---|---|---|
| `risk.ranking(project, limit=8)`（standards.py:298 调用） | — | Django `risk.py` 只有 `rank()`，`ranking` 不存在 ⇒ `AttributeError` 被 `try/except` 吞掉 ⇒ Django 的 `risks` **恒为 `[]`**。原生实现同样返回 `[]`（等价优先，不趁机"修好"） | `risks` |
| `datetime.isoformat()`（`+00:00`）/ `DateField.__str__()`（`YYYY-MM-DD`） | Prisma `DateTime`（JS `Date`） | `util.djangoIso()` 输出 `2026-11-22T02:00:00+00:00`；`util.dateOnly()` 输出 `2026-11-01`；空值 `''` | `plans[].next_run`、`schedule[].start/end` |

未受影响的字段（Prisma 与 Django 一一对应，直接取值）：`TestCase`(code/title/kind/currentVersion/status)、
`TestCaseVersion.testData`、`TestCodeArtifact`/`CodeVersion.content`、`CaseDefectLink`、
`ExecutionResult`(status/evidence/createdAt)、`Requirement`/`RequirementCaseLink`、
`Iteration`、`TestPlan`、`SecurityRun.findings`、`Defect`(code/title/severity/status/externalId)、`Project.owner`。

**项目成员域（本次）无字段差异**：`ProjectMember`(projectId/userId/role, `@@unique([projectId,userId])`)、
`Project.ownerId`、`User.username`/`isSuperuser` 与 Django 一一对应，`ROLE_CHOICES`
（owner/admin/tester/developer/viewer）取值与顺序也完全一致。差异只在**语义复刻**层面：
Django `operator.is_superuser` → Prisma `User.isSuperuser`；Django `ProjectMember.ROLE_CHOICES`
是元组列表，Prisma 只有注释，因此 `role` 白名单常量写在 `project-members.service.ts::ROLE_CHOICES`
（并带中文标签 `ROLE_LABELS`，目前未输出，因为 Django 接口只回 role 原值）。

### 3.1 已知的可见差异（不粉饰）

1. **效果基准分组**：若历史缺陷 `source='fuzz'` 但标题没有 `[接口Fuzz]` 前缀，Django 分到「接口 Fuzz」，
   原生实现会落到「手工/导入」。`Defect.source` 已进 schema，但 `effectiveness.ts` 仍走旧标题推断，
   切换属于该域后续对齐（见 4.2）。
2. **测试计划平台/能力**：知识库未迁移前 `scope.platforms` 为空 → markdown 的「平台：未识别」、
   「## 3. 环境」段为空。数据缺失导致，不是代码错。
3. **门禁阈值文案**：项目若在 Django 里把 `gate_min_coverage` 改成非 0.8，NestJS 仍显示 80%（字段未迁移）。
4. **发布判断结论**：`TestCase.tags` 已进 schema，但 `release.ts` 里的「未适配平台用例 → 降级 review」
   规则尚未恢复，结论仍可能比 Django 乐观；`process-audit` 的「风险与决策」相应更容易落 `partial`。

## 4. 校验与后续

### 4.1 契约自检脚本（无需数据库、无需测试框架）

```bash
cd api
npm run build                 # 必需：脚本跑编译产物，不引 ts-node
node scripts/check-insights.js      # insights 域：3 个接口
node scripts/check-members.js       # 项目成员域：GET/POST/DELETE + 403/404/400/500 全分支
node scripts/check-environment.js   # 环境自检：131 项断言（结构 / OS 覆盖 / Appium URL / 不可用必带 reason）
node scripts/check-capability-audit.js # 能力自评：82 项断言（有/无知识、缺口/下一步、探针分支、路由接线）
# 退出码：0=全通过，1=有断言失败，2=缺 dist/运行异常
```

`scripts/check-members.js`（58 项断言）用 fake Prisma（`project/projectMember/user`）注入
`ProjectMembersService`，并额外实例化 `ProjectMembersController` 验证路由接线，覆盖：

- GET：顶层键 `members/can_manage/owner`、行键 `user_id/username/role`、id 升序与 username 关联、
  owner 的 `can_manage=true`、admin 角色 `true`、tester 可看但 `false`、超管（非成员）`true`、
  「别的项目的 owner 在本项目只是 viewer → false」、非成员 403、项目不存在 404、无操作者 403；
- POST：键 `user_id/username/role/created`、新建 201 `created=true`、重复提交 200 `created=false`
  且只落一行、admin/超管可写、tester 与非成员 403（**先判权限后判 role**）、非法 role 400、
  用户不存在 404 `用户不存在：ghost`、空 username 404 `用户不存在：`、缺省 role → tester；
- DELETE：`{removed}` 键、字符串 `user_id` 被 `int()` 化、移除 owner 400、非成员 404、缺省 404、
  非数字 `user_id` 500（Django ValueError 口径）、删除后不再出现在列表；
- 控制器：`:projectId` 非整数 404、无 `req.user` 时回落 `auth.operator()`、`res.status(201/200)` 透出。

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

`scripts/check-environment.js`（131 项断言）不连数据库、不真探本机，用 fake 探针注入 `checkAll`：

- 结构：顶层键、`summary` 键、六行平台顺序、每行键集合（appium 多 `drivers`）、`checks[]` 键
  `name/ok/detail`、每行 `docs` 与 Django `DOC_LINKS` 一致、`instructions` 非空；
- 不可用必带 `reason`、可用必 `reason == ''`、`summary` 与各平台 `available` 自洽；
- OS 覆盖：`?os=windows|linux` → `guide_overridden=true`、android 指令换成 winget/apt、windows 行 7 行
  PowerShell；未知 `?os=beos` 回落 `host_os`；`hostOsKey(win32)=windows`；
- Appium：`?appium_url=` 与 `APPIUM_URL` 都生效且探测到对应 host:port、末尾斜杠不产生双斜杠、
  连通后解析 `/appium/drivers` 的 `value` keys、无 `/status` 时仍 `available=true`；
- 本机探测：executor 200/503/不可达三种文案、`adb devices` 只认 `device` 行（忽略 `unauthorized`）、
  PATH 无 adb 回落 SDK 路径、`simctl` 只认 `Booted`、linux 主机 iOS 说明、`WINAPPDRIVER_URL` 通/不通；
- 服务层：未知项目 404、`os`/`appium_url` 透传；
- 路由接线：编译产物里 insights 控制器含 `environment-check` 与两个查询参数、parity 控制器已无该路由。

`scripts/check-capability-audit.js`（82 项断言）用 fake Prisma（`project` / `projectKnowledge`）
注入 `InsightsService`，再用 fake 探针注入 `buildCapabilityAudit`：

- 键集合：无知识库 = `has_knowledge/rows/summary/next_actions/note`（Django 该分支**没有** `built_at`/`score`）；
  有知识库时多 `built_at`；行键固定 `area/name/status/status_label/detail/next_action/evidence`；
- 有无知识：`has_knowledge=false` 的提示文案、`summary` 全 0、`rows=[]`；有知识时五个 `area` 齐全；
- 缺口/下一步：`元素库`（0 元素）missing、「消息队列 · kafka」missing、门禁 partial → `next_actions`
  只收 missing/partial 且格式「名称：动作」，最多 12 条；
- 执行能力：`/health` 200 → supported、404 → supported（Django 判 `<500`）、503 → partial、抛异常 → partial；
  macOS 非 darwin →「当前主机不是 macOS」、无 osascript →「缺少 osascript」；
  Appium `ready=false` →「Appium 已启动但未就绪」、`/status` 503 →「Appium /status HTTP 503」、
  `APPIUM_URL` / `EXECUTOR_TS_URL` 生效且末尾斜杠不产生双斜杠；
- 适配矩阵：`capability_matrix` 缺失时按 `stack_profile` 重算（mysql→dbcheck.mysql、web→playwright、
  pulsar→缺口），执行层平台（android/desktop/ios/windows）不重复报缺口；
- 质量闭环：`history.testcases` 决定 supported/partial 与「N 条；执行 M 次」、`gate` 非空 →「已配置门禁」；
- 服务层：未知项目 404；编译产物里 insights 控制器有 `capability-audit`、parity 控制器已无该路由。

想加新的真实数据回归时，只需把 fake 换成 `new InsightsService(new PrismaService())` 并连测试库，
断言逻辑可原样复用。

### 4.2 后续移植顺序（建议）

1. ~~`ProjectKnowledge` 进 schema~~ ✅ 本次完成（同时解锁 `capability-audit` 原生）。
2. ~~`Defect.source` 进 schema~~ ✅ 本次完成；效果基准改按结构化来源分组（`benchmark.py` 与
   `effectiveness.ts` 同时删掉标题兜底）是下一步的纯代码收敛。
3. ~~`TestLevelRun` 进 schema~~ ✅ 本次完成；`test-plan` 的 `levels[0..1]` / process-audit 的 JUnit 证据
   可改为真实查询（`insights.service.ts::levelRuns` 的 TODO 即接入点）。
4. ~~`CaseReview` 进 schema~~ ✅ 本次完成；「评审与反哺」条款可改为真实计数。
5. ~~`TestCase.tags` + `Project.gate_*` 进 schema~~ ✅ 本次完成；`release.ts` 的降级规则与门禁文案可恢复。
6. 以上就绪后，按 `backend/config/urls.py` 顺序继续接管其余代理路由
   （`test-levels`、`scenarios/generate`、`assertions/generate` …），
   每接管一条就删掉 `src/parity/parity.controller.ts` 里对应的一行，并在 4.1 加一个 check 脚本。
   （`members` / `environment-check` / `capability-audit` 已完成，可当模板：
   controller + service + db 子集 + fake 注入脚本。）

### 4.3 未做 / 明确不在本次范围

- 本次只动 `api/prisma/schema.prisma`、`api/prisma/migrations/`、`api/src/insights/`、
  `api/src/parity/parity.controller.ts`、`api/scripts/`、Django 导出命令 + 其测试、本文件；
  不改 `frontend/`，不改 `effectiveness` / `test-plan` / `process-audit` 的既有逻辑；
- 不新增测试框架；Django↔NestJS 的数据一致性靠 4.4 的夹具导入验证，不做逐请求双跑 diff；
- 不复制 Django 的 60s 报告缓存与 `post_save` 失效机制（只影响性能，不影响契约）；
- 不复制 `ai_summary`/LLM 相关分支（这三个接口都不依赖大模型）。

### 4.4 数据模型同步：导出/导入夹具（无运行时耦合）

Django 用 SQLite（开发）/ MySQL（生产），Nest 用独立 PostgreSQL。两边**不直连对方库**，
按「先导出、再导入」同步，幂等可重复执行。

```bash
# 1) Django 导出（默认全部项目；--project KEY 只导一个）
cd backend
DB_ENGINE=sqlite .venv/bin/python manage.py export_nest_fixtures --out /tmp/nest-fixtures.json

# 2) Nest 导入（先建库 + 迁移；DATABASE_URL 指向 Nest 自己的库）
cd ../api
DATABASE_URL=postgresql://postgres:platform@127.0.0.1:5433/platform_nest \
  npx prisma migrate dev --name insights_parity
DATABASE_URL=postgresql://postgres:platform@127.0.0.1:5433/platform_nest \
  node scripts/import-fixtures.js --in /tmp/nest-fixtures.json
# 只看计划不写库：加 --dry-run
```

导出文件恰好六个键：

| 键 | 内容 | 导入落点 |
|---|---|---|
| `projects` | `{id, key, name}` | 按 `key` 匹配；缺则建（Django 的 `id` 只作对照） |
| `knowledge` | `{projectId, sections, sources, status, version}` | `ProjectKnowledge` 按 `projectId` upsert（每个项目只导**最新**快照） |
| `testcases` | `{projectId, code, tags}` | `TestCase` 按 `(projectId, code)` upsert，只同步 `tags` |
| `defects` | `{projectId, code, source, severity, status}` | `Defect` 按 `(projectId, code)` upsert，同步 `source`（严重度/状态用于新建） |
| `testLevelRuns` | `{projectId, level, source, total, passed, failed, skipped, durationMs, createdAt}` | 无自然唯一键：按全字段 + `createdAt` 查重后插入 |
| `caseReviews` | `{projectId, caseCode, action, note, reviewer, createdAt}` | `caseCode` → Nest 用例，`reviewer` → `User.username`；按 `(caseId, action, note, createdAt)` 查重 |

映射与取舍：

- **项目**：`Django id → key → Nest id`。Django id 与 Nest id 不同，不跨库外键，靠 key 对齐；
- **知识库**：Django 是版本化快照（`version` 递增、可回溯），Nest 侧 `projectId @unique` 只保留最新一份
  ——`capability-audit` 只需要「当前事实」，历史版本仍留在 Django；
- **用例/缺陷**：导出只带要同步的字段。Nest 库里没有对应 `(projectId, code)` 时按 upsert 语义新建，
  标题以 `code` 占位（`TestCase.kind=other`、`status=draft`），其余字段继续由 Nest 自己的用例/缺陷流程维护；
- **不导凭据**：`Project.db_url` 不导出；`sources.db_path` 在 Django 侧已是 `EncryptedTextField` 密文，
  原样搬运、不解密（Nest 只做展示/回查，重建知识库仍在 Django）；
- **全新库**：一个用户都没有时，导入器创建占位 owner `fixture-import`（否则 `Project.owner` 无从挂载），
  只在该库**没有任何用户**时发生；
- **不删除**：导入只做 upsert/补齐，不删除 Nest 侧多出来的行；项目/用例被删时需人工处理。

本机实测（`/tmp/nest-fixtures.json` → `platform_nest`）：

```
第一次导入：projects created=5  knowledge created=1  testcases created=367  defects created=113
第二次导入：projects matched=5 knowledge updated=1  testcases updated=367  defects updated=113（created 全 0）
Prisma 读到 knowledge：projectId=2 version=19 status=ready
  requirements=272 apis=12 data_model=8 elements=79
原生 capability-audit：rows=14 supported=13 partial=1 missing=0 score=92.9
```

`Project.gate_*` 与 `TestLevelRun` / `CaseReview` 的模型已进 schema，但**门禁字段不在本次导出键里**
（导出结构由任务约定固定为上面六个键）；需要时再扩 `export_nest_fixtures` 的 `knowledge`/新增键即可，
导入侧已有对应模型可直接落。
