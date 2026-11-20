# CLI 执行 / 平板矩阵 / 可访问性（axe）补齐说明

> 目标：补上平台三个执行缺口——本地命令行执行、平板（Pad）视口矩阵、Web 可访问性（axe）检测。
> 三条链路都已在本机真实跑通，下文命令与输出可直接复现；未跑通的项会明确写“未做”。

## 1. CLI 执行驱动（`platform:cli`）

### 1.1 位置与路由

- 驱动实现：`backend/apps/executions/drivers.py` 的 `CLIDriver`（`platform = "cli"`，`engine = "cli-shlex"`）。
- 注册：`DRIVERS` 字典已加入 `CLIDriver()`，因此 `drivers.driver_for("cli")` 可直接取到；`available()` 恒为 `True`。
- 自动路由：用例打标签 `platform:cli` 后，`POST /api/testcases/<id>/run-platform` 会按标签选中 CLI 驱动；
  `platform_run` 配置既可写在请求体，也可写在用例当前版本的 `test_data.platform_run`。

### 1.2 配置格式

```json
{
  "platform_run": {
    "command": "pytest -q tests/test_health.py",
    "expect_stdout": "passed",
    "timeout": 60
  }
}
```

- `command`（必填）：整条命令行，**由 `shlex.split` 解析成 argv 后直接交给 `subprocess`**，不经过 shell。
- `expect_stdout`（可选）：stdout 必须包含的字符串，缺失即判失败（即使命令退出码为 0）。
- `timeout`（可选）：秒，默认 60，硬上限 600，下限 0.05。
- `cwd` **不接受**配置指定：工作目录只取「项目知识库 `sources.code_path`」或本次运行新建的临时目录（执行结束即删除）。

### 1.3 安全边界（不是沙箱）

| 约束 | 实现 | 违反时的结果 |
| --- | --- | --- |
| 不经 shell | `shlex.split` + argv 直传，`stdin=/dev/null` | — |
| 禁 shell 元字符 | 任一参数含 `| & ; < > $ \` \\ 换行/制表/空字节` 即拒绝 | `exit_code=126`，`evidence.denied=true` |
| 首命令白名单 | `ls cat echo printf pwd head tail wc grep find sleep python python3 pytest npm node npx git curl` | `exit_code=126` |
| 首命令不许带路径 | 含 `/` 直接拒绝（防 `/tmp/evil.sh`） | `exit_code=126` |
| cwd 受限 | 知识库 `code_path` 或临时目录；临时目录执行后 `rmtree` | 配置里的 `cwd` 被忽略 |
| 超时 | `subprocess.run(timeout=…)`，超时杀进程 | `exit_code=124`，`evidence.timed_out=true` |

扩展白名单：环境变量 `EXECUTOR_CLI_ALLOW=cmd1,cmd2`（逗号分隔，调用时读取，可随进程/项目环境覆盖）。

### 1.4 证据与判定

`run()` 返回 `{"passed", "output", "exit_code", "engine", "evidence"}`，`evidence` 字段：

`platform / engine / command / argv / cwd / cwd_source / exit_code / stdout / stderr / timed_out /
exit_code_ok / expect_ok / timeout_s / duration_ms / stdout_truncated / stderr_truncated / cwd_removed`

- stdout/stderr 各截断到 8000 字符，并在 `evidence` 标记是否截断；
- 同一份 `evidence` 落盘到 `MEDIA_ROOT/evidence/run-<run_id>/cli-log.json`，路径写回 `evidence.log_path`；
- **非零退出 = 失败**；`expect_stdout` 未命中 = 失败（两者在证据里可区分）。
- 退出码约定：`0` 成功 / `2` 配置非法 / `124` 超时 / `126` 策略拒绝 / `127` 命令不存在 / `125` 启动异常。

### 1.5 触发示例

```bash
curl -s -X POST http://127.0.0.1:8000/api/testcases/<case_id>/run-platform \
  -H 'Content-Type: application/json' \
  -d '{"platform":"cli","platform_run":{"command":"echo cli-routed","expect_stdout":"cli-routed"}}'
```

返回 `status=passed`、`engine=cli-shlex`、`platform=cli`，`output` 里含 `$ echo cli-routed / cwd / exit_code`。

## 2. 平板（Pad）设备预设与矩阵

### 2.1 位置

- 预设表：`runner/src/devices.ts`（`PAD_PRESETS` / `PAD_DEVICES` / `MATRIX_DEVICES` / `PLATFORM_DEVICE`）。
- 生成器：`runner/src/server.ts` 的 `defaultConfig()` 用 `renderProject()` 渲染 `projects`；`GET /presets` 暴露预设。

### 2.2 预设（`platform:pad` 相关）

| 设备名 | viewport | DSF | isMobile / hasTouch | 来源 |
| --- | --- | --- | --- | --- |
| `iPad Pro 11` | 834×1194 | 2 | true / true | 与 Playwright 描述符一致 |
| `iPad Mini` | 768×1024 | 2 | true / true | 与 Playwright 描述符一致 |
| `Galaxy Tab S9` | 640×1024 | 2.5 | true / true | 与 Playwright 描述符一致 |
| `Pixel Tablet` | 800×1280 | 2 | true / true | Playwright 1.65 未收录，由本仓定义（Android 14 UA） |

`MATRIX_DEVICES` 同时保留手机预设：`iPhone 14`、`iPhone 15`、`Pixel 7`、`Pixel 8`（仍用 `...devices['名称']` 展开）。

### 2.3 触发方式

1. 显式设备列表（生成器展开成完整 `use` 对象，不依赖 Playwright 是否内置该设备）：

```json
POST /jobs
{"files": [{"path": "m.spec.ts", "content": "..."}],
 "matrix": {"devices": ["Galaxy Tab S9", "Pixel Tablet", "iPad Mini"]}}
```

2. 平台映射：请求体带 `"platform": "pad"`（或 `matrix.platform`）且未给 `devices` 时，自动映射为 `iPad Pro 11`：

```json
{"files": [...], "platform": "pad"}
```

映射表：`pad|ipad|tablet → iPad Pro 11`，`iphone|ios → iPhone 14`，`android|phone → Pixel 7`；未知平台不映射（不猜）。

3. `GET /presets`（需 token）返回 `{browsers, devices, pads, platform_map}`，便于前端/文档取口径。

生成的 `playwright.config.ts` 片段（实测输出）：

```ts
projects: [
  { name: "Galaxy Tab S9", use: { viewport: { width: 640, height: 1024 }, deviceScaleFactor: 2.5, isMobile: true, hasTouch: true, userAgent: "Mozilla/5.0 (Linux; Android 14; SM-X710) …" } },
  { name: "Pixel Tablet", use: { viewport: { width: 800, height: 1280 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true, userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel Tablet) …" } },
],
```

实测：提交 `matrix.devices=["Galaxy Tab S9","Pixel Tablet","iPad Mini"]` 后 job `status=passed`，
`tests[].project` 依次为三台设备；`platform=pad` 的 job `project` 为 `iPad Pro 11`。

> 横屏：当前预设只给竖屏口径。需要横屏时显式传设备名 + 在 spec 里 `page.setViewportSize({width:1280,height:800})`，
> 或后续在 `PAD_PRESETS` 增加 `* landscape` 条目（本次未加，避免与 Playwright 命名冲突）。

## 3. 可访问性（axe）检测模板

### 3.1 位置与依赖

- 模板：`runner/templates/a11y.spec.ts`（可选 spec，不参与 server build）。
- 类型检查：`runner/tsconfig.templates.json`；`npm run build` = `tsc && tsc -p tsconfig.templates.json`。
- 依赖：`@axe-core/playwright@^4.14.0`（随包安装 `axe-core@~4.14.0`），已加入 `runner/package.json` 的 `dependencies`。

### 3.2 触发方式（三选一）

1. 提交到 runner 执行（推荐，带 trace/report）：

```bash
# 把模板内容作为 files 提交，BASE_URL 指向被测站点
curl -s -X POST http://127.0.0.1:8931/jobs \
  -H 'Content-Type: application/json' \
  -d "$(node -e '
    const fs=require("fs");
    console.log(JSON.stringify({
      files:[{path:"a11y.spec.ts",content:fs.readFileSync("runner/templates/a11y.spec.ts","utf8")}],
      timeout_seconds:120,
      env:{BASE_URL:"http://127.0.0.1:8000",A11Y_PATHS:"/,/login"},
    }));')"
```

2. 本地直跑（不走 runner 的 /jobs，仅是本地调试）：

```bash
cd runner
BASE_URL=http://127.0.0.1:8000 A11Y_PATHS=/,/login npx playwright test templates/a11y.spec.ts --reporter=list
```

3. CI/流水线：与普通 Playwright 任务同构（矩阵可叠加 `matrix.devices`，例如平板 + axe 一起来）。

> 未接后端自动触发：本次不做 `run-platform` 的 a11y 平台标签（允许改动范围不含 views/urls），
> 需要时在 pipeline/codegen 侧把本模板当普通 TS 工件提交即可。

### 3.3 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BASE_URL` | `http://127.0.0.1:8000` | 被测站点根地址 |
| `A11Y_PATHS` | `/` | 逗号分隔页面路径；每页一个测试用例 |
| `A11Y_TAGS` | `wcag2a,wcag2aa,wcag21a,wcag21aa` | axe 规则标签 |
| `A11Y_FAIL_ON_VIOLATIONS` | `1` | `0` = 只出证据不判失败 |
| `A11Y_MAX_NODES` | `5` | 每个 violation 明细保留的节点数 |
| `A11Y_EVIDENCE_PATH` | 空 | 证据 JSON 落盘路径（可选） |

### 3.4 证据与“不假通过”

- 每个 violation 记录 `id / impact / help / node_count`，节点明细含 `target / html / failure_summary`；
- 证据写入 Playwright 附件 `a11y-violations`（report/trace 可见），设置 `A11Y_EVIDENCE_PATH` 时额外落盘；
- 标准输出打印 `[a11y] <url> violations=<n> tags=...` 与每条 `[a11y]   <id> (<impact>) x<节点数>`，runner 的 job `output` 直接可见；
- **无依赖不假通过**：`await import('@axe-core/playwright')` 失败时 `test.skip(true, "未安装 @axe-core/playwright：跳过 a11y 检查（不是通过）")`。
  实测把 `node_modules/@axe-core` 临时移走后该用例状态为 `skipped`（不是 `passed`）；
- 需要“只巡检不卡门禁”时设 `A11Y_FAIL_ON_VIOLATIONS=0`。

### 3.5 实测记录

对故意有缺陷的页面（`<img>` 缺 `alt`、可点击 `div`）：

```
[a11y] http://127.0.0.1:8099/index.html violations=1 tags=wcag2a,wcag2aa,wcag21a,wcag21aa
[a11y]   image-alt (critical) x1
Error: a11y violations on http://127.0.0.1:8099/index.html: image-alt(critical)
```

- 默认模式 job `status=failed`（按 violation 卡失败）；
- `A11Y_FAIL_ON_VIOLATIONS=0` 时 job `status=passed`，证据 JSON `violation_count=1`、`violations[0].id="image-alt"`。

## 4. 测试与构建

```bash
# CLI 驱动单测 + 路由（14 条，全部真实执行，不依赖网络）
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py test tests.test_cli_driver --noinput

# 平台检查
cd backend && DB_ENGINE=sqlite .venv/bin/python manage.py check

# runner 构建（服务端 tsc + a11y 模板类型检查）
cd runner && npm run build
```

覆盖点：`available` 恒真、echo 成功与证据落盘、`expect_stdout` 不匹配、非零退出、白名单拒绝、
带路径拒绝、6 种 shell 元字符拒绝、`EXECUTOR_CLI_ALLOW` 扩展、`sleep 1` 超时（timeout=0.2 → 124）、
临时目录 cwd + 配置 cwd 被忽略、知识库 `code_path` 作为 cwd、`driver_for("cli")` 注册、
`platform:cli` 标签经 `run-platform` 自动路由成功。

## 5. 边界与未做

- CLI 驱动是**命令白名单 + 无 shell** 的执行器，不是系统级沙箱：被白名单放行的命令（如 `python`）本身能力不受限，
  需要更强隔离时应在容器/受限用户下运行后端。
- Windows 平台驱动仍未实现（与本缺口无关）。
- Pad 横屏预设、a11y 后端自动触发（`platform:a11y` 标签）均未做，见上文说明。
