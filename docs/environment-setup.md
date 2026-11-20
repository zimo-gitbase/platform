# 环境准备指南（平台执行）

> 入口：左侧「概览 → 环境准备」（`/environment/:projectId`），或 `GET /api/projects/{id}/environment-check`。
> 原则：**只检测与给命令，不自动安装**；缺环境时执行请求明确 409，不伪造结果。

## 1. 会检测什么

| 平台 | 检查项 | 可用条件 |
|---|---|---|
| macOS 桌面 | osascript / screencapture / open | 三者都在 PATH（系统自带） |
| Android | adb、`adb devices` 中 device 状态设备 | adb + 至少一台设备/模拟器 |
| iOS | xcrun、`simctl list devices booted` | macOS + 已启动模拟器 |
| Windows | 是否 Windows 主机、WinAppDriver | Windows 主机 + WinAppDriver（未接入） |
| Appium（可选） | 4723 端口/`APPIUM_URL` 连通性 | Appium Server 在跑 |

页面会显示每个检查项的路径/版本/错误原因，并给出可复制的安装命令与官方文档链接。

## 2. 常用安装命令（macOS）

```bash
# Android
brew install --cask android-platform-tools
adb devices
# 启动 Android Studio 模拟器或连接真机后，点「重新检测」

# iOS
xcode-select --install          # 如未装 Xcode 命令行工具
open -a Simulator               # 或在 Xcode 里启动模拟器
xcrun simctl list devices booted

# Appium（可选，统一 Android/iOS/Windows 的远程方案）
npm i -g appium
appium driver install uiautomator2 xcuitest
appium                          # 默认 http://127.0.0.1:4723
```

Windows 主机：

```powershell
# 安装 WinAppDriver（或 Appium）
winget install AppiumDevelopers.WinAppDriver
# 启动 WinAppDriver.exe
```

Linux：`sudo apt install android-tools-adb`；iOS/macOS 应用需要一台 Mac 执行机。

## 3. 装完复检

1. 回到「环境准备」页点「重新检测」；
2. 对应平台变为「可用」后，用例详情「平台执行」或 `POST /api/testcases/{id}/run-platform` 即可执行；
3. 仍不可用时，错误信息会带具体原因（缺命令 / 无设备 / 非目标系统），并提示到本页查看命令。

## 4. macOS 首次自动化权限

系统设置 → 隐私与安全性 → 辅助功能 / 屏幕录制：给运行平台的终端（或 Python）授权，否则 AppleScript 控制与截图会被系统拒绝。截图默认是可选证据，权限缺失不会伪造通过，但会写进执行证据。

## 5. 不会做什么

- 不自动 `brew install`/`npm i`，不修改系统设置；
- 不在没有设备/驱动时生成“通过”结果；
- 不把 Appium 未连接误判成平台可用（当前 Appium 仅做连通性检测，驱动接入是后续项）。

---

## 6. 执行机 OS 与 Windows 指导（2026-11-20 补）

- 「环境准备」页顶部新增 **执行机 OS** 选择（自动 / Windows / macOS / Linux）：在 Mac 上也能查看 Windows 侧需要什么；页面同时显示“实际执行机 OS”与“正在查看的指导 OS”。
- Windows 命令已补成可直接复制：
  - Android：`winget install --id Google.PlatformTools -e`，或解压后 `$env:Path += ";$env:USERPROFILE\platform-tools"` 并写回用户 PATH，再 `adb devices`。
  - Windows 桌面：`winget install OpenJS.NodeJS.LTS` → `npm i -g appium` → `appium driver install uiautomator2`；或下载 WinAppDriver MSI（PowerShell 安装命令已给）。
- 新增 **TS 执行服务** 卡片：检测 `EXECUTOR_TS_URL`（默认 `http://127.0.0.1:8931/health`），远程时只改这个地址，不用本机装驱动。
- **Appium 地址** 输入框：填 `http://<host>:4723` 后点“测连通”，可用即显示 Appium 卡为可用；说明文字从“本机安装”变成“填地址 + 测连通”。

> 注意：Windows 应用的真实执行仍需 Windows 执行机（WinAppDriver 驱动尚未接入）；Appium 目前只做连通性检测，执行驱动是后续项。
