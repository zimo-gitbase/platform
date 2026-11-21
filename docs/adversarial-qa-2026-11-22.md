# 对抗性全量测试报告（2026-11-22）

> 视角：Michael Bolton（证据、质疑、风险）+ James Bach（探索、攻击、别信 happy path）。
> 基线：573 tests 全绿后，对平台自身做攻击性探测；每个发现都补了回归测试。

## 方法与范围

- 后端：`manage.py test tests`（573）、`check`、迁移漂移检查。
- 对抗输入：畸形 JSON、非整数/非数组、越权对象 ID、任意文件路径、云元数据地址、错误协议 scheme。
- UI：Playwright 13 个页面 smoke（console/pageerror/5xx）、i18n 中英切换、命令面板、主题切换、390px 移动端溢出。
- 不做：真实第三方系统、并发压力下的数据库竞态（SQLite 无行锁），这些在“残留风险”里列明。

## 发现与修复

| # | 发现 | 影响 | 修复 | 回归测试 |
|---|---|---|---|---|
| 1 | 隔离中间件未覆盖 `reproduction_id/device_id/batch_id/check_id/job_id/recipe_id/run_id` | 跨项目 IDOR：登录成员可读取/运行/释放他项目对象 | `apps/core/isolation.py` 补齐对象→项目解析；`run_id` 兼容 exploratory/security/pipeline | `test_isolation_idor` |
| 2 | `viewer` 角色未被强制只读 | 只读成员可注册设备、写任务、改配置 | 隔离中间件对非安全方法校验角色（owner/admin/tester 才可写） | `test_isolation_idor.ViewerReadOnlyTest` |
| 3 | `user_id/keep/days/limit/interval_hours/interval_minutes/days` 等非整数 → 500 | 畸形请求把服务打成 500，暴露异常文本 | 全部改为 400 + 明确字段名 | `test_adversarial_inputs*` |
| 4 | `assertions/apply` 缺当前版本 → 500；只传 API 断言时“成功但 0 条” | 误导性成功 | 缺版本 400；无 db+sql 断言 400 | `test_adversarial_inputs2` |
| 5 | `/log-check` 可读任意文件（`/etc/passwd`） | 服务器文件读取 | 路径限定项目 code_path 或 `PLATFORM_LOG_DIRS` | `test_adversarial_inputs4` |
| 6 | `host_allowed` 把 `169.254.169.254` 当内网放行 | SSRF 读云元数据 | 链路本地地址一律拒绝（含 fe80::） | `test_ssrf_guard` |
| 7 | UI 探索接受 `ftp://` base_url | 误导为“已执行/跳过” | 只接受 http/https | `test_adversarial_inputs2` |
| 8 | Appium `capabilities`/`steps` 类型错误 | 驱动内 500/AttributeError | 执行前校验并返回明确失败 | `test_adversarial_inputs3` |
| 9 | 390px 移动端顶栏/面包屑横向溢出 239px | 手机页面可横向滚动、布局破 | 窄屏隐藏次要文案、面包屑 overflow 裁剪、操作区换行 | Playwright mobile smoke |
| 10 | `PLATFORM_FERNET_KEY` 未设置时警告称“加密不工作” | 误导运维 | 改为说明回退 SECRET_KEY、生产建议专用 key | `test_secrets` |

另修复：`run-concurrent n`、`plans/testcase_ids`、`schedule interval`、`task-check config/interval`、`trend days`、`risk limit`、`gate min_coverage`、`assistant args`、`log patterns` 的类型校验。

## 验证结果

- 后端：**573 tests 全绿**；`check` 无问题；无迁移漂移。
- 前端：`vite build` 通过；Playwright smoke 13 页无 console/pageerror/5xx。
- UI 交互：中/EN 切换与持久化、命令面板、主题切换通过；390px 页面无横向溢出。
- 上传图片/大数据未测；真实设备/第三方未在本轮范围。

## 残留风险（未修，明确记录）

1. **并发写竞态**：同一用例并发 apply 断言/生成版本可能撞唯一约束；SQLite 下未做并发测试，生产 MySQL 需事务/重试。
2. **TaskCheck 的 URL 探测**（GraphQL/WS/gRPC/队列）未统一走 `host_allowed`；有成员权限的人可让平台探测内网服务（产品本意如此，但应加项目级开关/白名单）。
3. **CLI/SUT 测试执行**允许 `python -c` 等命令，属“测试执行”能力，但多成员场景下等于可执行代码；需要环境隔离（容器/低权限）才能开放给非 Owner。
4. **DNS rebinding**：当前非 IP 主机名直接拒绝，未做解析后再校验；若未来允许域名需补。
5. 移动端仅修了 390px 横向溢出，未做完整响应式/无障碍回归。
