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
- 实测 `KafkaAdminClient.list_topics()` 连接成功（空 topic 列表）。
- 说明：`kafka-python 3.x` 移除了 `api_version_auto_timeout_ms`，适配器需去掉该参数后才可跑（已列入修复）。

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
