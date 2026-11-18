# Django → Prisma 模型映射说明

来源：`backend/apps/` 12 个 app 的 `models.py`（core / projects / requirements_mgmt /
testcases / traceability / codegen / defects / executions / elements / perf / secscan / chaos）。
产物：同目录 `schema.prisma`（PostgreSQL），已通过 `prisma validate` / `prisma format`。

## 全局规则（适用于所有模型，不在逐节重复）

- **命名**：模型名 = Django 类名原样；字段 snake_case → camelCase；FK 关系字段用 Django
  字段名，反向关系字段用 `related_name`（camelCase）；Django 未给 related_name 的，
  反向名用「模型名小写复数」（如 `ApiSpecSnapshot.createdBy` 的反向是 User.apiSpecSnapshots）。
- **主键**：Django 隐式自增 id → `id Int @id @default(autoincrement())`（全部模型一致，逐节不重复）。
- **时间戳**：继承 `TimeStampedModel` 的模型给 `createdAt @default(now())` + `updatedAt @updatedAt`；
  只有 `created_at` 的模型（各 Version 类、ExecutionResult、AssignmentHistory、三个 Link 类、
  AuditLog）只给 createdAt；`ProjectMember` 在 Django 侧无任何时间字段，Prisma 侧同样不给。
- **类型**：CharField/TextField → String（**max_length 不译**，PostgreSQL String 不限长；
  已知哈希/指纹字段只在行尾注释标明 64 字符，不加 @db 长度）；PositiveIntegerField → Int；
  JSONField → Json，`default=dict` → `@default("{}")`、`default=list` → `@default("[]")`；
  DateTimeField → DateTime；DateField → DateTime 并注释「原为 DateField」。
- **可空性**：`null=True` → 字段加 `?`；`blank=True` 是 Django 表单层语义、数据库列仍 NOT NULL，
  故只 `blank=True` 的字符串字段保持必填，并统一近似为 `@default("")`（与 Django
  CharField/TextField 的 `get_default()` 返回空串行为一致）。这是全 schema 最大的一处近似，
  影响字段在逐节以「blank→@default("")」标注。
- **choices 不建 enum**：字段保持 String，可选值写在行尾注释（`choices:` 前缀为 Django
  正式 choices；「取值（Django 侧为注释约定）」前缀表示 Django 侧仅代码注释约定、无 DB 约束）。
- **onDelete**：CASCADE → Cascade；SET_NULL → SetNull（字段同步可空）；PROTECT → **Restrict**
  （Prisma 无 Protect，Restrict 同为「有引用时阻止删除」，语义最接近；全站仅 Project.owner 一处）。
- **唯一约束**：`unique=True` → `@unique`；`unique_together` → `@@unique([...])`（用外键列名）。
- **OneToOne**：外键列加 `@unique`，反向侧为可选单值（如 Iteration.baseline Baseline?）。
- **索引**：Django `db_index=True` → `@@index`（全站仅 TestDataBatch.runId 一处）。
- **多对同模型关系命名**：Prisma 要求同两个模型间多条关系必须命名，已命名：
  DefectReporter / DefectAssignee（User↔Defect）、AssignmentFrom / AssignmentTo /
  AssignmentChangedBy（User↔AssignmentHistory）、DefectIterationFound / DefectIterationFixed
  （Iteration↔Defect）。

## 被丢弃的 Meta.ordering（Prisma schema 不表达排序，查询层自行 orderBy）

| 模型 | Django ordering |
|---|---|
| AuditLog | `-created_at` |
| ApiFuzzRun | `-created_at` |
| EnvRecipe | `-created_at` |
| RequirementVersion | `version_no` |
| PerfRun | `-created_at` |
| SecurityRun | `-created_at` |
| ChaosRun | `-created_at` |

## 补充模型

### User（Django 侧无显式模型，schema 必需）
- 来源是 Django `settings.AUTH_USER_MODEL`（auth.User），全站 FK 指向它，按任务规格定形：
  username @unique、password 存哈希、isStaff/isActive/isSuperuser 布尔、email 默认 ""、
  dateJoined、lastLogin 可空。Django auth 的 groups/user_permissions（多对多权限表）未译——
  平台用单 Owner + ProjectMember.role 做权限，迁移时如需 Django 权限体系再补。
- User 侧集中声明了全部反向关系；其中 `codeVersions` 初版遗漏，经 validate 报错后补上。

## core

### AuditLog
- 非 TimeStampedModel，仅 createdAt。actor 无 related_name → 反向 User.auditLogs。
- detail JSONField(default=dict) → `Json @default("{}")`。ordering 丢弃（见上表）。

### ApiToken
- user 的 related_name=api_tokens → User.apiTokens。keyHash 是 SHA-256（64 字符），
  `@unique` 对应 Django unique=True，仅注释标明哈希、不加长度。name 默认 "web"。
  lastUsedAt null → DateTime?。

## projects

### Project
- **owner 是全站唯一的 PROTECT**，译 Restrict（见全局规则）。key @unique。
  description TextField(blank=True) → `String @default("")`。allowedHosts
  JSONField(default=list, blank=True) → `Json @default("[]")`（blank 对 JSON 无影响）。

### Iteration
- project related_name=iterations。status choices 写注释、默认 "planning"。
  startDate/endDate 是 DateField → DateTime? 并注释（Prisma 无纯 Date 日期语义的等价常用型，
  用 DateTime 承载，迁移读写时注意只取日期部分）。

### Baseline
- iteration 是 OneToOneField(related_name=baseline) → iterationId @unique，
  Iteration 侧 `baseline Baseline?`。snapshot Json 默认 "{}"。

### ProjectMember
- Django 侧是裸 models.Model：**无 created_at/updated_at**，Prisma 侧同样不补。
  role choices 无默认值 → 必填 String + 注释。unique_together(project, user) → @@unique。

### DiscoveredApi
- summary blank → @default("")。responseFields Json 默认 "{}"。source choices 默认 "openapi"。
  fingerprint 为 64 字符哈希（注释标注）。@@unique([projectId, fingerprint])。

### ApiSpecSnapshot
- createdBy 无 related_name → User.apiSpecSnapshots。endpoints Json 默认 "[]"；
  rawSpec TextField(blank=True, default="") → `String @default("")`。
  @@unique([projectId, versionNo])。

### ApiFuzzRun
- status 用类属性 STATUS 定义 choices（与字段内 choices 等价处理），默认 "running"。
  failures/defectCodes 默认 "[]"、summary 默认 "{}"。note blank → @default("")。
  createdBy 无 related_name → User.apiFuzzRuns。ordering 丢弃。

### EnvRecipe
- composeYaml 是必填 TextField（无 blank）→ 必填 String，无默认值。
  services 默认 "[]"；lastNote blank → @default("")。createdBy 反向 User.envRecipes。
  ordering 丢弃。

## requirements_mgmt

### RequirementDocument
- fileRef CharField(blank=True)（MinIO 引用）→ @default("")。versionLabel 默认 "v1"。

### Requirement
- owner related_name=owned_requirements；iteration **无 related_name** → Iteration.requirements，
  且 null+SET_NULL → 可空 + SetNull。status 无 choices、默认 "active"。
  @@unique([projectId, code])（Django 注释「项目内唯一」即此约束）。

### RequirementVersion
- 仅 createdAt（版本类惯例）。source choices 默认 "manual"。acceptanceCriteria、
  changeNote blank → @default("")。createdBy 无 related_name → User.requirementVersions。
  @@unique([requirementId, versionNo])；ordering=[version_no] 丢弃。

## testcases

### TestCase
- kind 用类属性 KIND 定义 choices、**无默认值** → 必填 String + 注释。
  maintainer related_name=maintained_cases；iteration 无 related_name → Iteration.testcases。
  status choices 默认 "draft"。@@unique([projectId, code])。

### TestCaseVersion
- 仅 createdAt。steps 默认 "[]"、testData 默认 "{}"。source 在 Django 侧**没有 choices、
  只有行尾注释**列取值（ai_generated/manual/edit/restore），按注释约定标注、默认 "manual"。
  createdBy 无 related_name → User.testCaseVersions。@@unique([testcaseId, versionNo])。

### TestDataBatch
- createdBy 在 Django 侧写的是字符串 `"auth.User"` 而非 AUTH_USER_MODEL，同指 User、无
  related_name → User.testDataBatches。runId 的 db_index=True → `@@index([runId])`。
  kind 无 choices、仅注释约定取值（user/order/product/address）。records 默认 "[]"。

## traceability

### RequirementCaseLink
- 仅 createdAt。四元 unique_together(requirement, requirement_version, testcase,
  testcase_version) → @@unique([requirementId, requirementVersion, testcaseId, testcaseVersion])。
  requirement 反向 caseLinks、testcase 反向 requirementLinks（均为 Django related_name）。
  linkType 默认 "verify"（Django 无 choices）。createdBy 无 related_name → User.requirementCaseLinks。

### CaseDefectLink
- 仅 createdAt，无 unique_together。executionResult 无 related_name →
  ExecutionResult.caseDefectLinks，null+SET_NULL → 可空。testcase 反向 defectLinks、
  defect 反向 caseLinks。

### RequirementDefectLink
- 仅 createdAt。viaTestcase 指向 TestCase（快照留痕用），无 related_name →
  TestCase.requirementDefectLinks，null+SET_NULL → 可空。defect 反向 requirementLinks。

### ImpactAnalysis
- TimeStampedModel。triggerType 无 choices、仅注释约定取值。affected 默认 "[]"。
  status 默认 "open"（无 choices）。

## codegen

### TestCodeArtifact
- kind choices 无默认值 → 必填 + 注释；language choices 默认 "py"；status choices 默认 "fresh"。
  testcase related_name=code_artifacts。

### CodeVersion
- 仅 createdAt。source choices **无默认值** → 必填 + 注释。restoredFrom
  PositiveIntegerField(null=True, blank=True) → Int?（它是「版本号」数值而非外键，
  与 Django 一致不建关系）。createdBy 无 related_name → User.codeVersions。
  @@unique([artifactId, versionNo])。

### DebugRun
- stdout/stderr TextField(blank=True) → @default("")。exitCode 是
  IntegerField(null=True)（无 blank）→ Int?，可空性来自 null=True。
  environment 默认 "test"、status 默认 "running"（均无 choices）。

## defects

### Defect
- reporter 的 Django 定义只有 null=True（无 blank=True），仍按可空译 User? + SetNull。
  reporter/assignee 两个指向 User 的 FK 分别命名 DefectReporter / DefectAssignee；
  iterationFound/iterationFixed 两个指向 Iteration 的 FK（related_name 分别为
  defects_found / defects_fixed）命名 DefectIterationFound / DefectIterationFixed。
  severity 无 choices、默认 "major"；status choices 默认 "new"。
  externalSystem/externalId blank → @default("")。@@unique([projectId, code])。

### DefectVersion
- 仅 createdAt。description 是必填 TextField（无 blank）→ 必填 String。
  reproduceSteps 默认 "[]"；statusSnapshot 必填（它是状态快照字符串、无 choices/默认）。
  changeNote blank → @default("")。createdBy 无 related_name → User.defectVersions。
  @@unique([defectId, versionNo])。

### AssignmentHistory
- 仅 createdAt。fromUser/toUser 在 Django 侧 related_name="+"（**禁用反向访问器**）——
  Prisma 不允许无反向侧的关系，只能在 User 侧声明 assignmentHistoryFrom /
  assignmentHistoryTo 两个反向字段并命名关系 AssignmentFrom / AssignmentTo；
  这是与 Django 语义的一处已知偏差：Prisma 客户端能从 User 反查，Django ORM 不能。
  changedBy 无 related_name → User.assignmentHistoryChanges（命名 AssignmentChangedBy）。
  三个 FK 均 null+SET_NULL（changedBy 只有 null=True）。

## executions

### TestPlan
- iteration 无 related_name → Iteration.testPlans，可空 + SetNull。
  snapshot 默认 "{}"。scheduleType 仅注释约定（daily/interval）、默认 "daily"；
  scheduleTime 默认 "02:00"；scheduleBaseUrl blank → @default("")。
  lastRunAt/nextRunAt null → DateTime?。

### ExecutionRun
- plan related_name=runs。status 默认 "queued"、environment 默认 "test"（均无 choices）。

### ExecutionResult
- 仅 createdAt（裸 Model + auto_now_add）。testcase **无 related_name** →
  TestCase.executionResults。codeVersion 是普通整数列（当时的代码版本号快照，非外键）
  null → Int?。requirementRefs 默认 "[]"、evidence 默认 "{}"。
  status 无 choices、仅注释约定（passed/failed/error/skipped）→ 必填 + 注释。

## elements

### PageObject
- title blank → @default("")；name、shotData 均 Django 显式 default="" → @default("")。
  clickPath/shotVp 默认 "[]"。pageFingerprint 64 字符哈希（注释）。
  @@unique([projectId, pageFingerprint])。

### UiElement
- semantic blank → @default("")；region 显式 default=""；locators 默认 "[]"、box 默认 "{}"。
  covered 默认 false。source 默认 "extension"、status 默认 "valid"（均无 choices）。
  fingerprint 64 字符哈希（注释）。@@unique([pageObjectId, fingerprint])。

### CrawlJob
- status 仅注释约定取值（running/done/error/timeout/cancelled）、默认 "running"。
  currentUrl、message blank → @default("")。errors/events 默认 "[]"。
  maxPages/timeoutSeconds/pagesDone/elementsDone 均 IntegerField 带默认值，照译。
  finishedAt null → DateTime?。

## perf

### PerfRun
- kind 用类属性 KIND choices、无默认值 → 必填 + 注释；status 类属性 STATUS choices
  默认 "running"。config/metrics 默认 "{}"、breaches 默认 "[]"。note blank → @default("")。
  defect related_name=perf_runs（注意：这是 Defect 侧的反向名 perfRuns，与
  PerfRun.createdBy 在 User 侧的反向同名但分属不同模型，不冲突）。
  createdBy 无 related_name → User.perfRuns。ordering 丢弃。

## secscan

### SecurityRun
- engine 类属性 ENGINE choices、无默认值 → 必填 + 注释；status 类属性 STATUS 默认 "running"。
  findings/newFindingKeys/defectCodes 默认 "[]"。note blank → @default("")。
  aiSummary（TextField blank）、aiModel（CharField blank）→ @default("")；
  aiAnalyzedAt null → DateTime?。createdBy 无 related_name → User.securityRuns。
  ordering 丢弃。

### SecBaseline
- updatedBy 字段名不是 createdBy：FK 列译 updatedById，反向 User.updatedSecBaselines
  （无 related_name，按「模型语义」命名而非机械的模型名复数——本 schema 唯一一处，
  因字段本身叫 updated_by）。engine 无 choices（与 SecurityRun 的 ENGINE 不同，
  这里 Django 就是裸 CharField）。keys 默认 "[]"。@@unique([projectId, engine])。

## chaos

### ChaosRun
- toxicType 类属性 TOXIC choices、无默认值 → 必填 + 注释；status 类属性 STATUS
  默认 "running"。params/expectation/observed 默认 "{}"。note blank → @default("")。
  createdBy 无 related_name → User.chaosRuns。ordering 丢弃。

## pipeline

### PipelineRun
- project FK on_delete=CASCADE、related_name=pipeline_runs → Project.pipelineRuns。
  name CharField 有 default=""（非 blank）→ @default("")。status 类属性 STATUS choices
  默认 "running"。config/stages/summary 为 JSONField(default=dict/list/dict) →
  Json @default("{}") / @default("[]") / @default("{}")（dev-sqlite 变体按惯例去默认）。
  verdict CharField blank+default="" → @default("")；aiBrief TextField blank →
  String @default("")（与 SecurityRun.aiSummary 同口径）；aiModel CharField blank+default=""
  → @default("")。createdBy null+blank、SET_NULL、related_name=pipeline_runs →
  User.pipelineRuns。startedAt/finishedAt null → DateTime?。
  Meta.ordering=["-created_at"] 按惯例丢弃，查询层补 orderBy createdAt desc + id desc。

### SupervisorBrief
- project FK CASCADE、related_name=supervisor_briefs → Project.supervisorBriefs。
  pipelineRun FK null+blank、SET_NULL、related_name=briefs → PipelineRun.briefs。
  content TextField 无默认 → 必填 String。model CharField blank+default="" → @default("")。
  source 类属性 SOURCE choices 默认 "manual"。createdBy null+blank、SET_NULL、
  related_name=supervisor_briefs → User.supervisorBriefs。ordering 同上丢弃、查询层补。
