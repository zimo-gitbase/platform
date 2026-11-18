# platform-runner — TypeScript 测试执行服务

全自动智能测试平台的执行层（栈迁移第一步）。它是一个独立的 HTTP 服务：接收
Playwright Test（TypeScript）用例文件，在隔离的任务目录中执行，并把结构化
结果、运行日志、trace 与 JSON 报告返回给平台后端。后端（Django）只负责编排、
追溯与报告展示，真正的测试执行交给 Playwright 官方 runner——语义定位、自动
等待、trace/视频/截图产物都用 Playwright 的原生能力，不再自研执行器。

## 安装

```bash
cd runner
npm install
npx playwright install chromium   # 下载与 @playwright/test 匹配的 Chromium
npm run build
```

若机器上已有缓存的 Chromium（`~/.cache/ms-playwright`），也可以不下载，
启动时用环境变量指定二进制路径兜底：

```bash
PW_CHROMIUM_PATH=~/.cache/ms-playwright/chromium-1254/chrome-linux64/chrome npm start
```

（服务写默认 `playwright.config.ts` 时会把该路径写入 `launchOptions.executablePath`。）

## 启动

```bash
npm start            # 默认端口 8931
PORT=8931 RUNNER_TOKEN=<可选令牌> npm start
```

- `PORT`：监听端口，默认 `8931`。
- `RUNNER_TOKEN`：设置后，除 `/health` 外所有接口都要求请求头
  `Authorization: Bearer <令牌>`，否则返回 401。
- 任务文件落在 `work/<job_id>/` 下（已 gitignore）。

## 接口摘要

| 方法与路径 | 说明 |
| --- | --- |
| `GET /health` | 健康检查，返回 `{"ok": true, "service": "platform-runner", "playwright": "<版本>"}`，免鉴权 |
| `POST /jobs` | 提交任务。Body：`{"files": [{"path": "case.spec.ts", "content": "..."}], "timeout_seconds": 180, "env": {"BASE_URL": "http://..."}}`，返回 `202 {"job_id": "..."}` |
| `GET /jobs/:id` | 任务状态：`status`（queued/running/passed/failed/error）、`exit_code`、`output`（日志尾部，约 8000 字）、`tests`（解析 JSON 报告得到的用例数组：title/status/duration_ms/error）、`artifacts`（trace/results 是否存在）、起止时间 |
| `GET /jobs/:id/artifacts/trace` | 下载 trace.zip（application/zip 附件），无则 404 |
| `GET /jobs/:id/artifacts/results` | 下载 Playwright JSON 报告原文 results.json，无则 404 |

提交说明：

- `files` 可自带 `playwright.config.ts`；不带时服务自动生成默认配置：
  testDir 为任务目录、超时取请求值、workers=1、trace 全开、失败才截图、
  失败保留视频，reporter 为 JSON（写 `results.json`）+ list。
- 文件路径不允许绝对路径，也不允许 `..` 跳出任务目录。
- 超过 `timeout_seconds` 时服务会杀掉测试进程，任务状态记为 failed，
  并在日志里注明超时。

## 自检

```bash
npm run selftest
```

自检会：构建 → 在 8939 端口启动服务 → 用 `fixtures/` 的静态页与样例用例
（仅用 `getByRole` / `getByPlaceholder` 语义定位）提交一个任务 → 轮询到
终态并断言通过 → 下载 trace 校验为有效 zip。全部通过打印 `SELFTEST PASS`。

## 平台如何接入

平台后端（Django）通过环境变量指向本服务，例如在平台 `.env` 中：

```
EXECUTOR_TS_URL=http://127.0.0.1:8931
```

后端生成用例代码后，调用 `POST /jobs` 提交、轮询 `GET /jobs/:id` 取结果，
执行报告里的 trace 链接指向 `GET /jobs/:id/artifacts/trace`。
