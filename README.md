# Automated Testing Platform

**Give it your code, UI, requirements and environment — it runs the whole
testing loop by itself: parse → discover → generate → execute → defects →
report.**

An open-source, full-stack platform that turns requirements into
executable tests, runs them, files the bugs it finds, and tells you whether
the build is shippable. Built by a solo developer (ex-software-tester) as a
working tool for real projects, not a demo.

## What it does

- **Requirements → test cases → bugs, fully traceable.** Import Word / PDF /
  text requirements; the platform splits them into items, and every
  requirement, test case, bug and generated script is versioned. Change a
  requirement and it runs impact analysis and regenerates the affected cases.
- **One-click test-code generation.** Cases become runnable pytest or
  Playwright code (Python and TypeScript), editable and debuggable online,
  with static gates before anything is saved (must compile, must contain
  assertions, no hard-coded waits).
- **One-click full pipeline.** A single "🚀 Full Test" run chains eight
  stages — environment check, case prep, codegen, execution, API fuzz,
  security scan, performance check, chaos drills — then auto-verdicts
  pass / conditional pass / fail and writes a full report, with an
  **AI test-supervisor brief** (verdict, key numbers, main risks, next steps).
- **API discovery & contract safety.** Discovers APIs from OpenAPI, source
  or Postman; snapshots contracts and flags breaking changes by name;
  Schemathesis fuzzing turns 5xx responses into bugs automatically.
- **Security, five engines.** ZAP (dynamic), Semgrep (source audit),
  OSV-Scanner (dependencies), Gitleaks (secrets), Nuclei (exposure /
  misconfig) — deduplicated, baselined, only *new* high-severity findings
  auto-file defects.
- **Performance & reliability.** k6 load tests (p95 + error-rate thresholds),
  Lighthouse budgets, Toxiproxy fault injection, flaky-test detection.
- **Exploratory & data-driven.** Mutation / boundary / pairwise API probing,
  schema-derived data assertions, Appium drivers (Android / iOS / Windows /
  macOS), and a capability audit that honestly reports what the platform
  can and cannot do for each project.
- **Evidence-first AI assistant.** A read-only assistant answers from a
  per-project evidence pack (open defects, recent runs, coverage gaps) and
  refuses to answer when there is no evidence.

## Architecture

```
Vue 3 + Vite frontend (:5173)
        │ REST (token auth)
Django 4 backend (:8000) ── SQLite (dev) / MySQL (prod)
        ├── TypeScript Playwright runner (:8931)
        ├── External engines: ZAP, Semgrep, OSV, Gitleaks, Nuclei, k6, Lighthouse, Toxiproxy
        └── Local LLM via magpie proxy (optional, falls back to rules)
```

The backend is being migrated to full TypeScript (NestJS + Prisma +
PostgreSQL) via the strangler pattern: the TS runner and crawler are done,
the NestJS backend mirrors the Django API contract, and switching back is a
one-line change.

## Quickstart

```bash
# Production shape (MySQL + Redis + MinIO)
docker-compose up -d

# Development
cd backend && python manage.py runserver   # :8000
cd frontend && npm run dev                 # :5173
cd runner && npm run dev                   # :8931
```

See `docs/` for environment setup, Appium drivers, assertion generation,
exploratory testing, capability audit and production hardening.

## Status

Actively developed. The Django backend and TS runner are at parity; the
effectiveness benchmark was measured on a real project (bili-music, 112
historical defects). App real-device verification and external defect-system
integrations are still in progress.

---

*（以下为原有中文详细手册，保持不变）*

# 全自动智能测试平台 platform

> 本地路径（Steven 本机 Mac）：`/Users/mac/projects/platform` · GitHub：https://github.com/zimo-gitbase/platform
> 本机环境（2026-11-14 实测）：MacBook Pro（M1 Pro / arm64）· macOS 15.7.7 · Homebrew 已装（`/opt/homebrew/bin/brew`）· Docker Desktop 与 Google Chrome 已装 · Node 在 `/usr/local/bin/node`
> 最后更新：2026-11-14

---

## 1. 产品说明

你只需提供原材料——项目代码、Web/App UI、需求资料、环境配置——平台在授权与安全边界内自动完成整条闭环：

**解析 → 环境 → 发现 → 生成 → 编排 → 执行 → 缺陷 → 修复提示 → 报告**

核心能力：

- **需求管理**：Word/PDF/文本导入，自动拆分为需求条目（大模型语义拆分，失败回退规则版）；需求升版自动做变更影响分析。
- **三向追溯**：需求 ↔ 测试用例 ↔ BUG 全程可追溯；需求、用例、BUG、测试代码全部带版本管理。
- **用例与代码生成**：用例一键生成自动化代码（接口 pytest / UI Playwright Python 版与 TypeScript 版），可在线查看、编辑、调试，并可恢复任意历史版本；生成物先过静态门禁（编译检查 + 断言存在性 + 禁硬编码等待）才落版。
- **接口发现**：从 OpenAPI / 源码 / Postman 自动发现接口资产；契约快照与破坏性变更告警（接口删除、字段删除、字段类型改变会点名受影响用例）；Schemathesis 属性化 Fuzz 自动生成边界/异常输入，揪出的 5xx 自动建 BUG。
- **元素库自动抓取**：Playwright 驱动自动登录、逐页点击探索，生成带截图、坐标、区域与语义说明的元素库；同页多状态按网址分组管理。
- **测试计划与定时回归**：计划编排、定时执行（调度器每分钟检查到期计划）；执行失败按指纹去重自动建 BUG（免审批、记审计）。
- **兼容矩阵**：TS 用例可按 Chromium / Firefox / WebKit 三引擎 + iPhone / Pixel / iPad 视口组合执行，明细分引擎展示（注：引擎 ≠ 品牌浏览器）。
- **性能检查**：k6 协议级压测（p95 + 错误率双阈值，平台复核判定，VU ≤ 200、时长 ≤ 300 秒）；Lighthouse 前端性能预算（性能分 / LCP / CLS / TBT）；未达标自动建性能缺陷。
- **深度安全扫描**：ZAP 基线（动态）、Semgrep（源码审计）、OSV-Scanner（依赖漏洞）、Gitleaks（密钥泄露，只存规则与位置、绝不落库密钥原文）、Nuclei（受控模板，只跑 exposure/misconfig/config/exposed-panel、限速 30/s）；统一指纹去重 + 安全基线，只有「新增高危」自动建缺陷。页面明示：扫描无发现 ≠ 安全，业务逻辑/越权类问题扫描器查不到。
- **故障演练**：基于 Toxiproxy 的延迟 / 限速 / 超时 / 切片故障注入，只在白名单目标与沙箱/临时环境执行，演练后代理必然清理。
- **临时环境配方**：docker-compose 配方校验后以项目命名空间一键 up/down 拉起临时被测环境。
- **测试数据工厂**：按策略批量造数、清理与复用。
- **报告中心**：执行趋势（近 14 天）、Flaky 翻转检测（同用例同版本既过又败打标，仍执行、失败不自动建 BUG、绝不改判通过）、追溯矩阵导出。
- **环境自检**：平台依赖缺失时自动补齐（`PLATFORM_AUTOFIX=1`）；正式登录（Token 鉴权，令牌只存 SHA-256）。
- **大模型接入**：经本机 magpie 代理（`http://127.0.0.1:3425/v1`）做需求拆分与语义升级，API Key 只存项目根目录 `.env`，不进代码、不进仓库；代理不可用时自动回退规则版。
- **AI 助手（全局只读问答）**：顶栏入口、右侧抽屉，绑定当前项目。助手的数据来自服务端按项目强制隔离拼装的「证据包」（总览、未关闭缺陷、最近执行与失败、Flaky、需求覆盖缺口、最近安全/性能结果），回答必须带实体编号、数字只来自证据包、无证据明确拒答；**只读**，不建单、不改数据、不触发执行（写操作不在一期范围，调研结论见 research_notes/ai-assistant-in-test-platform 报告）。场景内的单对象 AI（如安全发现 AI 分析、缺陷修复建议）仍走各页面内嵌按钮，与助手分工：单对象处理用内嵌，跨对象追问用助手。
- **一键全流程 + AI 测试主管**（2026-11-15 新增，双后端同步实现）：左侧导航「🚀 全流程测试」把八个阶段按序串行编排——环境自检 → 需求与用例准备（可自动补生成缺失用例）→ 代码生成（可自动补）→ 执行测试计划（指定计划或自动组建全部用例）→ 接口 Fuzz → 安全扫描（五引擎勾选）→ 性能检查（k6）→ 故障演练；后台线程运行、页面轮询进度，单阶段失败隔离不中断。跑完按规则自动裁决结论（通过 / 有条件通过 / 不通过，依据写入报告：执行失败、安全新增高危、性能未达标、阶段失败 → 不通过；Flaky、新增中危、性能 breaches、覆盖缺口、Fuzz 失败、故障未达预期 → 有条件通过；环境自检异常只展示不入裁决），生成总报告（页面内查看、HTML 打开、Markdown 下载，含关键指标、阶段明细、本轮新建缺陷清单），并由 **AI 测试主管** 出简报（固定四段：结论能否发布 / 关键数据 / 主要风险 / 建议下一步；大模型不可用时自动降级为同结构规则版）。不跑全流程也可随时单独生成项目简报。配置表单按项目存浏览器本地，下次自动带出。
- **安全边界（硬性）**：扫描/压测/故障注入只打项目白名单（`allowed_hosts`）内的自有目标或本机/私有地址；缺陷提交免审批但全程记审计。

暂缓/未做：外部缺陷系统对接（未配置时接口返回 409）、Docker 生产形态与 Appium 真机执行待本机实跑验证、设备云订阅未接入。

### 2026-11-20 新增能力

> 以下九项均已落地在 Django 后端（`backend/`），测试与实跑口径见 `docs/` 同名文档；`api/` TS 新后端尚未同步移植（与 7.7 节同一口径，切到新后端前需另做一轮移植）。页面端口按 3 节：前端 `127.0.0.1:5173`、后端 `127.0.0.1:8000`。

1. **环境准备（执行机 OS 切换 + Windows 可复制命令 + 地址测连通）**
   是什么：「环境准备」页顶部新增**执行机 OS** 选择（自动 / Windows / macOS / Linux），在 Mac 上也能查 Windows 侧需要什么，页面同时显示「实际执行机 OS」与「正在查看的指导 OS」；Windows 的 Android / Windows 桌面安装命令已补成可直接复制；新增 **TS 执行服务** 卡片（探 `EXECUTOR_TS_URL`，远程只改这个地址）；**Appium 地址** 输入框填 `http://<host>:4723` 后点「测连通」。只检测与给命令，**不自动安装**；缺环境时执行请求明确 409，不伪造结果。
   入口：页面 `/environment/:projectId`；API `GET /api/projects/<id>/environment-check?os=windows&appium_url=http://127.0.0.1:4723`。
   详见 `docs/environment-setup.md`。

2. **Appium 执行驱动（Android / iOS / Windows / macOS）**
   是什么：内置 W3C WebDriver 客户端（`apps/executions/appium.py`，无额外 SDK），按 capabilities 执行——`GET /status` 探活、`POST /session`（平台默认 caps 合并自定义 caps）、元素查找/点击/输入/取文本/截图/取源码、`DELETE /session`；步骤动作为 `find_click` / `find_send_keys` / `find_text_contains` / `find` / `screenshot` / `page_source` / `sleep`。默认 caps：android → UiAutomator2、ios → XCUITest、windows → Windows、macos → Mac2。`platform_run` 里出现 `appium_url` 或 `driver=appium` 即走 Appium，否则走本地驱动（macOS AppleScript）。证据含会话 id、caps、每步输出、截图路径，失败自动建缺陷。**真实设备必须有 Appium，平台不伪造结果**：`/status` 不通 → 409，不产生执行记录。
   入口：页面 `/testcase/:id`（用例详情「平台执行」）/ `/environment/:projectId`；API `POST /api/testcases/<id>/run-platform`（body 带 `{"driver":"appium","appium_url":"...","platform":"android","capabilities":{...},"steps":[...]}`）。
   详见 `docs/appium-driver.md`。

3. **自动数据断言（schema + 需求 → 断言候选）**
   是什么：从真实 schema（数据库 introspection / Prisma / SQL / Django models）**与需求文本**推导可执行的数据断言，写入用例 `test_data.data_checks` 并在执行时自动跑。规则侧按列名/类型/命名约定生成「违规查询」（结果为空 = 通过）：主键非空唯一、`*_id` 外键指向父表、金额数量不为负、必填文本非空，跳过 password/secret/token 等敏感列；AI 侧把需求约束写成 SQL 后**强校验**（只读 SELECT/WITH、单条、表必须在 schema 内），不合格进 `rejected` 并给原因，绝不写入。应用时写入用例新版本（保留审计、同 SQL 去重）。
   入口：页面 `/testcase/:id`（数据断言面板）；API `POST /api/projects/<id>/assertions/generate`（候选）→ `POST /api/testcases/<id>/assertions/apply`（应用）→ `POST /api/testcases/<id>/assertions/run`（立即只读执行，失败建 BUG）。**未配置被测库 DSN 返回 409**（配置错误，不记为用例失败、不建 BUG）。
   详见 `docs/assertion-generation.md`。

4. **探索式测试（变异 / 边界 / 必填缺失 / pairwise）**
   是什么：不靠人写用例，从已发现契约派生场景向真实服务发请求，主动撞校验缺失与 5xx——基线合法请求 + 单字段变异（空串/超长/特殊字符/脚本/错类型/负数/超大/空值/非法邮箱·手机号·URL）+ 必填缺失（query/body）+ pairwise（最多 4 字段）。分类 `ok/rejected/accepted/crash/timeout/error`：**crash(5xx)/timeout/error 自动建 BUG**（标题指纹去重），`accepted` 只记可疑不建单。安全边界：目标必须在项目**白名单**/本机/内网，场景上限 120，无 base_url 不执行。
   入口：页面 `/testcase/:id`（「探索式测试」面板：选接口/策略 → 预览 → 执行）；API `POST /api/projects/<id>/exploratory/plan`、`POST /api/projects/<id>/exploratory/run`、`GET /api/projects/<id>/exploratory/run`、`GET /api/exploratory-runs/<id>`。
   详见 `docs/exploratory-testing.md`。

5. **需求变更自动再生（升版 → 新版本 → 待复核 → 挂接新版本）**
   是什么：需求升版默认 `auto_regen=true`，升版后立即对每个关联用例生成新版本；先 `difflib` 对比当前版与上一版，无实际变更（仅空白/格式）不重生成；AI 可用时产出修订后的步骤/前置条件并做结构强校验，不可用时用**真实 diff 行**追加「验证变更点 / 确认移除行为」步骤，不编造接口。写入用例**新版本**（旧版保留）、`test_data.regen` 记需求版本与差异行、用例状态置 `needs_review`，并建立需求新版本 ↔ 用例新版本的挂接。
   入口：页面 `/requirement/:id`（升版后自动触发）；API `POST /api/requirements/<id>/regenerate`（可选 `use_llm`）。
   详见 `docs/regen-and-scenarios.md`。

6. **高阶场景生成（业务流 → 多步骤 + request_chain）**
   是什么：输入最近一份业务流模型（实体关系 + 状态语义 + 接口），每条流生成一条多步骤用例：准备前置数据 → 调用入口接口 → 按 transitions 执行状态变更（带 METHOD/path）→ 补充验证 → 最终状态与关联数据校验；`test_data.request_chain` 保存真实接口链；标签 `scenario` + `platform:api`，状态 draft。**只使用业务流里真实存在的接口**：没有可执行接口（纯实体推断流）→ 跳过并给原因，不生成空壳用例；按标题去重。
   入口：页面 `/knowledge/:projectId`（「业务流 / 状态机」卡：先「AI 生成业务流」，再「生成高阶场景」）；API `GET|POST /api/projects/<id>/scenarios/generate`。
   详见 `docs/regen-and-scenarios.md`。

7. **能力自评页（支持 / 部分 / 缺口 + 下一步）**
   是什么：回答「平台对当前这个项目到底能做什么、缺什么、下一步做什么」，汇总四类真实证据——知识资产（需求/接口/数据模型/代码地图/元素库）、执行能力（pytest、`EXECUTOR_TS_URL/health`、osascript、Appium `/status`）、适配能力（技术栈画像 → 能力矩阵，无适配器即缺口）、质量闭环（用例/执行历史/发布门禁），输出 `rows[]`（area/name/status/detail/next_action/evidence）、`summary`（支持/部分/缺口/覆盖率）与 `next_actions`。每项都带证据来源，探测失败标 partial/missing，缺就是缺。
   入口：页面 `/capability/:projectId`（质量结论 → 能力自评，可重新探查）；API `GET /api/projects/<id>/capability-audit`。
   详见 `docs/capability-audit.md`。

8. **效果基准页（历史缺陷代理召回）**
   是什么：历史缺陷可检测性基准，**代理口径**（页面明示）：关联召回（挂了用例）、断言召回（用例有可执行断言）、可复现（有代码产物且执行过）；结果**按缺陷来源分组**（执行失败 / 安全扫描 / Fuzz / 其他）。真实召回需要故障注入，平台不改业务代码，因此不把代理指标冒充召回结论。bili-music 实测：112 条缺陷中执行失败类 6 条 100% 有链路+断言，安全扫描类 98 条无用例挂接，总代理召回 5.4%。
   入口：页面 `/effectiveness/:projectId`（质量结论 → 效果基准）；API `GET /api/projects/<id>/effectiveness`。
   详见 `docs/production-hardening.md`。

9. **生产化加固（加密 DSN、项目隔离、调度锁、备份/清理）**
   是什么：① 凭据加密——`Project.db_url` 与知识库 `sources.db_path` 改为 Fernet 加密字段（`enc:v1:` 前缀，历史明文可平滑读，迁移 0016），展示时 `mask()` 保留协议/主机、隐藏账号密码，DSN 仍可被只读断言正常使用；② 多项目隔离——中间件 `apps/core/isolation.py` 校验项目/用例/需求/缺陷/产物/结果/计划的成员关系，非成员 API 403，项目列表按「owner 或成员」过滤，`PLATFORM_ENFORCE_PROJECT_ISOLATION=0` 可关（默认开），迁移 0017 把既有用户补为存量项目成员；③ 调度锁——`SchedulerLock` DB 行锁 + TTL，多实例不会重复跑计划；④ 备份/清理——`backup` 与 `prune_runs` 两个管理命令。
   入口（命令，在 `backend/` 下用 `.venv/bin/python manage.py` 执行）：
   ```bash
   python manage.py backup --keep 7 [--dry-run]     # SQLite 快照到 PLATFORM_BACKUP_DIR（默认 backend/backups/）；PG/MySQL 走 pg_dump/mysqldump，缺工具明确报错
   python manage.py prune_runs --days 30 [--dry-run] # 删过期执行记录与 media/evidence/run-* 证据目录
   ```
   详见 `docs/production-hardening.md`。

---

## 2. 系统架构

```
┌────────────────────────────────────────────────────────────────┐
│ 前端 Vue 3 + Vite + Pinia + Element Plus        :5173          │
│ 工作台 / 接口发现 / 测试计划 / 元素库 / 数据工厂 / 追溯矩阵     │
│ 测试报告 / 安全扫描 / 性能检查 / 故障演练                      │
└──────────────────────────┬─────────────────────────────────────┘
                           │ REST（Token 鉴权）
┌──────────────────────────▼─────────────────────────────────────┐
│ 后端 Django 4（Python）                          :8000         │
│ apps: core / projects / requirements_mgmt / testcases /        │
│       traceability / codegen / defects / executions /          │
│       elements / perf / secscan / chaos                        │
│ 开发库 SQLite（WAL）；生产 MySQL 8（docker-compose）            │
└───┬──────────────┬──────────────┬──────────────┬───────────────┘
    │              │              │              │
    ▼              ▼              ▼              ▼
┌─────────┐  ┌───────────┐  ┌────────────┐  ┌──────────────────┐
│ TS 执行 │  │ 外部测试  │  │ magpie LLM │  │ 浏览器插件        │
│ 服务    │  │ 引擎子进程│  │ 代理       │  │ extension/ (MV3)  │
│ runner/ │  │ (tools/)  │  │ :3425      │  │ 元素采集入口      │
│ :8931   │  │ 见第 4 节 │  │ 失败回退   │  └──────────────────┘
│Playwright│  └───────────┘  │ 规则版     │
│ Test TS │                 └────────────┘
└─────────┘
调度：start-scheduler.sh 每 60 秒检查到期计划（定时回归）
生产形态：docker-compose（MySQL :3306 / Redis :6379 / MinIO :9000, 控制台 :9001）
```

技术栈现状与路线：

- 现行：Django + Vue 3 前端（保留）+ Python 执行 + TS 执行服务（runner，栈迁移第一步、第二步已完成）。
- 2026-11-14 已放开技术栈限制，目标架构为全栈 TypeScript（Playwright Test TS 执行层、NestJS 后端、PostgreSQL、BullMQ + Redis），按绞杀者方式分步迁移：第 1 步 TS 执行服务、第 2 步爬虫移植 TS 已完成；第 3 步后端移植已启动（2026-11-14），第 4 步前端改指退役 Django 待第 3 步全部域迁完。
- 第 3 步（已完成，2026-11-14）：新后端 `api/`（NestJS 10 + Prisma 6，默认端口 8002，与 Django 并行、互不干扰）；全部 36 个 Django 模型 + User 已译为 Prisma schema（`api/prisma/schema.prisma`，翻译判断记录在同目录 `MAPPING.md`，含 7 个模型的排序需在查询层补 orderBy）。七个增量按域迁完全部功能并逐域与 Django 契约对等（路径/返回体/状态码/报错文案一致）：登录鉴权 + 项目、需求/用例/追溯/缺陷、代码生成/执行/计划/报告、元素库与抓取（TS 优先/Python 回退双路）、接口发现/契约/Fuzz/环境配方/环境自检/基础安全扫描、AI 助手、性能/安全五引擎/AI 分诊/基线、故障演练。密码哈希沿用 Django 的 pbkdf2_sha256 格式、双向互验通过，迁用户数据不用重置密码。前端覆盖审计：前端实际调用的 59 条路径在新后端 100% 覆盖（新后端共 61 条路由）。数据迁移脚本与切换/回滚方式见第 5 节。2026-11-15 追加：一键全流程 + AI 测试主管已同步移植到新后端（Prisma 新增 PipelineRun/SupervisorBrief 两模型，新后端共 66 条路由；切到新后端时先 `npx prisma db push` 增表，数据迁移脚本会自动带上这两张新表的数据）。
- 抓取执行体（第二步）：元素自动抓取优先经 runner 的 TS 爬虫（`POST /crawl`，与本地 Python 爬虫同一 JSONL 事件协议与入库契约，产出逐项比对一致）；基地址复用 `EXECUTOR_TS_URL`（或单独设 `CRAWLER_TS_URL`），runner 未运行/不可达时自动回退本地 Python 爬虫，任务进度里会标注走的是哪条路。

目录：

- `backend/` Django 工程与 apps
- `frontend/` Vue 3 控制台
- `runner/` TypeScript 执行服务（Playwright Test）
- `extension/` 浏览器插件（Manifest V3）
- `tools/` 外部测试引擎二进制（按引擎分子目录，见第 4 节）
- `docs/` 决策与设计文档

---

## 3. 环境地址

| 服务 | 地址 | 说明 |
|---|---|---|
| 前端控制台 | http://127.0.0.1:5173 | `cd frontend && npm run dev` |
| 后端 API | http://127.0.0.1:8000 | 健康检查 http://127.0.0.1:8000/api/health/ |
| TS 执行服务 runner | http://127.0.0.1:8931 | 健康检查 `GET /health`（免鉴权）；后端以 `EXECUTOR_TS_URL` 指向它 |
| magpie 大模型代理 | http://127.0.0.1:3425/v1 | 本机代理，Key 在项目根 `.env` |
| ZAP 守护进程 | http://127.0.0.1:8090 | 可用 `ZAP_URL` 覆盖；`ZAP_API_KEY` 可选 |
| Toxiproxy API | http://127.0.0.1:8474 | 可用 `TOXIPROXY_URL` 覆盖；守护未运行时平台按二进制自动拉起 |
| MySQL（生产） | 127.0.0.1:3306 | 仅 docker-compose 生产形态 |
| Redis（生产） | 127.0.0.1:6379 | 仅 docker-compose 生产形态 |
| MinIO（生产） | 127.0.0.1:9000 / 控制台 :9001 | 仅 docker-compose 生产形态 |

关键环境变量（后端进程）：

| 变量 | 用途 |
|---|---|
| `EXECUTOR_TS_URL` / `EXECUTOR_TS_TOKEN` | TS 执行服务地址 / 可选 Bearer 令牌 |
| `PLATFORM_AUTOFIX=1` | 环境自检发现缺失时自动补齐 |
| `PLATFORM_AUTH_REQUIRED` | `1` 正式登录（默认）；`0` 临时免登录（仅本地调试） |
| `DB_ENGINE` | `sqlite`（开发默认）/ `mysql`（生产） |
| `K6_BIN` / `LIGHTHOUSE_BIN` / `CHROME_PATH` | 性能引擎路径覆盖（设置即权威） |
| `SEMGREP_BIN` / `OSV_SCANNER_BIN` / `GITLEAKS_BIN` / `NUCLEI_BIN` / `NUCLEI_TEMPLATES` | 安全引擎路径/模板目录覆盖 |
| `SCHEMATHESIS_BIN` | Fuzz 引擎路径覆盖 |
| `TOXIPROXY_BIN` / `TOXIPROXY_URL` | 故障演练引擎路径 / 守护地址 |

---

## 4. 安装依赖（含安装地址）

引擎查找顺序统一为：**环境变量（设置即权威）→ `platform/tools/<引擎>/` → 系统 PATH**。所以每项依赖二选一即可：用 Homebrew/pip 装进系统，或把二进制放进 `tools/` 对应目录。本机是 Apple 芯片（arm64），下载一律选 **darwin / macOS arm64** 版。

从 GitHub 下载的二进制放好后统一补两句（加执行权限 + 去隔离标记）：

```bash
chmod +x <文件>
xattr -d com.apple.quarantine <文件>
```

### 4.1 基础运行时

| 依赖 | 用途 | 安装地址 / 方式 | 状态 |
|---|---|---|---|
| Python 3.12 | 后端 | https://www.python.org/downloads/ 或 `brew install python@3.12` | 已在用（start-dev.sh 自动建 `backend/.venv`） |
| Node.js | 前端 / runner / Lighthouse | https://nodejs.org/ 或 `brew install node` | 已装（`/usr/local/bin/node`） |
| Homebrew | 包管理 | https://brew.sh/ | 已装 |
| Docker Desktop | ZAP 守护 / 临时环境配方 / 生产形态 | https://www.docker.com/products/docker-desktop/ | 应用已装；命令行没进 PATH 时打开一次 Docker 应用即注册 |

后端 Python 依赖（`backend/requirements.txt`）：Django、requests、pytest，由 `start-dev.sh` 自动安装，无需手动处理。生产额外依赖在 `backend/requirements-prod.txt`（mysqlclient / celery / redis / gunicorn）。

### 4.2 性能引擎

| 依赖 | 安装地址 | 放置 / 命令 | 状态 |
|---|---|---|---|
| k6 v0.54.0（已实测对版） | 发布页 https://github.com/grafana/k6/releases ；直下 arm64：https://github.com/grafana/k6/releases/download/v0.54.0/k6-v0.54.0-macos-arm64.zip （Intel 选 macos-amd64） | 解压后把 `k6` 放 `tools/k6/k6`；或 `brew install k6` | ✅ 已放好（`tools/k6/k6`） |
| Lighthouse | 不是二进制下载：在 `tools/lighthouse/` 执行 `npm install`（该目录已有 package.json，依赖 https://www.npmjs.com/package/lighthouse ） | `cd /Users/mac/项目/platform/tools/lighthouse && npm install` | ✅ 已装（2026-11-14 核实，node_modules 与 .bin/lighthouse 在位） |
| Chrome / Chromium | https://www.google.com/chrome/ | 系统 Chrome 已装，平台自动识别（也兼容 Playwright 的 Chromium 缓存）；或用 `CHROME_PATH` 指定 | ✅ 已装 |

### 4.3 安全引擎

| 依赖 | 安装地址 | 放置 / 命令 | 状态 |
|---|---|---|---|
| Semgrep | https://pypi.org/project/semgrep/ | 二选一：`brew install semgrep`，或装进后端虚拟环境（见 4.5 的 pip 方式） | ⬜ 待装 |
| OSV-Scanner | https://github.com/google/osv-scanner/releases （选 `osv-scanner_darwin_arm64`） | 改名为 `osv-scanner` 放 `tools/osv-scanner/osv-scanner`；或 `brew install osv-scanner` | ✅ 已装（2026-11-14 核实；文件夹曾误拼 osv-scannr，已改回） |
| Gitleaks | https://github.com/gitleaks/gitleaks/releases （选 `gitleaks_*_darwin_arm64.tar.gz`） | 解压后把 `gitleaks` 放 `tools/gitleaks/gitleaks`；或 `brew install gitleaks` | ✅ 已装（2026-11-14 核实） |
| Nuclei | https://github.com/projectdiscovery/nuclei/releases （选 `nuclei_*_macOS_arm64.zip`） | 解压后把 `nuclei` 放 `tools/nuclei/nuclei`；或 `brew install nuclei`；**装后必跑一次** `nuclei -update-templates` 下载模板库（模板仓 https://github.com/projectdiscovery/nuclei-templates ，默认落到 `~/nuclei-templates`，平台按此查找） | ✅ 二进制 v3.11.1 与模板库均已落地（2026-11-14 核实；模板为手动拷入 ~/nuclei-templates，http/dns/ssl 等目录齐全） |
| ZAP | https://www.zaproxy.org/download/ （桌面版） | 推荐 Docker 方式（Docker 已装）：`docker run -d --name zap -p 8090:8090 ghcr.io/zaproxy/zaproxy:stable zap.sh -daemon -port 8090 -host 0.0.0.0 -config api.disablekey=true -config 'api.addrs.addr.name=.*' -config api.addrs.addr.regex=true`（**必须带 api.addrs 放行参数**：宿主机请求经 Docker 网关 192.168.65.1 进入，ZAP 默认只许 127.0.0.1，不带会被日志 WARN not permitted 并断开连接，宿主机 curl 表现为 Empty reply） | ✅ 已跑通并完成首次实扫（2026-11-14：带 api.addrs 放行参数重拉后，对 `host.docker.internal:3008` 扫出 6 条告警——中危 2 / 低危 3 / 资讯 1，均为缺失安全响应头类，无高危） |

### 4.4 故障演练引擎

| 依赖 | 安装地址 | 放置 / 命令 | 状态 |
|---|---|---|---|
| Toxiproxy | https://github.com/Shopify/toxiproxy/releases （选 `toxiproxy-server-darwin-arm64`） | 改名为 `toxiproxy-server` 放 `tools/toxiproxy/toxiproxy-server`；或 `brew install toxiproxy`。无需手动启动，平台演练时自动拉起守护 | ✅ 已装（2026-11-14，11.3MB） |

### 4.5 接口 Fuzz 与环境配方（pip，装进后端虚拟环境）

```bash
cd /Users/mac/项目/platform/backend
source .venv/bin/activate
pip install schemathesis pyyaml
```

| 依赖 | 安装地址 | 用途 | 状态 |
|---|---|---|---|
| Schemathesis | https://pypi.org/project/schemathesis/ | 接口 Fuzz（Discovery 页「接口 Fuzz」卡） | ✅ 已装 4.33.4（后端 .venv，2026-11-14 核实） |
| PyYAML | https://pypi.org/project/PyYAML/ | 临时环境配方的 compose 解析（缺它会明确报错） | ✅ 已装 6.0.3（后端 .venv，2026-11-14 核实） |

### 4.6 TS 执行服务（runner）

```bash
cd /Users/mac/项目/platform/runner
npm install
npx playwright install chromium   # 兼容矩阵还要 firefox / webkit 时一并装
```

Playwright 浏览器由上面命令从 https://playwright.dev/ 自动拉取。

---

## 5. 启动与重启说明

日常启动（三个终端，缺一不可的部分已注明）：

```bash
# 终端 1：后端（启动自动跑数据库迁移）
cd /Users/mac/项目/platform
EXECUTOR_TS_URL=http://127.0.0.1:8931 sh start-dev.sh
# 端口自动顺延：8000 被占用（多半是上一个后端没关）时自动改用 8001、8002…，
# 实际端口写入根目录 .backend-port，前端代理自动读取；前端已开着时重启一次 npm run dev 即可。
# 再也不要手动 kill 进程腾端口；想固定端口用 BACKEND_PORT=8000 sh start-dev.sh。
# runner 同理：8931 被占用自动顺延并打印实际端口，后端 EXECUTOR_TS_URL 按打印值填。

# 终端 2：TS 执行服务（起不来时只有 TS 用例/兼容矩阵不可用，Python 执行不受影响）
sh start-runner.sh        # 脚本内部会先 npm run build 再启动

# 终端 3：前端
cd /Users/mac/项目/platform/frontend && npm run dev

# 可选 终端 4：定时回归调度器（需要定时计划时才开）
sh start-scheduler.sh
```

已有本地虚拟环境升级到新分支后，也要安装新增依赖并运行迁移（不要删除 SQLite 数据库）。推荐重新执行 `sh start-dev.sh`；手动启动时，在 backend 目录执行：

```bash
.venv/bin/python -m pip install -r requirements.txt
DB_ENGINE=sqlite .venv/bin/python manage.py migrate --noinput
```

如果缺少 `tree_sitter_javascript`、`tree_sitter_typescript` 等源码分析依赖，普通项目与测试管理仍可启动；源码证据分析会返回可操作的依赖错误，而不是伪造分析结果。安装后重启后端即可恢复。

**软删除测试项目**：工作台 → 全部项目 → 对应行「删除」。项目所有者或系统超级管理员先预览隐藏范围；若有运行任务，点击「终止任务」，在独立确认框选择「同意终止」，平台执行受支持任务的终止及浏览器/预览关闭，重新检查。Fuzz 新执行器必须确认子进程退出；旧无执行器的残留运行记录可直接取消。其他协作式工作在安全检查点退出，不能自动停止的任务会明确阻止删除；Runner 不可达时不会伪造终止确认。然后用户另行输入项目标识确认软删除。项目及所属需求、用例、缺陷、版本、关联、执行数据和调度从正常查询中移除，原始记录、审计及项目标识仍保留于数据库；允许使用原项目标识创建全新项目。不删除源码、仓库或被测数据库。

启动后的使用流程（2026-11-20 补，只列与环境准备 / 断言 / 探索式 / 效果基准相关的最小步骤；`<id>` 换成实际项目 id）：

1. **环境准备**：打开 `/environment/<id>` → 选择执行机 OS（自动/Windows/macOS/Linux，只是指导视角，不改实际执行机）→ Appium 地址填 `http://<host>:4723` 点「测连通」→ 按提示装完点「重新检测」。命令行等价：`curl "http://127.0.0.1:8000/api/projects/<id>/environment-check?os=windows&appium_url=http://127.0.0.1:4723"`。缺环境时执行请求 409，先修环境再跑，不会出假结果。
2. **自动数据断言**：先在项目知识库里配被测库 DSN，再到 `/testcase/<id>` 点「自动生成断言」→ 勾选后应用（写入用例新版本）→ 点「执行数据断言」。**没配 DSN 会返回 409**（配置问题，不记用例失败、不建 BUG）。
3. **探索式测试**：同页「探索式测试（真实请求）」选接口/策略 → 预览场景 → 执行；目标必须在项目白名单内，5xx/超时自动建单。
4. **效果基准**：跑过一批执行后打开 `/effectiveness/<id>` 看历史缺陷代理召回（按来源分组，口径写在页面上——是代理指标，不是故障注入的真实召回）。

历史 TS 新后端说明（仅适用于仍包含 `api/` 与 `start-api.sh` 的旧开发分支；today 使用 Django，默认不会连接旧后端）：

```bash
# 前置：需要一个 PostgreSQL（Docker Desktop 起来后用 docker run -d --name platform-pg -e POSTGRES_USER=platform -e POSTGRES_PASSWORD=platform -e POSTGRES_DB=platform -p 5432:5432 postgres:16；或本机安装的 PG 均可）
cd /Users/mac/项目/platform/api
npm install                       # 首次
cp .env.example .env              # 按本机 PG 改 DATABASE_URL
npx prisma db push                # 首次（或 schema 变更后）把表结构同步到 PG
cd .. && sh start-api.sh          # 端口默认 8002、被占用自动顺延，实际端口写入项目根 .api-port；健康检查 http://127.0.0.1:8002/api/health/
# 可选：新后端的定时回归调度器（与 Django 的 start-scheduler.sh 二选一，勿同时开）
sh start-scheduler-api.sh         # 每 60 秒调用一次 api/dist/run-due-plans.js 执行到期计划
```

**前端切换到新后端**（覆盖审计已确认前端 59 条调用路径在新后端 100% 覆盖）：

```bash
# 1) 仅在包含旧 TS 后端的分支按上面启动（.api-port 由旧启动脚本写入）
# 2) 显式切换：cd frontend && PLATFORM_DEV_BACKEND=go npm run dev
# 回滚：停止旧前端进程，取消 PLATFORM_DEV_BACKEND，正常 npm run dev 即恢复 Django；残留 .api-port 会被忽略。
```

**存量数据迁移**（把 Django 现行库的数据搬到新后端的 PostgreSQL，保留全部 id 与密码哈希、免重置密码；已用真实数据做过往返验证：导出 → 装入 → 用迁过去的账号在新后端登录成功）：

```bash
# 1) 在 Django 还在正常用的情况下导出（用后端自己的 .venv；连的是 Django 当前在用的库）
cd /Users/mac/项目/platform/backend && .venv/bin/python ../api/scripts/dump_django.py > ../api/scripts/dump.json
# 2) 装入新后端（目标表必须为空；非空会拒绝、加 --force 才会先清空，慎用）；装入后自动校正 PG 的 id 序列
cd /Users/mac/项目/platform/api && DATABASE_URL=postgresql://platform:platform@127.0.0.1:5432/platform node scripts/load_dump.mjs scripts/dump.json
# 3) 启动新后端并删除项目根可能残留的旧 .api-port 后重跑 start-api.sh，前端按上面切换；先登录验证账号与项目数据无误，再日常使用
```

**什么时候需要重启：**

| 变更 | 需要的动作 | 不需要重启 |
|---|---|---|
| 后端代码更新（含新迁移） | 重启后端（终端 1 Ctrl+C 后重跑），迁移自动执行；前端刷新页面 | 不用重启 Mac |
| runner 代码更新（`runner/src/server.ts`） | 重启 runner；`start-runner.sh` 已含 `npm run build`，直接重跑即可 | — |
| 第 4 节新装了 pip 包（Semgrep/Schemathesis/PyYAML） | 装完重启一次后端，让后端进程带上新环境 | — |
| 第 4 节新放了 `tools/` 二进制或 brew 装了引擎 | **不用重启任何服务**，平台每次扫描/压测时现查现用；直接回页面重跑对应检查即可 | ✅ |
| ZAP | 守护是独立 Docker 容器，与平台启停无关；平台扫描时连不上会明确提示 | ✅ |
| 前端代码更新 | Vite 热更新，刷新页面即可 | ✅ |

生产形态（Docker + MySQL，尚待本机实跑验证）：根目录 `.env` 配好后 `sh start-prod.sh`。

---

## 6. 使用约定（Steven 决策，长期有效）

- 单人 Owner 全权；缺陷提交免审批（记审计、按指纹去重）。
- 表单不许要求手填内部 ID，一律下拉/自动带出。
- 角色/资产以用户提供的资料为源头；生成内容先入待审批，人工批准后才可用于后续生成。
- magpie 的 API Key 只存 Mac 项目根 `.env`，不写入本文档与任何代码文件。

## 7. 问题记录（2026-11-14 依赖安装实操中遇到）

### 7.1 ZAP：容器在跑、8090 能连，但 API 无应答（curl: (52) Empty reply）

- **现象**：`docker ps` 显示 zaproxy 容器 Up、端口已映射，但宿主机 `curl http://127.0.0.1:8090/JSON/core/view/version/` 返回 `curl: (52) Empty reply from server`，容器状态带 `(unhealthy)`；容器内 `docker exec ... curl` 同样无输出。
- **根因（日志实证）**：`docker logs` 有 `ZAP is now listening on 0.0.0.0:8090`（本体正常），同时反复 WARN `Request to API URL ... from **192.168.65.1** not permitted`。Docker Desktop 下宿主机请求经网关 192.168.65.1 进入容器，ZAP 的 API 来源白名单（`api.addrs`）默认只许 127.0.0.1，来源不在名单内会被直接断开连接——`(unhealthy)` 也是同一原因（镜像健康检查同理被拒）。
- **解决**：删旧容器，用带放行参数的命令重拉（第 4 节 ZAP 行已更新为此命令），并开启 no-key 模式与平台的无密钥调用方式匹配：

  ```bash
  docker rm -f zap            # 旧容器若是自动名，先 docker ps 查名字
  docker run -d --name zap -p 8090:8090 ghcr.io/zaproxy/zaproxy:stable zap.sh -daemon -port 8090 -host 0.0.0.0 -config api.disablekey=true -config 'api.addrs.addr.name=.*' -config api.addrs.addr.regex=true
  curl http://127.0.0.1:8090/JSON/core/view/version/   # 返回带版本号的 JSON 才算通
  ```

- **排查口径**：docker 容器 Up ≠ 服务可用；先看 `docker logs <容器> --tail 30`，再做宿主机与容器内两次 curl 对照。平台代码里「ZAP 不可达」的提示文案已同步为新命令。
- **不用 Docker 的替代路线**：平台只要求 `ZAP_URL`（默认 127.0.0.1:8090）上有一个 ZAP 守护进程，Docker 不是必需。装 ZAP 桌面版（官网下载 macOS 版）后用其自带脚本以守护模式启动，效果相同且 ZAP 就跑在宿主机上，扫本机应用时目标可直接写 `localhost`、无需 `host.docker.internal`（见 7.6）：

  ```bash
  /Applications/ZAP.app/Contents/Java/zap.sh -daemon -port 8090 -host 127.0.0.1
  ```

  Docker 路线的优势：免装 Java/桌面应用、环境隔离不污染系统、一行命令启停与重建、版本可固定、后台常驻不占桌面。代价就是 7.1/7.6 这两个 Docker 网络特有的小坑（均为一次性配置）。

### 7.2 Nuclei：`nuclei -update-templates` 只提醒过期、不下载模板

- **现象**：多次运行 `nuclei -update-templates` 只打印 `templates are outdated. Latest is v10.5.2` 就退出，`~/nuclei-templates` 被建出但一直为空。
- **原因**：非 brew 安装（直接下载解压二进制）时自带更新器没把模板真正拉下来。
- **解决（手动装模板，已落地）**：到 https://github.com/projectdiscovery/nuclei-templates/releases 下载与提示版本一致的 zip（如 v10.5.2），解压后把包内的 `http`、`dns`、`ssl`、`network`、`file` 等子目录直接拷进 `~/nuclei-templates`——注意不要多套一层文件夹（平台按 `~/nuclei-templates` 下的子目录查找）。当前状态：模板已就位 ✅。

### 7.3 Toxiproxy：下载页先看到的是 cli，不要下错

- **现象**：Shopify/toxiproxy 的 releases 资产列表默认先显示 `toxiproxy-cli-darwin-arm64`。
- **区别**：**cli** 只是给人手动操作用的客户端，平台不调用；平台要的是 **server**（守护进程，提供 8474 API 并实际转发流量、注入故障，平台演练时自动拉起）。
- **解决**：在发布页点 `Show all 42 assets` 展开全部，下载 `toxiproxy-server-darwin-arm64`，改名 `toxiproxy-server` 放 `tools/toxiproxy/`。当前状态：已就位 ✅。

### 7.4 xattr 报 `No such xattr: com.apple.quarantine` —— 无害，不用处理

- 给下载的二进制去隔离属性时若报这句，意思是文件本来就没有隔离属性（不是出错），直接跳过即可，文件照常可用。

### 7.5 工具目录名拼错平台会找不到：`osv-scannr` → `osv-scanner`

- **现象**：OSV-Scanner 的目录一度被拼成 `tools/osv-scannr`（少一个 e）。
- **规则**：平台对二进制引擎按固定路径查找——`tools/<引擎名>/<二进制名>`（如 `tools/osv-scanner/osv-scanner`、`tools/k6/k6`、`tools/gitleaks/gitleaks`、`tools/nuclei/nuclei`、`tools/toxiproxy/toxiproxy-server`），目录名或文件名差一个字都识别不到。已远程改回正确拼写 ✅。

### 7.6 ZAP 在 Docker 里扫宿主机上的应用：目标不能写 localhost

- **现象**：ZAP API 已通（能走到 accessUrl 一步）后，扫 `http://localhost:3008/` 报 `ZAP 扫描过程出错：500 ... /JSON/core/action/accessUrl?url=http://localhost:3008/`。
- **原因**：accessUrl 是 **ZAP 自己**去访问目标；ZAP 在容器里运行时，它的 `localhost` 指容器自身，而被测应用跑在 Mac 宿主机上，容器内访问宿主机的 `localhost:3008` 无人应答，ZAP 返回 500。
- **解决**：扫宿主机应用时目标改用 Docker 的宿主机别名：`http://host.docker.internal:3008/`。平台白名单已同步放行该别名（`host_allowed` 把 `host.docker.internal` 与 `localhost` 同等对待，均属本机范围）。注意区分两个方向：平台后端在宿主机上调 ZAP 用 `127.0.0.1:8090` 没问题；只有「容器里的 ZAP 反过来访问宿主机应用」这一步要换别名。

### 7.7 2026-11-19 验收修复（DeepSeek 全量验收，66 项中 4 未通过 + 3 部分）

- **追溯矩阵导出 404**：README 宣称的导出当时根本不存在。已补 `GET /api/projects/<id>/traceability/export`（CSV 下载，含孤儿缺陷段），矩阵页加「导出 CSV」按钮。
- **审计日志 0 条**：AuditLog 模型早有但无处写入。已补 `apps/core/audit.py` 的 `log_audit`，缺陷指派/状态变更/外部提交/修复建议刷新、Fuzz 取消与异常、安全聚合建单与基线忽略均记审计；新增 `GET /api/audit-logs?project_id=&action=&limit=` 查询。
- **缺陷详情 12–20 秒**：详情接口同步调 LLM。已改：详情立即返回规则版建议（实测 0.02 秒），大模型分析走「用大模型重新分析」按钮，结果缓存 24 小时（Defect 新增 fix_suggestion/fix_suggestion_at 字段，迁移 0002）。
- **Fuzz 找不到引擎时 500 + 僵尸记录**：subprocess.run 未捕获 FileNotFoundError。已包 OSError 兜底（记 error 不留 running），新增取消接口 `POST /api/projects/<id>/api-fuzz/<run_id>/cancel`（running → cancelled，终态不变）。
- **生成用例缺必填参数**：OpenAPI 的 required 参数与 requestBody 以前直接丢掉，生成用例 400。已补 DiscoveredApi.request_params（迁移 0007）+ 快照带参，py/ts 生成代码自动带上 query/path/header/body 必填参数。
- **引擎查找不含 venv**：新建 `apps/core/engines.py` 的 find_engine，顺序：环境变量 → platform/tools/ → backend/.venv/bin → sys.executable 所在目录 → PATH；k6/Lighthouse/Chrome/Semgrep/OSV/Gitleaks/Nuclei/Toxiproxy/Docker/Schemathesis 全部改走它。
- **阶段间健康门禁**：全流程里 execute_plan/perf/chaos 执行前先探活目标，探活失败则该阶段 skipped 并标注「已隔离，未产生执行结果」，不再产假失败；Fuzz 后也探活一次记入汇总。
- **缺陷风暴**：安全高危逐条建单（一次 OSV 27 + Gitleaks 70）。已改为按（引擎，规则，包名/规则）聚合建单，描述列出全部位置；新增批量忽略接口 `POST /api/projects/<id>/security-baseline/ignore`（指纹并入基线）；新增高危 ≥10 条阈值告警写进运行 note。
- **调度器可观测性**：新增 SchedulerHeartbeat（迁移 0003，心跳由 run_due_plans 每次循环写），`GET /api/scheduler/status` 如实报 running/最近检查/下次到期/到期未跑数；计划页顶部加状态条，未运行时直接提示启动命令。start-scheduler.sh 改为优先用 backend/.venv/bin/python。
- **同类扫查**：api.ts 重复的 `elements` 键已删（构建 Duplicate key 警告消除）；聚合标题去重改按「规则+组标签」前缀，避免复扫数量变化重复建单。
- 验证：后端全量 92/92 绿（含新增 26 个验收测试）；真实后端 + rig 真实数据走 HTTP 实测通过（导出/详情 0.02s/取消/调度状态/必填参数提取）。TS 新后端（api/）本次未同步移植——上述修复目前只在 Django 后端，切换到新后端前需另做一轮移植。

---

### 2026-11-21 补充

- **单元/集成报告导入**：`POST /api/projects/<id>/test-levels`（JUnit XML，≤5MB，禁 DOCTYPE/ENTITY）；ISO 测试计划随之把对应级别标为已覆盖，页面 `/iso/:projectId` 可粘贴导入。
- **列表分页**：用例/缺陷列表支持 `?limit=&offset=`（默认 50，上限 200），响应新增 total/limit/offset/has_more。
- **平台压测**：`backend/tools/loadtest.py`（纯标准库，并发/时长可配，输出 p50/p95/p99/rps/错误率）。
- **NestJS 兼容代理**：新接口经 `api/` parity 转发到 Django（`DJANGO_BASE_URL`），双端可达；原生移植仍待做。
- **缺陷来源结构化**：Defect.source（execution/fuzz/exploratory/security/perf/taskcheck/manual），效果基准按 source 分组。
- **SUT 单测直接执行**：`POST /api/projects/<id>/test-levels/run`，命令白名单、禁 shell、超时上限；与 JUnit 导入并存。
- **报告性能**：`/report/` 995→13 条 SQL；小库 p95 391ms，大库（5200 用例）冷 3.26s、缓存后双项目并发 p95 26ms/384rps；`/standard-report` p95 15ms。缓存 60s，写库自动失效，`PLATFORM_REPORT_CACHE_TTL=0` 可关。压测造数：`manage.py seed_loadtest --cases 5200 ...`。
- **Appium 设备池**：`AppiumDevice` 注册/租约/心跳/释放；`use_pool=true` 自动分配，设备类失败最多 2 次换机重试。
- **中英切换**：全站页面 + 状态/严重度 + 基准页（1008 键）。
- **UI 探索/移动元素库**：Playwright 随机探索 + Appium page_source 元素采集。
- **本地化检查**：`i18n_locale` 任务检查 zh/en 键一致性。
- **部署/可观测**：Docker Compose 七服务、JSON 日志 + X-Request-ID、`/api/metrics`、GitHub Actions CI。
- **Jira 同步**：`manage.py sync_jira --project KEY [--direction push|pull]`。
- **安装包/备份**：`package_verify` 任务检查；`manage.py backup` / `restore_backup --confirm`。

真实设备（iOS/Android 模拟器）、Rabbit/Kafka/SQS/Celery、GraphQL/WebSocket、PostgreSQL 数据断言、Playwright TS 已完成真实验证；Windows 无主机、bili-music 无生产 DSN、全量缺陷召回仍待补。终期审计见 `docs/final-audit-2026-11-21.md`，剩余事项见《未完成任务.md》。
