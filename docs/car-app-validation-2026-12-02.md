# 华利乐境车机版 · 平台真实执行验证（2026-12-02）

## 结论

平台可以把「华利乐境·车机」Android App 从 0 冷启动跑通到驾驶舱交互：

- 清空 App 数据 → 启动 → 处理 Android 13+ 通知权限 → 断言前台包名 → 校验「未在播放」→
  切换「点歌 / 歌单」「搜索」「设置 / 同步」→ 截图 → 采集移动端元素，**result 2984 passed**。
- 页面路径：平台 → 测试管理 → TC-086 → 「平台执行（android）」，同一套配置在 UI 上执行通过。
- 执行过程中发现并修复了平台侧的 3 个真实问题，另发现 1 个 App 侧返回键问题（BUG-008）。

| 项目 | 值 |
| --- | --- |
| 被测 App | `com.lihuayang.bilimusic.car`，versionName `2026-12-01.04` |
| 安装包 | `/Users/mac/projects/bili-music/app-car/bili-music-car-2026-12-01.04.apk` |
| 模拟器 | AVD `1`，2560×1440，Android 15（15.6 英寸车机比例） |
| Appium | 4.0.0 @ `http://127.0.0.1:4723` |
| UiAutomator2 | 9.3.0 |
| 平台执行驱动 | `appium-webdriver`（`backend/apps/executions/appium.py`） |
| 数据 | 本地 SQLite 副本，未改动生产数据 |

## 真实执行结果

| result | 用例 | 结果 | 说明 |
| --- | --- | --- | --- |
| 2976 | TC-086 | failed | 修复前：`Locator Strategy 'text' is not supported`，自动建 BUG-007 |
| 2977 | TC-086 | passed | 定位策略适配后首次通过 |
| 2978/2979 | TC-086 | failed | 首次启动被系统通知权限弹窗挡住（`permissioncontroller` 在前台） |
| 2980 | TC-086 | passed | 加入可选点击权限弹窗后，驾驶舱全流程通过 |
| 2981 | TC-088 | failed | Home 切后台/回前台通过；连续返回后 App 仍在前台，自动建 BUG-008 |
| 2982 | TC-086 | passed | 从平台用例详情页点击「平台执行」通过 |
| 2983 | TC-086 | passed | `capture_elements=true`，采集 47 个移动端元素 |
| 2984 | TC-086 | passed | **从 0 开始**：`clear_app_data` → 冷启动 → 权限 → 驾驶舱 → 切 Tab |

证据截图：

- 冷启动驾驶舱：`backend/media/evidence/run-49/appium-10.png`
- 点歌/歌单：`backend/media/evidence/run-49/appium-14.png`
- 设置/同步：`backend/media/evidence/run-49/appium-18.png`
- 元素采集：`GET /api/projects/8/elements/mobile` → `车机驾驶舱` 47 个元素

## 修复的平台问题

### 1. Appium 不接受 `text` 定位策略（BUG-007）

元素库和用例生成器都使用 `text`（Android XML 的 `text` 属性）。UiAutomator2 没有名为
`text` 的 locator strategy，原样透传会得到 `invalid selector`。

修复：`backend/apps/executions/appium.py` 新增 `adapt_locator()`：

- Android：`text` → `-android uiautomator` + `UiSelector().text("…")`
- Android：`text contains` → `UiSelector().textContains("…")`
- iOS：`text` / `text contains` → `-ios predicate string`
- 已支持的 `id` / `accessibility id` / `class name` / `xpath` 保持原样

BUG-007 已标记为 `fixed`，并在缺陷版本记录里写明复跑通过。

### 2. App 用例在详情页看不到「平台执行」

原前端只认 `platform:*` 标签。AI 生成的 App 用例通常只有 `kind=app` + `android` 标签，
因此详情页不渲染「平台执行」面板；后端也会因为拿不到 platform 返回 400。

修复：

- `frontend/src/views/TestCaseDetail.vue`：无 `platform:*` 时，`kind=app` 推断
  `android` / `ios`，面板正常显示「平台执行（android）」。
- `backend/apps/executions/views.py`：`run-platform` 在缺少 platform 时，按 App 用例
  标签里的 android/ios 推断，避免 UI 与 API 行为不一致。

### 3. 缺少真机/车机常用动作

`AppiumDriver` 新增：

| 动作 | 用途 |
| --- | --- |
| `find_click_optional` | 系统权限/引导弹窗可能出现也可能不出现，找不到不判失败 |
| `press_key` | `home` / `back` / `enter` / `app_switch` 等按键 |
| `activate_app` | 从后台拉回被测 App |
| `assert_foreground` / `assert_background` | 断言当前前台包名，验证切后台/回前台 |
| `clear_app_data` | Android `mobile: clearApp`，用于真正的「从 0 开始」 |

另修正测试计划对 App 用例的跳过原因：不再笼统写「未生成代码」，而是明确提示
「App 用例请到用例详情使用『平台执行』运行（需要 platform_run 配置）」。
测试计划仍只执行已生成代码的 API/UI 用例，这是当前架构边界。

## 验证

```bash
cd backend
/Users/mac/projects/platform/backend/.venv/bin/python manage.py test \
  tests.test_appium tests.test_mobile_elements tests.test_devices tests.test_adversarial_inputs3
# Ran 49 tests ... OK

cd frontend && npm run build
# ✓ built in 5.58s
```

## 未覆盖 / 待跟进

- **TC-087 / TC-089 / TC-050~TC-052**：需要绑定同步码后的真实歌单、>20MB 音频和 5 分钟
  连续播放。本次环境没有可用同步码和媒体内容，未伪造通过。
- **BUG-008（App 侧）**：Home 切后台、回前台正常；但连续返回后 App 仍在前台，
  未见「再按一次退出」的二次确认行为；手动点系统返回键时出现过一次直接退回桌面。
  需要 App 侧确认 `__bmHandleBack` 在车机页面结构下是否始终返回 `true`。
- 测试计划暂不支持直接执行 App 用例；单条 App 用例请走「平台执行」。
