# 移动端元素库（Appium page_source → PageObject/Element）

补齐概念图纸「页面/元素地图」的移动缺口：执行完 Appium 用例后，把 `GET /session/<id>/source`
拿到的 page_source 解析成页面（PageObject）+ 元素（UiElement），与浏览器插件采集的元素库共用同一套模型。

- 解析器：`backend/apps/elements/mobile.py`
- 端点：`GET|POST /api/projects/<id>/elements/mobile`
- 挂接点：`backend/apps/executions/appium.py`（执行成功后 best-effort 采集）
- 迁移：`0007_pageobject_platform_pageobject_source`（PageObject 新增 `platform` / `source`）

## 1. 支持的两类源码

| 平台 | automationName | 根节点 | 关键属性 |
| --- | --- | --- | --- |
| Android | UiAutomator2 | `<hierarchy>` + `<node>` | `class` `text` `resource-id` `content-desc` `bounds="[x1,y1][x2,y2]"` `enabled` `clickable` `package` |
| iOS | XCUITest | `<AppiumAUT>` + `<XCUIElementType*>` | `type`(=`name` 前的 tag) `name` `label` `value` `x` `y` `width` `height` `enabled` `visible` |

解析结果每个元素：

```json
{
  "name": "登录", "type": "android.widget.Button",
  "text": "登录", "label": "", "value": "",
  "resource_id": "com.demo.app:id/login_btn", "accessibility_id": "登录按钮",
  "box": {"x": 100, "y": 500, "w": 500, "h": 200},
  "bounds": "[100,500][600,700]",
  "enabled": true, "visible": true, "clickable": true,
  "locators": [{"strategy": "id", "value": "com.demo.app:id/login_btn", "score": 95}]
}
```

- Android 的 `accessibility_id` 取 `content-desc`；iOS 的 `accessibility_id` 取 `name`，`label` 单独保留。
- `box` 统一成 `{x, y, w, h}`（Android 由 `bounds` 换算），与浏览器元素的 `box` 字段同构。
- iOS 缺 `enabled`/`visible` 属性时按 `true` 处理，但 `width/height` 为 0 视为不可见。

## 2. selector 规则（locators 候选）

顺序即优先级，最高分排第一；结构与浏览器侧一致：`[{strategy, value, score}]`。

**Android**（UiAutomator2 支持的定位策略）：

| 顺序 | strategy | 取值 | score |
| --- | --- | --- | --- |
| 1 | `id` | `resource-id`（如 `com.demo.app:id/login_btn`） | 95 |
| 2 | `text` | `text` | 85 |
| 3 | `accessibility id` | `content-desc` | 80 |
| 4 | `class name` | `class` | 60 |
| 5 | `xpath` | 结构路径 `//hierarchy/android.widget.FrameLayout[1]/android.widget.Button[1]` | 40 |

**iOS**（XCUITest）：

| 顺序 | strategy | 取值 | score |
| --- | --- | --- | --- |
| 1 | `accessibility id` | `name` | 95 |
| 2 | `xpath` | `//XCUIElementTypeButton[@label="登录"]`（label 谓词） | 85 |
| 3 | `class name` | `type`（如 `XCUIElementTypeButton`） | 60 |
| 4 | `xpath` | 结构路径 `//AppiumAUT/XCUIElementTypeApplication[1]/XCUIElementTypeButton[1]` | 40 |

规则细节：

- 同一 `value` 只保留最高分的一条候选。
- 结构 xpath 用「同类同级兄弟序号（1 起）」生成，同一份源码解析结果稳定可复现。
- label 含双引号时改用单引号，两种引号都有时用 `concat()`。
- 落库指纹 = `sha256("<最高分 strategy>:<value>")[:32]`，即**按 selector 去重**：同一页面重复采集只更新，不新增。

## 3. 过滤

- **空元素**：Android 无 `text`/`content-desc`/`resource-id` 且 `clickable != "true"`；iOS 无 `name`/`label`/`value` 且类型不是 `*Button`/`*Cell`。纯布局容器（`FrameLayout`、`XCUIElementTypeOther`）因此被过滤，根节点不计入「空」。
- **系统状态栏**（可关，默认开）：Android `package == com.android.systemui` 或 `resource-id` 以 `com.android.systemui` 开头；iOS `XCUIElementTypeStatusBar` 或 `name == "StatusBar"`。命中后**整棵子树**跳过（状态栏里的时间/电量不会进库）。
- 解析结果带 `skipped: {empty, system}` 统计，便于判断源码质量。

## 4. 存储与页面键

- 页面键：`mobile:<platform>:<page_name>`，`page_name` 缺省回落到平台名（`android` / `ios`）。
- `PageObject`：`url_template = mobile://<platform>/<quoted page_name>`，`title`/`name` 存页面名，
  `platform` 记 `android`/`ios`，`source` 记采集来源（`appium`）。
- 页面 fingerprint 同样是 `sha256(page_key)[:32]`，与 `unique_together(project, page_fingerprint)` 一致：同项目同名页面复用，不会重复建页。
- `UiElement`：复用现有字段——`locators` 存候选、`box` 存坐标、`source = appium`、`semantic` 存 text/label。
- 移动端页面不会出现在网页元素库列表里：`GET /api/projects/<id>/elements/` 只返回 `platform=""` 的页面。

## 5. 如何触发采集

### 5.1 执行时自动采集（推荐）

在用例的 `platform_run`（或 run-platform 请求体的 `platform_run`）里显式加：

```json
{
  "driver": "appium",
  "platform": "android",
  "appium_url": "http://127.0.0.1:4723",
  "capture_elements": true,
  "page_name": "登录页",
  "steps": [{"action": "find_click", "using": "id", "value": "com.demo.app:id/login_btn"}]
}
```

- **必须显式 `true`**（也接受 `"true"/"1"/"yes"/"on"`）；默认不采集，避免每次执行多一次 `/source` 请求。
- 只在**执行成功**（无步骤错误）时采集；采集失败不影响执行结论。
- 采集发生在 session 关闭之前，因此拿到的是执行结束时的页面状态。
- 证据字段：
  - 成功：`evidence.elements = {platform, page_id, page_name, created, elements, skipped}`
  - 失败：`evidence.elements = null`、`evidence.elements_error = "<错误摘要>"`（如 XML 不合法、平台不支持、用例未关联项目）
  - 未开启时两个键都不出现（协议不变）。

### 5.2 手动采集（不跑设备）

```bash
curl -X POST http://127.0.0.1:8000/api/projects/1/elements/mobile \
  -H 'Content-Type: application/json' \
  -d '{"platform":"android","page_name":"登录页","xml":"<hierarchy ...>...</hierarchy>"}'
# 201 {"platform":"android","page_id":7,"page_name":"登录页","created":true,"elements":3,"skipped":{...}}

curl http://127.0.0.1:8000/api/projects/1/elements/mobile
# 200 {"pages":[{"id":7,"name":"登录页","platform":"android","count":3,"elements":[...]}],
#      "total_pages":1,"total_elements":3}
```

错误：

| 情况 | 状态码 |
| --- | --- |
| `xml` 缺失/空白 | 400 |
| XML 语法错误 | 400 |
| platform 不是 android/ios（如 windows） | 400 |
| 根节点与 platform 不匹配（Android XML 配 ios 等） | 400 |
| 项目不存在 | 404 |

## 6. 边界与已知限制

- **只解析 XML，不连设备**：坐标是设备像素（Android `bounds` / iOS `x,y,w,h`），不随分辨率归一；
  不同分辨率下同一元素的 `box` 不同，selector 不受影响。
- **不采集截图**：`PageObject.shot_data` 仍为空，移动端页面暂无图；`/pages/<id>/screenshot` 对这些页面返回 404。
- **不生成 Appium 代码**：`elements/generate-case` 按浏览器 PO 口径生成（`xpath=`/`text=`），移动端 locator（`accessibility id`、`class name`）没有适配，选移动端元素生成代码会得到浏览器风格的定位串，暂不建议走这条路径。
- **高动态元素**：文本里带时间戳/金额的元素按文本定位会不稳定，此时应优先用 `resource-id`/`accessibility id`；
  如果 App 没给 id，只剩 `class name` / 结构 xpath（分值最低，最脆弱）。
- **自定义控件 / 跨进程**：UiAutomator 看不到 SurfaceView 自绘内容；WebView/Hybrid 页面里是 Web 节点
  （`android.webkit.WebView` + `text`），要抓 DOM 应走浏览器插件那条链路。
- **重复元素**：同一 selector 出现在多个位置时会被去重成一条（按 selector 语义，这是期望行为）；
  需要区分时靠 xpath 候选（不参与去重指纹）。
- **删除语义**：`elements/delete-all`、`elements/pages/<id>/delete` 也会删掉移动端页面；
  `elements/navigation/delete-all` 只删 `region=导航`，移动端元素 region 为空，不受影响。
- **不重试**：采集是一次 best-effort，不因失败重跑用例；失败原因看 `evidence.elements_error`。
