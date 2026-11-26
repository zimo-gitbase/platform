# 变更记录（2026-11-25）

> 分支：`arena/e887f1c8-platform`

## 1. 架构收敛：移除 NestJS (`api/`)，确定 Django 为唯一后端
- 删除 `api/` 目录（NestJS + Prisma 后端及迁移脚本）。
- 删除 `start-api.sh` 启动脚本。
- 后续所有新功能与维护统一收敛至 `backend/`（Django 4）+ `frontend/`（Vue 3）+ `runner/`（Playwright TS 执行服务）。

## 2. 分布式任务队列与资源隔离（Celery + Redis）
### 2.1 Celery 基础配置与队列路由
- 新增 `backend/config/celery.py`：
  - 拆分 4 个专用队列：`default`、`heavy_cpu_mem`、`security`、`device`。
  - 路由规则：性能压测（`apps.perf.tasks.*`）与元素抓取（`apps.elements.tasks.*`）走 `heavy_cpu_mem`；安全扫描（`apps.secscan.tasks.*`）走 `security`；故障演练与 Appium 执行走 `device`；一键全流程编排（`apps.pipeline.tasks.*`）走 `default`。
  - 设置 `worker_prefetch_multiplier = 1`、`task_acks_late = True`、`task_soft_time_limit = 1800`、`task_time_limit = 1860`。
- 更新 `backend/config/__init__.py` 与 `backend/config/settings.py`：导出 `celery_app` 并接入 `REDIS_URL` / `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` 等配置。

### 2.2 资源隔离与防冲突
- 新增 `backend/apps/core/resource_isolation.py`：
  - `project_resource_lock`：基于 Redis 的项目级分布式互斥锁（Redis 不可用时自动降级为进程内线程锁），防止同项目重型任务并发冲突。
  - `PortPool`：基于 Redis 的动态端口池（如 ZAP `8090-8190`），任务结束自动释放端口。

### 2.3 任务异步化改造
- 新增 `backend/apps/pipeline/tasks.py`（`run_pipeline_task`），并更新 `backend/apps/pipeline/services.py` 的 `start_pipeline()`，优先使用 `.delay()` 异步投递（不可用时回退 `threading.Thread`）。
- 新增 `backend/apps/elements/tasks.py`（`run_crawl_task`），并更新 `backend/apps/elements/crawler.py` 的 `_start_thread()`，优先使用 `.delay()` 异步投递。
- 新增 `backend/apps/perf/tasks.py`（`run_k6_perf_task`）与 `backend/apps/secscan/tasks.py`（`run_secscan_task`，集成 ZAP 动态端口池）。

## 3. 容器化 Worker 编排
- 更新 `docker-compose.yml`：新增 `worker-heavy`（2.0 CPU / 2G）、`worker-security`（1.5 CPU / 1536M）、`worker-default`（1.0 CPU / 1G）三个按队列隔离的 Celery Worker 服务。

## 4. 外部生态对接（多渠道告警 + CI 门禁评论回写）
- 新增 `backend/apps/core/notifications.py`：统一告警网关 `send_alert()`，支持 **飞书**（含签名校验）、**钉钉**（含加签）、**企业微信** Webhook 及 **邮件（SMTP）** 推送。
- 新增 `backend/apps/core/ci_comment.py`：支持生成 Markdown 门禁报告（`format_gate_markdown()`），并向 **GitHub PR**（`post_github_pr_comment()`）与 **GitLab MR**（`post_gitlab_mr_comment()`）自动回写门禁评论。

## 5. 设备云对接（OpenSTF / Sonic）
- 新增 `backend/apps/executions/device_cloud.py`：提供 `list_cloud_devices()`、`acquire_cloud_device()`、`release_cloud_device()`，支持从 OpenSTF 与 Sonic 设备云拉取在线真机、占用远程 ADB 连接并在执行结束后自动释放。

## 6. 复杂业务鉴权与链式造数引擎
- 新增 `backend/apps/executions/auth_context.py`：
  - `ChainContext`：支持在多步骤 `request_chain` 中按点分路径提取响应变量并自动渲染后续请求中的 `{{var}}` 占位符。
  - `RequestSigner`：支持 `hmac_sha256` 与 `md5_sorted_params` 动态请求签名注入。
  - `RoleAuthPool`：多角色鉴权上下文池，支持静态 Token 与动态登录接口提取并缓存多角色请求头，支撑越权与多角色链路测试。

## 7. 实时日志流与执行机负载监控（SSE）
- 新增 `backend/apps/core/realtime.py`：
  - `publish_task_log()`：基于 Redis Pub/Sub + 历史缓冲（降级内存环形缓冲）实时推送长耗时任务日志与进度。
  - `get_worker_metrics()`：实时采集执行机 CPU 负载、内存余量与 Celery 队列积压。
- 注册 SSE 路由（`backend/config/urls.py`）：
  - `GET /api/stream/tasks/<task_id>/logs/`
  - `GET /api/stream/workers/metrics/`
- 接线与前端承接：
  - `backend/apps/pipeline/services.py`：全流程结束时自动推送 SSE 完成事件、触发告警通知及 PR 门禁评论回写。
  - 新增 `frontend/src/components/WorkerMonitorPanel.vue`：通过 `EventSource` 实时展示执行机 CPU/内存负载、队列积压与任务日志流。

## 8. 基于真实流量的用例生成与回放（Traffic Replay / Shadow Testing）
- 新增 `backend/apps/executions/traffic_replay.py`：
  - `sanitize_data()`：自动识别并脱敏 `password`、`token`、`secret`、`authorization`、`cookie`、`phone` 等敏感字段。
  - `parse_har_traffic()` & `traffic_to_testcase_payload()`：解析 HAR 录制流量并转化为带真实入参与状态码断言的回归用例。
  - `replay_traffic()`：支持向目标测试环境进行 Shadow Testing 流量回放并输出状态码与耗时对比报告。

## 9. AI Self-Healing（UI 自动化自愈）
- 新增 `backend/apps/elements/self_healing.py`：
  - `heal_selector()`：当 Playwright 选择器失效时，结合当前 DOM 快照与历史元素语义，优先调用大模型定位新选择器（不可用时自动降级为 `data-testid` / `aria-label` / 文本启发式匹配）。
  - `heal_and_update_element()`：自愈成功后自动将新选择器写回元素库 `UIElement`。

## 10. 混沌工程稳态假设（Steady State Hypothesis）
- 新增 `backend/apps/chaos/steady_state.py`：
  - `SteadyStateHypothesis`：支持配置 `max_error_rate` 与 `max_p99_ms` 稳态阈值并评估探测样本。
  - `run_steady_state_experiment()`：实现注入前基线校验 → 注入期观测 → 清理后稳态回归判定，以恢复后稳态是否回归作为实验通过标准。

## 11. PR 级精准回归（TIA）与夜间全量组合拳
- 新增 `backend/apps/executions/tia.py`：
  - `select_impacted_testcases()`：实现“公共模块变更自动扩圈全量（`full_fallback`）+ 业务变更精准筛选并强制并入 P0/smoke 核心冒烟兜底（`tia_plus_p0`）”。
  - `build_nightly_full_plan()`：生成夜间 100% 全量回归计划，与 PR 门禁错峰执行。

## 12. 并发优化与 REST API 路由补齐
- `backend/apps/executions/traffic_replay.py`：`replay_traffic()` 升级为基于 `ThreadPoolExecutor` 的并发回放。
- `backend/apps/core/realtime.py`：`get_worker_metrics()` 新增 `redis_connected` 状态字段。
- 新增 `backend/apps/executions/api_extensions.py` 并在 `backend/config/urls.py` 注册以下 REST API：
  - `POST /api/projects/<project_id>/traffic-replay/`
  - `POST /api/projects/<project_id>/tia/select/`
  - `POST /api/projects/<project_id>/chaos/steady-state/`
  - `GET /api/device-cloud/devices/`、`POST /api/device-cloud/acquire/`、`POST /api/device-cloud/release/`

## 13. AI Master Agent Harness（全能测试总控大脑）
- 新增 `backend/apps/aimaster/`：
  - `sandbox.py`：实现半开放沙箱（默认只读不删）与三级权限门禁，高危操作自动输出具体操作、潜在影响与不授权后果。
  - `tools.py`：统一工具注册表（本地只读/受控命令、外网文档抓取、设备云、TIA 精准筛选、稳态假设混沌实验）。
  - `harness.py` & `views.py`：实现 ReAct 调度循环、SSE 实时流式事件推送（`thought` / `tool_call` / `tool_result` / `auth_request` / `ui_action` / `final_report`）以及挂起等待人工「全权授权 / 关键节点确认 / 拒绝」的恢复机制。
- 注册路由（`backend/config/urls.py`）：`POST /api/aimaster/sessions/`、`GET /api/aimaster/sessions/<session_id>/stream/`、`POST /api/aimaster/sessions/<session_id>/authorize/`。
- 新增前端组件 `frontend/src/components/AiMasterDrawer.vue`：对话式指挥官抽屉，支持实时流式输出、高危操作授权弹窗及 `ui_action` 自动路由跳转。

## 14. AI Master Harness 工业级强化（对标 DeepSeek Harness）
- `backend/apps/aimaster/harness.py`：升级为基于 `TOOL_SCHEMAS` 的大模型 Function Calling 动态 ReAct 循环（支持 `max_steps` 与安全降级）。
- 新增 `backend/apps/aimaster/context.py`：实现 `compact_messages()` 上下文窗口摘要压缩与 Redis 会话持久化。
- 新增 `backend/apps/aimaster/container_sandbox.py`：实现基于 Docker 临时容器（`--rm --memory=256m --cpus=0.5 --network=none`）的强隔离执行沙箱及无 Docker 降级。
- 新增 `backend/apps/aimaster/subagent.py`：实现 `run_subagents_parallel()` 并发子代理调度与 `run_with_self_correction()` 参数修正自我纠错重试。
- 新增 `backend/apps/aimaster/tests_harness.py`：覆盖上下文压缩、容器沙箱、子代理并发与自我纠错的单元测试（3/3 通过）。

## 15. 前端入口挂载与 GitHub Actions PR 门禁接入
- `frontend/src/App.vue`：在左侧导航栏挂载 **AI Master 指挥官** 入口按钮及 `AiMasterDrawer` 全局抽屉。
- `frontend/src/views/Pipeline.vue`：挂载 `WorkerMonitorPanel` 实时展示执行机负载与全流程 SSE 日志流。
- 新增 `.github/workflows/pr-tia-gate.yml`：PR 提交流程自动计算 `git diff`，触发 TIA 精准回归筛选与 Harness 单元测试门禁。

## 16. CDP（Chrome DevTools Protocol）专项探测
- 新增 `runner/src/cdp.ts`：基于 Playwright `newCDPSession` 实现 JS 异常捕获、Console Error 监听、弱网模拟（`slow_3g` / `offline`）与内存/DOM 指标采集。
- 新增 `backend/apps/executions/cdp.py` 及 REST 接口 `POST /api/projects/<project_id>/cdp-probe/`。

## 17. 零脚本自主浏览器智能体（Autonomous Browser-Use Agent）
- 新增 `runner/src/browser_agent.ts`：拉起独立高速 Chromium + CDP 会话，通过 `Observe -> Decide -> Act` 循环自动识别可见可交互元素并执行点击/输入，同步采集每步耗时与 JS 异常。
- `backend/apps/aimaster/tools.py`：注册 `run_autonomous_browser` 工具供 AI Master 直接调度。

