# UI 层探索式测试（Playwright 随机/边界操作 + 错误采集）

概念图纸里的「探索式测试」原先只覆盖接口层（`apps/testcases/exploratory.py`：真实 HTTP 变异、5xx 建单）。
本文补 UI 层：把真实页面交给 Playwright，随机点击可交互元素、灌边界文本，同时采集页面错误作为证据。
实现文件：

- 生成器：`backend/apps/codegen/services.py` → `generate_ui_explore_ts(base_url, seed=1, clicks=10)`
- 端点：`backend/apps/executions/views.py` → `run_ui_explore_view`（路由 `/api/testcases/<id>/run-ui-explore`）
- 模板：`runner/templates/ui-explore.spec.ts`
- 验收测试：`backend/tests/test_ui_explore.py`

## 用法

前置：runner 服务已启动并配置 `EXECUTOR_TS_URL`（见 `runner/README.md`），用例带 `platform:web` 标签。

```bash
curl -s -X POST http://127.0.0.1:8000/api/testcases/12/run-ui-explore \
  -H 'Content-Type: application/json' \
  -d '{"base_url":"http://127.0.0.1:5173/","clicks":10,"seed":1}' | python -m json.tool
```

返回：

```json
{
  "status": "passed | failed | skipped",
  "engine": "playwright-ts",
  "output": "runner 原始输出（含 [ui-explore] 摘要行）",
  "errors": ["pageerror/5xx/requestfailed 证据行"],
  "skipped": false,
  "base_url": "http://127.0.0.1:5173/",
  "seed": 1,
  "clicks": 10,
  "runner_job_id": "…",
  "tests": [{"title": "UI 探索式测试 seed=1 clicks=10", "status": "passed", "error": ""}]
}
```

参数：

| 字段 | 默认 | 说明 |
| --- | --- | --- |
| `base_url` | 必填 | 被测页面地址；缺失返回 400 |
| `clicks` | 10 | 点击次数，夹到 1~50 |
| `seed` | 1 | 随机种子，同 seed 操作序列可复现 |
| `timeout` | 120 | 执行超时秒数，夹到 10~600 |

行为：

- 用例无 `platform:web` 标签 → 400（UI 探索需要浏览器页面）。
- 未配置 `EXECUTOR_TS_URL` 或服务连不上 → `status=skipped`，**不建缺陷**（属环境问题）。
- 真实失败 → `status=failed`，`errors` 里带证据，**不自动建单**：探索式结果由人确认后再决定是否建缺陷。
- 生成的 spec 里地址/种子/点击次数是字面量，同时仍可被 `BASE_URL` / `UI_EXPLORE_SEED` / `UI_EXPLORE_CLICKS` 覆盖；
  `UI_EXPLORE_STRICT=0` 把结束断言放宽为「只出证据、不判失败」。

## 生成的 spec 做了什么

1. **打开页面**：`page.goto(BASE_URL)`，等 `networkidle` 最多 5s（超时不失败）。
2. **随机点击**：每轮重新采集 `button, a, [role="button"], input[type=button|submit|reset]`，
   过滤不可见/禁用元素后按 LCG 随机选一个点击；单次点击 1.5s 超时，失败只记证据。
3. **边界输入**：对可编辑的 `input`（排除 checkbox/radio/file/hidden/按钮）和 `textarea`
   依次灌入空串、512 字符长串、`<script>alert(1)</script>`、`'; DROP TABLE users;--`、emoji、`-1`、`0`、64 位数字、`%00%0d%0a`。
4. **错误采集**：
   - `pageerror`（未捕获异常）
   - `console` 中 `type() === 'error'`
   - `requestfailed`（含失败原因）
   - `response` 状态码 ≥ 500
   全部写入附件 `ui-explore-evidence`（JSON），并在 stdout 打印 `[ui-explore]` 摘要行。
5. **结束断言**（默认严格）：`pageerror` 为空、无 5xx、无 `requestfailed`；console error 只作证据不断言。
6. **可复现**：LCG（`Math.imul(state, 1664525) + 1013904223`）驱动候选选择与边界文本选择，
   同一 `seed` + 同一页面快照 → 同一操作序列，失败可按 seed 重放。

## 安全边界（为什么它敢点）

- **只操作当前页面**：不做 URL 发现、不爬站、不遍历链接；跨站跳转一旦发生，记录证据并 `goto(BASE_URL)` 返回。
- **跳过危险词**：元素文本或 `href` 命中
  `删除 / 支付 / 退出 / 注销 / 卸载 / 清空 / delete / remove / pay / logout / sign out / uninstall / clear`
  即跳过（大小写无关，子串匹配）。
- **跳过外部链接**：`target=_blank`、`mailto:`、`tel:`、`javascript:`、协议相对 `//`、
  绝对 `http(s)` 且与 `BASE_URL` 不同源 → 一律不点。
- **边界输入不提交**：只 `fill`，不按 Enter、不点提交按钮（除非提交按钮本身被随机选中，且它不带危险词）。
- 仍然是**真实写操作风险**：在开发/测试环境对可写数据执行；不要指向生产环境。
  建议先给被测账号只读权限，或用一次性测试库。

## 未验证真实站点说明

- 本功能的自动化验收只覆盖：生成器产物内容（种子/过滤/断言/边界文本）、端点契约
  （400、skipped、成功/失败透传、clicks 夹取），TS 执行服务用 mock 模拟。
- **没有对真实站点做过端到端运行验证**：本仓库当前环境未启动 runner 与浏览器，
  也没有可用的被测站点。真实页面的选择器命中率、动态路由、SPA 重渲染、iframe/shadow DOM
  等情形需要在目标环境实测；`runner/templates/ui-explore.spec.ts` 可先在本地页面试跑：

  ```bash
  cd runner
  npx playwright install chromium
  BASE_URL=http://127.0.0.1:5173 UI_EXPLORE_SEED=1 UI_EXPLORE_CLICKS=10 \
    npx playwright test templates/ui-explore.spec.ts
  ```

- 已知限制：iframe / shadow DOM 内部元素不会被采集；需要登录态的页面要先由外部注入 cookie/storage；
  随机点击可能打开弹窗或遮罩导致后续点击超时（记入 `skipped` 证据，不算失败）。
