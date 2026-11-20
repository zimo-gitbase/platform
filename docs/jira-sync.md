# Jira 缺陷同步（概念图纸·缺陷管理 / 生产化缺口 18）

把平台内缺陷与 Jira 双向对齐：本地未同步的缺陷推到 Jira 建单，Jira 状态变化拉回本地并留版本快照。
实现不引入第三方 Jira SDK，只用 `requests`（`requirements.txt` 未改动）。

## 1. 配置（环境变量）

放在 `backend/.env` 或部署环境里；Django 启动时由 `config/settings.py` 的 `_load_dotenv()` 读入（不覆盖已有变量）。

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `JIRA_URL` | 是 | 实例地址，如 `https://your.atlassian.net`，也支持自建 `https://jira.corp.local` |
| `JIRA_EMAIL` | 是 | 登录邮箱，作为 Basic Auth 用户名 |
| `JIRA_API_TOKEN` | 是 | API Token（**不是登录密码**）：<https://id.atlassian.com/manage-profile/security/api-tokens> |
| `JIRA_PROJECT_KEY` | 是 | Jira 项目 Key，如 `PLAT`；建单落在这个项目 |
| `JIRA_ISSUE_TYPE` | 否 | 工单类型，默认 `Bug` |
| `JIRA_TIMEOUT` | 否 | 单次 HTTP 超时秒数，默认 `20` |
| `JIRA_VERIFY_SSL` | 否 | `0` 关闭证书校验（自签内网实例）；默认开启 |

缺任一必填项时命令直接 `CommandError`（退出码非 0），不会静默跳过。

`.env` 示例：

```ini
JIRA_URL=https://your.atlassian.net
JIRA_EMAIL=qa-bot@example.com
JIRA_API_TOKEN=xxxxxxxxxxxxxxxxxxxxxxxx
JIRA_PROJECT_KEY=PLAT
JIRA_ISSUE_TYPE=Bug
```

## 2. 命令

在 `backend/` 目录执行（`DB_ENGINE=sqlite` 时走本地 SQLite）：

```bash
# 双向：先 push 再 pull（默认）
python manage.py sync_jira --project PLAT

# 只推：本地 external_id 为空且未关闭的缺陷 → POST /rest/api/3/issue
python manage.py sync_jira --project PLAT --direction push

# 只拉：默认 JQL project=KEY AND updated >= -7d
python manage.py sync_jira --project PLAT --direction pull

# 拉更长时间窗 / 自定义 JQL / 限制条数
python manage.py sync_jira --project PLAT --direction pull --days 14
python manage.py sync_jira --project PLAT --direction pull --jql "project=PLAT AND status != Done"
python manage.py sync_jira --project PLAT --direction pull --limit 500

# 预演：只打印，不联网、不写库
python manage.py sync_jira --project PLAT --dry-run

# 只改状态不留 DefectVersion 快照
python manage.py sync_jira --project PLAT --direction pull --no-snapshot

# CI/脚本：标准输出末尾追加一行 JSON 汇总
python manage.py sync_jira --project PLAT --json
```

参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--project` | 必填 | 本地项目 `key` 或数字 id（不接受 slug 猜测） |
| `--direction` | `both` | `push` / `pull` / `both`（both = 先 push 后 pull） |
| `--dry-run` | 关 | 只打印计划；**不调用 Jira、不写数据库**。pull 的 dry-run 只打印将执行的 JQL，不查询远端 |
| `--jql` | 由 `--days` 生成 | 覆盖默认 JQL |
| `--days` | `7` | 默认 JQL 回看天数 |
| `--limit` | `100` | pull 最多 issue 数（分页拉取后截断） |
| `--issue-type` | `JIRA_ISSUE_TYPE` | 覆盖工单类型 |
| `--no-snapshot` | 关 | pull 改状态时不升 `current_version`、不写 `DefectVersion` |
| `--json` | 关 | 追加一行 JSON 汇总，供脚本解析 |

### push 做什么

选中的缺陷：`project=目标项目 AND external_id="" AND status != closed`。

每条发送 `POST /rest/api/3/issue`，字段：

- `project.key` = `JIRA_PROJECT_KEY`
- `issuetype.name` = `JIRA_ISSUE_TYPE`（或 `--issue-type`）
- `summary` = `[BUG-001] 标题`（截断到 255 字符）
- `description` = 最新一版 `DefectVersion.description` + 复现步骤 + 严重程度/本地状态/版本，转成 ADF（Jira Cloud v3 不接受裸字符串，否则 400）

成功后写 `external_system="jira"`、`external_id=<key>`。
**单条失败不中断**：错误进 `errors` 汇总（stderr 逐条打印 + 末尾「错误 N 条」），其余照常推送。
客户端不做隐式重试——超时但实际建单成功时自动重试会造重复单，由人看着错误决定是否重跑。

### pull 做什么

`POST /rest/api/3/search`（v3 搜索端点，按 `startAt` 翻页到 `--limit`），默认 JQL
`project=<KEY> AND updated >= -7d`，`fields=summary,status,updated`。

按 `external_id` 匹配**本项目**缺陷（其他项目同号缺陷不动），映射状态后回写：

- 改了状态的缺陷默认升 `current_version` 并写一条 `DefectVersion` 快照：
  `status_snapshot=新状态`、`change_note="Jira PLAT-123：In Progress → fixing（原 assigned）"`；
  `--no-snapshot` 时只改状态。
- 状态未变化：只计数，不写库。
- 本地已 `closed` / `verified`：**跳过**，不覆盖终态。
- Jira 状态无法识别：跳过并打印 `?` 行，不猜。
- 远端有、本地无对应 `external_id`：计入「未关联」，不自动建单。

## 3. 状态映射

Jira 状态名先小写归一后查表；未命中再按前缀兜底（应对 `Done (Deployed)`、`In Progress (Dev)` 这类改名）。

| Jira 状态（归一后） | 本地 `Defect.status` |
| --- | --- |
| `To Do` / `TODO` / `Open` / `Backlog` / 待办 / 未开始 | `new` 新建 |
| `In Progress` / `In Development` / `In Review` / 进行中 / 修复中 | `fixing` 修复中 |
| `Done` / `Resolved` / `Fixed` / 完成 / 已解决 | `fixed` 已修复 |
| `Verified` / 已验证 | `verified` 已验证 |
| `Closed` / `Cancelled` / `Won't Do` / 已关闭 | `closed` 已关闭 |
| `Reopened` / 重新打开 | `reopened` 重新打开 |
| 其他 | 不动（计数 `unknown`） |

即 Jira 的 **Done 分类**按具体状态名分别落到本地 `fixed` / `verified` / `closed`，
不会把「已验证」误降成「已修复」。映射表在 `backend/apps/defects/jira.py:STATUS_MAP`。

## 4. 安全边界

- 只更新 `--project` 指定项目的缺陷；其他项目同 `external_id` 不动。
- pull 不覆盖本地 `closed` / `verified`（这两个状态代表人工终审结论）。
- push 只处理 `external_id` 为空、且未 `closed` 的缺陷，绝不重复建单。
- `--dry-run` 零副作用（tests 断言 `requests == []` 且 DB 未变）。
- 缺配置立即 `CommandError`，不会拿空 token 打远端。
- Token 只从环境变量读，不进代码、不写日志；`JiraConfig.masked()` 只给 `***`。

## 5. 测试

```bash
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_jira --noinput
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py check
```

`backend/tests/test_jira.py` 用标准库 `http.server` 在 `127.0.0.1:0` 起假 Jira（真实验证 requests 发出的
HTTP 形态：Basic Auth、`/rest/api/3/issue`、`/rest/api/3/search`、ADF 描述、翻页），覆盖：

- push 写回 `external_id`、跳过已同步/已关闭、描述取最新 DefectVersion；
- pull 状态映射（To Do/In Progress/Done/Closed/Verified）、终态保护、未知状态、未关联、只动本项目；
- 自定义 JQL、`--days`、`--limit` 透传；
- dry-run 不联网不写库；
- 配置缺失 / 项目不存在 `CommandError`；
- 建单 500、搜索 503 均不中断整批，错误进汇总；
- `map_status` 表、`adf_doc` 结构、`JiraConfig.from_env` 校验。

## 6. 未做（后续按需）

- **附件 / 截图**：执行证据不上传 Jira（`/rest/api/3/issue/{key}/attachments` 需 multipart，另加 `X-Atlassian-Token: no-check`）。
- **评论 / 同步评论**：本地变更记录不回写成 Jira 评论，也不读 Jira 评论。
- **webhook**：没有 inbound webhook（要暴露公网回调 + 签名校验），目前靠定时 `updated >= -Nd` 轮询。
- **字段自定义**：severity / iteration / 自定义字段（如 `customfield_100xx`）、优先级、经办人、标签均未映射；
  `JiraClient.create_issue(fields={...})` 已留扩展点。
- **双向状态回推**：本地改状态不会 update Jira（只 pull 不 push 状态），避免本地与 Jira 互相覆盖。
- **删除/归档语义**：Jira 删除或移到别项目时本地只计「未关联」，不自动关闭缺陷。
- **批量并发**：逐条串行请求；量大时建议加 `--limit` 或按 Jira 速率（429/`Retry-After`）另做节流。
- **多 Jira 项目 → 多本地项目映射**：当前一次命令一个 `JIRA_PROJECT_KEY` 对一个本地项目。

## 7. 产物清单

- `backend/apps/defects/jira.py`：`JiraConfig.from_env()`、`JiraClient`（create_issue / search / issue_status）、
  `map_status()`、`adf_doc()`、`JiraError` / `JiraConfigError`。
- `backend/apps/defects/management/commands/sync_jira.py`：`sync_jira` 命令（push / pull / both / dry-run / json）。
- `backend/tests/test_jira.py`：假 Jira HTTP 服务 + 12 个用例。
- 本文件。
