# Appium 执行驱动（阶段 6+）

> 2026-11-20　｜　目标：用一个 Appium 地址驱动 Android/iOS/Windows/macOS，不再要求每台机器装一套本地方案。

## 1. 实现

- `apps/executions/appium.py`：W3C WebDriver HTTP 客户端（`requests`），无额外 SDK。
  - `GET /status` 可用性检测；
  - `POST /session`（caps 合并默认值 + 自定义）；
  - `POST /session/{id}/element`、`click`、`value`、`GET text`、`GET screenshot`、`GET source`、`DELETE /session`。
- 步骤动作：`find_click` / `find_click_optional` / `find_send_keys` / `find_text_contains` / `find` /
  `screenshot` / `page_source` / `sleep` / `tap` / `swipe` / `long_press` / `press_key` /
  `activate_app` / `assert_foreground` / `assert_background`。
- 定位策略适配：元素库产出的 `text` / `text contains` / 简写 `class name` 会转换成
  UiAutomator2（Android）或 XCUITest（iOS）支持的策略。Appium 没有名为 `text` 的
  locator strategy，直接透传会报 `invalid selector`。
- 平台默认 capabilities：
  - android → UiAutomator2；ios → XCUITest；windows → Windows；macos → Mac2。
- 路由：`platform_run` 里出现 `appium_url` 或 `driver=appium` → 走 Appium；否则走本地驱动（macOS AppleScript）。
- 证据：会话 id、caps、每步输出、截图路径（MEDIA_ROOT/evidence/run-N）、错误；失败自动建缺陷。
- 环境页：Appium 地址输入 + 测连通；`APPIUM_URL` 环境变量可设默认地址。

## 2. 配置示例

```json
{
  "driver": "appium",
  "appium_url": "http://127.0.0.1:4723",
  "platform": "android",
  "capabilities": {"platformName": "Android", "deviceName": "Pixel_6"},
  "steps": [
    {"action": "find_text_contains", "using": "accessibility id", "value": "title", "expect": "首页"},
    {"action": "screenshot"}
  ]
}
```

### 2.1 车机/真机首启与系统弹窗

Android 13+ 首次启动会弹通知权限，车机省电引导也可能覆盖界面。用例可以这样写：

```json
{
  "capabilities": {"autoGrantPermissions": true, "forceAppLaunch": true},
  "steps": [
    {"action": "sleep", "seconds": 4},
    {"action": "find_click_optional", "using": "id",
     "value": "com.android.permissioncontroller:id/permission_allow_button"},
    {"action": "find_click_optional", "using": "text", "value": "以后再说"},
    {"action": "assert_foreground", "package": "com.example.app"},
    {"action": "press_key", "key": "home"},
    {"action": "assert_background"},
    {"action": "activate_app", "app": "com.example.app"},
    {"action": "assert_foreground"},
    {"action": "screenshot"}
  ]
}
```

`find_click_optional` 找不到元素时不判失败，适合系统弹窗、引导层这类“可能出现也可能不出现”的元素。

## 3. 验证

- 用**假 Appium HTTP 服务**验证协议：session 创建（caps 被正确提交）、元素查找/文本断言、截图落盘、session 删除、未知动作失败建单、不可达 409。
- 真实设备执行需要：Appium Server + 对应 driver + 设备/模拟器；平台不会在没有 Appium 时伪造结果。

## 4. 老博/老巴对抗测试

| 问题 | 处理 |
|---|---|
| 会话在异常时泄漏 | `finally` 中 DELETE /session（假服务已验证被调用） |
| Appium 不可达会不会假通过 | `/status` 失败 → 409，不建执行结果 |
| 未知动作/元素找不到 | 记录错误 → 失败 + 建缺陷，不静默跳过 |
| 远程地址是否可信 | 只允许用户配置的 URL；证据记录 appium_url，便于审计；生产建议内网/HTTPS |
| 截图是文本还是二进制 | base64 解码后落 PNG，测试校验文件存在 |

## 5. 边界

- 真实 Android/iOS/Windows 执行尚未在本机联调（无 adb、无启动模拟器、无 Windows 主机）；当前为**协议层验证 + 明确错误**。
- 不支持 Appium 的 W3C actions（多点触控/手势序列），仅元素级操作。
- 未做并发会话池/设备分配；多设备需外部 Appium 或设备云。

## 6. 环境页新增

- Appium 卡片除连通性外，会读取 `/appium/drivers` 展示已安装驱动；旧版 Appium 没有该接口时明确说明“不影响连通性”。
