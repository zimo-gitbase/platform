# 平台验收指南（阶段 1 · 项目知识库）

> 目的：让你能在 20–30 分钟内，独立判断「阶段 1 是否真的做成」。
> 原则：不看功能清单打勾，看**可复现的任务 + 可核对的结果**。

---

## 1. 环境

| 组件 | 地址 | 说明 |
|---|---|---|
| 平台后端 | http://127.0.0.1:8001 | 正在使用的 Django 实例（Token 鉴权） |
| 前端 | http://localhost:5174 | 正在使用的 Vite |
| 被测系统 bili-music | http://127.0.0.1:8840 | 真实运行；健康检查 `/__health` |
| TS 执行服务 | http://127.0.0.1:8931 | `/health` |
| 大模型代理 magpie | http://127.0.0.1:3425/v1 | 知识库本身不需要它；AI 助手需要 |

**如果刚更新过代码，先各重启一次：**

```bash
# 后端（终端 1，Ctrl+C 后）
cd /Users/mac/projects/platform
EXECUTOR_TS_URL=http://127.0.0.1:8931 sh start-dev.sh

# 前端（终端 2）
cd /Users/mac/projects/platform/frontend && npm run dev
```

若 bili-music 没在跑：

```bash
cd /Users/mac/projects/bili-music && ./start.sh --no-tunnel --no-open
```

---

## 2. 验收账号

| 账号 | 密码 | 说明 |
|---|---|---|
| `qa-review` | `QA-review-2026` | 本次验收专用（已创建，非 staff）。**验收完请改密码或删除** |

也可以直接用你自己的 Owner 账号；平台不按账号隔离项目数据（单 Owner 设计），`qa-review` 能看到 BMUSIC。

删除/改密（可选）：

```bash
cd /Users/mac/projects/platform/backend
.venv/bin/python manage.py shell -c "
from django.contrib.auth import get_user_model
U=get_user_model(); u=U.objects.get(username='qa-review'); u.set_password('换成你的密码'); u.save()"
```

---

## 3. 验收数据

项目：**BMUSIC · bili-music 验收**（id=2）

| 内容 | 数量 |
|---|---:|
| 需求 | 272 |
| 已发现接口 | 12 |
| 数据表（来自 supabase SQL） | 8 |
| 页面 / 元素 | 3 / 79 |
| 用例 | 323 |
| 缺陷 | 112 |
| 执行结果 | 52 |
| 知识库版本 | v4（2026-11-19 17:14 构建，code_path=`/Users/mac/projects/bili-music`） |

数据**未删除**。清理脚本：`docs/acceptance-bili-music-2026-11-19/一键清除测试数据.sh`（默认预览，`--confirm` 才删）。

---

## 4. 验收路径 A：界面（推荐，10 分钟）

登录后，左侧「概览 → 项目知识」。

| # | 操作 | 期望看到 |
|---|---|---|
| 1 | 打开项目知识页 | 统计卡：需求 272 / 接口 12 / 数据表 8 / 页面元素 79；右上显示 v4 与构建时间 |
| 2 | 切到「数据模型」 | 8 张表（`public.tracks`、`public.playlists`…），每张带字段与 `supabase/schema.sql:7` 这类来源 |
| 3 | 搜索 `theme` | 有命中，路径指向需求条目；搜索不存在的词（如 `库存`）→ 0 条，不编造 |
| 4 | 点「重建知识库」，填代码目录 `/Users/mac/projects/bili-music` | 成功，版本号 +1，耗时几百毫秒 |
| 5 | 把代码目录改成 `/tmp/not-exist` 再重建 | **400 明确报错**，不静默成功 |
| 6 | 新建一条测试用例后回到知识页 | 顶部黄色提示「知识库已过期：用例」，并提供重建 |
| 7 | 打开「AI 助手」，问「这个项目有哪些数据表？列出前 5 张」 | 回答含表名、字段、来源行；而不是“0 张表” |
| 8 | 问「哪些需求还没有用例覆盖？」 | 回答基于知识/证据包，带 REQ 编号；不凭空编 |

## 5. 验收路径 B：接口（可选，有 token 时）

```bash
# 拿 token
TOKEN=$(curl -s -X POST http://127.0.0.1:8001/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"qa-review","password":"QA-review-2026"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['token'])")

# 构建
curl -s -X POST http://127.0.0.1:8001/api/projects/2/knowledge/rebuild \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"code_path":"/Users/mac/projects/bili-music"}'

# 读取（含过期判定）
curl -s http://127.0.0.1:8001/api/projects/2/knowledge -H "Authorization: Bearer $TOKEN"

# 搜索
curl -s "http://127.0.0.1:8001/api/projects/2/knowledge/search?q=theme" -H "Authorization: Bearer $TOKEN"

# 版本历史
curl -s http://127.0.0.1:8001/api/projects/2/knowledge/versions -H "Authorization: Bearer $TOKEN"
```

预期：构建 201、读取含 `stats/tables=8`、搜索有 hits、版本列表递增、坏路径 400。

---

## 6. 验收路径 C：探索式（按博尔顿/巴赫的章程，20 分钟）

| 章程 | 你要做的事 | 可能的发现 |
|---|---|---|
| C1 数字对账 | 随便抽 3 个统计：需求数、表数、缺陷数，去对应页面数一遍 | 数字是否与数据库一致 |
| C2 坏输入 | 空目录、文件当目录、超长路径、无权限目录 | 是否明确报错而非静默降级 |
| C3 新鲜度 | 改一条需求正文（条数不变） | 知识库可能仍显示“新鲜”——**已知缺陷** |
| C4 被带偏 | 先清空 tables（用空 code_path 重建），再问助手“有哪些表” | 助手是否会把“知识没有”说成“项目没有”——**已知缺陷** |
| C5 盲区 | 看项目里有没有知识库没收录的东西（如 `supabase/`、`.rivet/`、脚本） | 覆盖率与截断问题 |

**判定标准**：
- 每条章程至少记录：你做了什么、看到什么、是否符合预期、是否可复现。
- 出现“说得很确定但事实相反”的，记为 P1；出现“静默降级/不提示”的，记为 P2。

---

## 7. 已知边界（验收时不必重复发现）

- 只支持 SQLite 文件直读；Postgres/MySQL 连接串尚未支持，数据模型来自代码解析。
- 过期判定只看数量，不看内容编辑。
- 需求正文进入知识库时截断 600 字，条目上未标注。
- 代码地图只到“接口在哪个文件”，没有调用链。
- 知识库是快照，不会自动重建；需要手动/后续定时。

完整缺陷与判断见 [docs/knowledge-phase1-bolton-bach.md](./knowledge-phase1-bolton-bach.md)。

---

## 8. 验收记录模板

```
验收人：            日期：
路径：A 界面 / B 接口 / C 探索
逐项结果：1 通过 / 2 通过 / … / 8 通过
发现的问题：
  1) 现象｜期望｜实际｜可复现步骤
结论：阶段 1 是否达到 L1（可用）？L2（可信）？
```

---

## 9. 阶段 1 收口补充（2026-11-20 晚）

本次补齐了三件原先缺的能力，验收时一并看：

| 能力 | 怎么看 |
|---|---|
| **知识进入生成器** | 需求详情「AI 生成用例」生成后，用例详情顶部「生成依据」会列出 `table:… / api:… / defect:… / case:…`；说明生成立足于知识库，而不是只读需求正文 |
| **内容级过期** | 改需求正文（即使条数不变）后打开知识页，应出现「知识库已过期：需求」；改接口/用例/缺陷同理 |
| **增量重建** | 重建弹窗选「增量」：内容没变时版本号不变；变了只重建变化的部分，返回 `sources.incremental.changed` |
| **真实数据库** | 重建时填 `postgres://user:pass@host:5432/db` 或 `mysql://…` 或 `sqlite:///path`，数据表直接来自真实库（不再靠代码猜）；本机已用 Postgres 16 验证：读出 `public.customers/public.orders` 及字段 |

注意：
- 知识库页的「数据表」统计会随构建时填的数据库/代码路径变化；**以 sources 里的 `schema_from` 为准**（postgres/mysql/sqlite/code）。
- AI 生成用例现在会把知识库里的表/接口/历史缺陷/相似用例作为参考，并把引用编号写进用例的「生成依据」。
