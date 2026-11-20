# 真实环境验证记录（2026-11-21）

> 目的：把“协议层验证”升级为“真实设备/真实 broker 跑通”，所有记录可回查；未跑通的不写“通过”。

## 1. iOS 模拟器 + Appium（真实执行）

- 主机：macOS（darwin）；iOS 模拟器 **iPhone 17 / iOS 26.3**（`xcrun simctl boot` 启动）。
- 工具：Appium **4.0.0**（本地 `tools/appium`）；XCUITest 驱动 **13.5.0**。
- 平台链路：`POST /api/testcases/5568/run-platform` → `ExecutionResult#2563`（run 23）→ `passed`。
- 证据：会话 `7a849412-bdf8-4c11-a3e6-13c8c575fd8b`；截图 `backend/media/evidence/run-23/appium-1.png`；
  page source 首段为 `XCUIElementTypeApplication`（真实 Settings 应用）。
- 过程中发现并修复：Appium W3C 要求非标准 capabilities 带 `appium:` 前缀，
  驱动现会自动归一化（`normalize_caps`），否则真实设备返回 400。
- 用例：项目 `VERIFY` / `V-IOS-1`（`platform:ios`，Settings `com.apple.Preferences`，截图 + page_source）。

## 2. RabbitMQ（真实 broker）

- 容器：`platform-rabbit`（rabbitmq:3-alpine），5672，guest/guest。
- 队列 `platform-check` 发布 2 条消息；适配器实测：
  - `max=1` → `passed=False`（messages=2）
  - `max=5` → `passed=True`
- 平台记录：TaskCheck `RabbitMQ 深度(真实 broker)`（id=4）→ `status=pass`。

## 3. Kafka（真实 broker）

- 容器：`platform-kafka`（apache/kafka:3.9.0，KRaft，9092），健康启动。
- 建 topic `verify-topic`、消费组 `verify-group`：消费 6 条并提交后，`kafka_lag` 返回
  `total_lag=0 / partition_count=1`；提交前无位点时返回 error（语义正确）。
- TaskCheck `Kafka 消费 lag(真实 broker)`（id=7）→ `pass`。
- 修复：`kafka-python 3.x` 移除 `api_version_auto_timeout_ms`，适配器已去掉该参数。

## 4. Android 模拟器 + Appium（真实执行）

- SDK：`~/Library/Android/sdk`；emulator + `system-images;android-35;google_apis;arm64-v8a`；AVD `platform_api35`（Android 15，1080x2400）。
- Appium 4.0.0 + UiAutomator2 9.3.0；Appium 进程需 `ANDROID_HOME`，否则会话创建 500（已实际踩到）。
- 平台链路：`POST /api/testcases/5570/run-platform` → `ExecutionResult#2566`（run 29）→ `passed`。
- 证据：会话 `e53db9f9…`；截图 `backend/media/evidence/run-29/appium-2.png`（真实 Settings 页面）；
  page_source 为 Android XML。
- 用例：项目 `VERIFY` / `V-AND-1`（`platform:android`，Settings，sleep 2 + 截图 + page_source）。

## 5. 仍受限

- Windows 桌面：无 Windows 主机（WinAppDriver/Appium Windows 路径未实测）。
- bili-music 生产 DSN：仓库无 `.env`/凭据，数据断言仍 409；需要用户提供只读 DSN。
- SQS：未起 LocalStack；适配器代码在，未真跑。

## 6. PostgreSQL 数据断言（真实库）

- 容器 `platform-pg`（postgres:16-alpine，5433）；表 `verify_orders`。
- 项目 `VERIFY` 配置 DSN 后，用例 `V-PG-1` 数据断言：
  - 无违规数据 → `passed`，返回 0 行（真实 SELECT）。
  - 插入 amount=-5 → `failed`，自动建 BUG（BUG-001），失败路径真实走通。
- 过程中发现并修复：PostgreSQL 返回 `Decimal` 导致证据 JSON 序列化 500，`dbcheck.jsonable` 统一转换。


## 7. GraphQL / WebSocket（真实服务进程）

- GraphQL：本机 HTTP 服务（4020），`graphql_query` 路径断言 `user.name` → pass；
  不存在路径 `user.email` → fail（HTTP 200 但 data 路径为空）。
- WebSocket：本机 `websockets` 回显服务（4021），发送 `hello` 收到 `echo:hello` → pass；
  期望不匹配 → fail（不建缺陷）。
- TaskCheck：`GraphQL 查询(真实服务)` id=5、`WebSocket 回显(真实服务)` id=6 → 均 pass。


## 8. Appium 设备池（真实执行）

- 项目 `VERIFY` 注册设备 `android-emu`（emulator-5554 → Appium 4723）。
- 用例 `V-POOL-1` 配置 `use_pool=true`，经 `POST /run-platform` 自动租用设备：
  `ExecutionResult#2567`（run 30）→ `passed`；执行后设备状态回到 `idle`、租约清空。
- 再注册 iOS 设备 `ios-sim`（iPhone 17）；用例 `V-POOL-IOS` 经 `use_pool` 执行：
  `ExecutionResult#2568`（run 31）→ passed；两台设备执行后均回 `idle`。
- 说明：租约/释放/证据（设备名）在 Android 与 iOS 真实设备上均走通。

## 9. SQS（LocalStack）与 Celery（真实 worker）

- LocalStack `platform-localstack`（SQS，4566）；队列 `platform-verify` 3 条消息：
  `sqs_depth` max=1 → fail、max=5 → pass；TaskCheck id=8 pass。
- Celery 5.7 worker 连 RabbitMQ，队列 `celery`：发布任务后深度保持 0（被消费）；
  `celery_queue` max=0 → pass；TaskCheck pass。
- 适配器补 SQS `access_key/secret_key/session_token` 配置（LocalStack/AWS 均可）。

## 10. Web / Playwright TS（真实 runner）

- runner 1.65.0（8931）启动；静态页面 `http://127.0.0.1:4022`（UTF-8）。
- 通过 `ts_client.run_ts_spec` 提交 spec：标题断言 + `h1` 文本断言 → `passed`；
  `tests[0].status=passed`，trace/结果产物均生成（job `job_d464b72599c99121`）。
- 首跑失败原因：静态页缺 `meta charset`，浏览器按 latin-1 解码导致中文断言失败——
  属测试环境问题，修正页面后通过；这本身验证了 runner 会如实报失败而不是假通过。

## 11. 移动元素库（真实采集）

- 用例 `V-AND-1` 开启 `capture_elements=true`，Android 模拟器执行 `#2569` passed；
  `page_source` 自动解析落库：GET `/api/projects/7/elements/mobile` → **1 页 / 22 元素**（android）。
- 触发方式与 selector 规则见 `docs/elements-mobile.md`。

## 12. UI 层探索式（真实浏览器）

- runner 1.65.0 + 本地页面 `http://127.0.0.1:4022`；`POST /api/testcases/5573/run-ui-explore`
  `{base_url, clicks:3, seed:1}` → `status=passed`，`[ui-explore]` 摘要独立返回（pageerror/5xx/requestfailed=0）。
- 说明：页面无交互元素时 clicks=0 仍通过；失败只回证据、不建单。
