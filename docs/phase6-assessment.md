# 阶段 6 自评（全平台执行驱动）

> 2026-11-20　｜　环境：macOS 15.7.7（osascript/screencapture 可用；adb 缺失；无已启动 iOS 模拟器；无 Windows 主机）

## 1. 交付

| 能力 | 状态 | 说明 |
|---|---|---|
| 驱动注册表 | ✅ | `apps/executions/drivers.py`：macos / windows / android / ios，统一 `available()/run()` 契约 |
| macOS 桌面驱动 | ✅（真实执行） | AppleScript 步骤（applescript/launch/sleep/assert_frontmost）+ `screencapture` 取证；证据含步骤输出与截图路径 |
| Android 驱动 | ✅（检测+执行器） | `adb devices` 可用性检测；shell/截图（二进制 exec-out，已修复文本解码问题） |
| iOS 驱动 | ✅（检测+执行器） | `xcrun simctl`；launch/screenshot；无 booted 设备时明确不可用 |
| Windows 驱动 | ⛔ 明确不可用 | 非 Windows 主机；WinAppDriver 未接入，`available=false` 并给原因 |
| 执行入口 | ✅ | `POST /api/testcases/{id}/run-platform`：平台驱动 + `platform_run` 配置；不可用/缺配置 409 |
| 普通执行入口 | ✅ | 未适配平台仍 409；macOS 可用时提示改用 run-platform |
| 能力接口 | ✅ | `GET /execution-capabilities` 返回 supported/unsupported + 驱动状态与原因 |
| 前端 | ✅ | 用例详情出现「平台执行」区（JSON 配置 + 执行 + 状态/输出/截图/BUG） |
| 测试 | ✅ | 7 条驱动测试，其中 macOS 真实 `osascript` 跑 `return 2+2` 断言输出 4；全量 201 通过 |

## 2. 老博/老巴对抗测试

| 发现 | 处理 |
|---|---|
| `ok, reason = driver.available()` 覆盖了响应助手 `ok`，导致 **500** | 变量改名 `available`，加真实接口测试 |
| Android 截图把 PNG 当文本解码（`text=True`）会损坏图片 | 新增 `_exec_bytes`，`exec-out screencap` 走二进制 |
| 没有设备/驱动时会不会“造”结果 | `available()` 返回 false + 原因，接口 409；不产生 ExecutionResult |
| macOS 截屏可能因权限失败 | 截图默认可选（`required` 才判失败），失败记入证据不伪造 |
| 配置缺失怎么办 | 明确 409 “缺少 platform_run 配置”，不猜步骤 |
| Windows 在 Mac 上被误判可用 | 主机平台检查，返回“当前主机不是 Windows” |

## 3. 判定

- **macOS：真实执行完成**（脚本/启动/前台断言/截屏证据）。
- **Android/iOS：驱动与检测完成**；本机缺 adb / 无 booted 模拟器，实际设备执行需在有设备的环境联调（不会假装通过）。
- **Windows：未实现**（需 Windows 主机 + WinAppDriver）。
- 阶段 6 目标“全平台执行”**部分完成**：框架与拒绝边界完成，真实设备覆盖受环境限制。

## 4. 下一步（阶段 7–8）

- 阶段 7：gRPC/Kafka/RabbitMQ/SQS/Celery 能力契约与适配器（无 broker 时明确不可用）。
- 阶段 8：ISO/IEC 29119 过程与报告模板映射。
