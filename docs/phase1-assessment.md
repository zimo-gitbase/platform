# 阶段 1 自评报告（世界模型）

> 依据：`项目创建概念图纸.md` 的 L1/L2/L3 与阶段 1 目标（需求/接口/数据模型/代码地图/元素/历史）。
> 方法：功能核对 + 真实项目（bili-music）+ 博尔顿/巴赫章程复测 + 单测/E2E。
> 结论时间：2026-11-20

---

## 1. 目标清单与证据

| 目标 | 实现 | 证据 |
|---|---|---|
| 需求图谱（覆盖/用例/BUG） | ✅ | `sections.requirements`，272 条，含 covered/case_count/defect_count |
| 接口契约 | ✅ | 12 条，方法/路径/框架/位置/必填参数/响应字段 |
| 数据模型 | ✅ | 代码解析（Prisma/SQL/Django）+ 真实库（SQLite/Postgres/MySQL DSN）；bili-music 8 张 `public.*` 表 |
| 代码地图 | ✅（启发式） | 635 文件、框架分布、接口位置；调用链 12 条（处理函数/被调函数/表） |
| 页面元素 | ✅ | 3 视图 / 79 元素 |
| 历史执行与缺陷 | ✅ | 执行 52、通过率、112 缺陷按严重度、最近缺陷 |
| 可检索 | ✅ | 子串检索 + 相关性排序；空查询返回空，不编造 |
| 可追溯 | ✅ | 每条表/接口带 `file:line` 或 `sqlite:` 来源；用例带 `knowledge_refs` |
| 过期检测 | ✅ | 内容指纹（需求版本/接口/用例/缺陷/元素），正文编辑也触发 stale |
| 增量重建 | ✅ | 无变化同版本；变化只重建分区，记录 `sources.incremental` |
| 自动刷新 | ✅（按需） | `ensure_fresh`：过期且超阈值自动增量重建；助手问答前触发 |
| 知识进入生成器 | ✅ | 需求 AI/规则生成 + 接口发现生成都注入相关表/接口/缺陷/相似用例，引用落库 |
| 助手自检完整性 | ✅ | 证据包输出【知识完整性】：模型为空/过期/截断时必须声明 |

## 2. 博尔顿/巴赫复测（本轮新增项）

| 章程 | 操作 | 结果 |
|---|---|---|
| C5 盲区 | 让助手回答“有哪些表” | 8 张表 + 字段 + 来源；空知识时回答“知识库没有数据模型”（不再说项目没有表） |
| C4 被带偏 | 用空 code_path 重建后提问 | 证据包出现【知识完整性】“数据模型为空”，提示词约束其不得推断 |
| C3 新鲜度 | 改需求正文（条数不变） | `stale=true, stale_keys=["requirements"]` |
| C2 坏输入 | 错路径/DNS 连不上 | 400 明确报错；不再静默 0 表 |
| 新增 | 调用链与 schema 对照 | bili-music：8 张表但调用链 0 引用 → 输出警告“schema 可能未被使用或经外部服务访问” |
| 新增 | Postgres 真实库 | 本机 PG16：`public.customers/public.orders` 读出字段，`schema_from=postgres` |

## 3. 判定

- **L1 可用：通过。** 构建/查询/检索/重建/版本/过期/引用全部可用。
- **L2 可信：通过（带保留）。**
  - 数字与来源一致；正文编辑可感知；生成器确实使用知识。
  - 保留项：① Supabase 真实库无凭据，Postgres 只在测试库验证；② 调用链是启发式，bili-music 代码不直接访问 SQL 表，因此“表→代码”映射为空；③ 角色/术语表仍只有 Owner；④ 自动刷新是按需（问答/重建时），不是常驻定时。
- **L3 自主：不通过。** 不会自己发现“知识盲区并补齐”。

## 4. 是否进入阶段 2

阶段 1 的交付目标（可查询、可追溯、可驱动生成的世界模型）已经达成，保留项属于环境/深度问题，不阻塞设计器。**判定：阶段 1 完成，进入阶段 2（设计器）。**

---

## 2026-11-20 · v1.1 重新拆分后的阶段 1（技术栈画像与能力矩阵）

| 小任务 | 状态 | 证据 |
|---|---|---|
| 技术栈识别（清单/依赖/容器/平台文件） | ✅ | `stack.py`：package.json / requirements / pyproject / go.mod / pom / gradle / Gemfile / composer / csproj / Cargo / compose / k8s / Podfile / AndroidManifest / schema.prisma / *.sql |
| 平台识别 | ✅ | web（index.html/前端依赖）、desktop（Electron/Tauri）、android（AndroidManifest）、ios（Podfile）；mobile 与具体平台并存时自动收敛 |
| 能力矩阵 | ✅ | `capabilities.py`：数据库/队列/调度/缓存/平台 → 适配器；无适配器即 `gap` |
| 落库与 API | ✅ | 知识库 `sections.stack_profile` / `capability_matrix`；`GET /api/projects/{id}/stack-profile` |
| 前端 | ✅ | 知识页「技术栈」页签：平台、框架、能力→适配器、缺口（红）、已支持 |
| 单测 | ✅ | 3 条：识别、缺口、知识/API；全量 186 通过 |

真实项目（BMUSIC）实测：平台 `web/desktop/android/ios`，框架 `Tauri/Node http`，数据库 `postgresql`（来自 supabase SQL），已支持 `postgresql→dbcheck.postgres`、`web→playwright`；缺口 `desktop/android/ios`（移动/桌面执行未实现，明确标注）。

### 老博/老巴对抗测试（本轮修复）

| 发现 | 处理 |
|---|---|
| 平台列表出现重复 `android`（Manifest + gradle 双证据） | 识别时去重、最终再保序去重 |
| 项目有 SQL schema 却识别不到数据库 | 增加 `*.sql` 特征识别（timestamptz/uuid/jsonb→postgres；auto_increment→mysql；autoincrement→sqlite） |
| 泛化 `mobile` 与 android/ios 同时出现，缺口重复计数 | 有具体平台时收敛掉 `mobile` |
| 开发依赖（devDependencies）是否算技术栈 | 记录 `scope=dev`，不隐藏证据；缺口按能力展示，不按依赖类型武断过滤 |
| 没清单的项目会不会“猜” | 不会：无证据则平台/能力为空，接口明确“未识别” |

**阶段 1 判定：完成（v1.1 口径）**——世界模型含技术栈画像与能力矩阵，缺口显式；桌面/移动执行属于阶段 3/6，未做不冒充。
