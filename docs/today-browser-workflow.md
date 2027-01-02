# today：真实浏览器、源码预览与共享模块目录

基线为 main 回滚后的 5b1156a，未继承昨天的发现分支。旧审计见 [Master 浏览器 CLI 实测](master-browser-cli-audit-2026-12-29.md)。

## 使用入口

测试管理 → 被测产品浏览器：
- 输入已启动的运行地址，或输入 GitHub/本地源码目录启动静态前端预览。可指定前端子目录；预览和 Chromium 在同一个 Runner，由独立 loopback origin 提供静态资源。
- 本地目录需由平台服务主机实际访问，并在 `PLATFORM_PREVIEW_ROOTS` 配置允许目录（系统路径分隔符）；远程电脑的路径不能自动变成本机路径。
- 存在静态 HTML 或预构建 dist/build 时可以直接运行；未构建的 npm 项目需显式授权且部署配置 `PLATFORM_ENABLE_SOURCE_BUILD=1`、Docker 可用，才执行隔离构建。其他项目、后端、数据库及多服务启动仍需实际环境配方。禁止宿主机自动执行不可信项目脚本。
- 浏览器默认只读网络；在获准的可恢复隔离环境才启用写请求。下载、跨 origin 请求、弹出新窗口受到限制；现代 OAuth/CDN 或跨域 API 流程可能被阻断，需要后续受控多 origin 支持。
- 页面截图是同一个真实 Chromium 的像素；按钮操作使用快照 revision，过期操作拒绝，不自动重试点击，不等于业务验收。点击截图同样作用于该会话。
- 视觉识别需显式授权把当前截图送到已配置模型；无模型不会报告识图成功。模型输出绑定会话、revision、图像 hash，仍需独立核实。
- 捕获模块：按观察页面身份和实际导航建立树，顶层导航、子页面、同层标签分开；独立未知页面转移与弹窗进入待确认；手工可建技术模块。保存后需求、用例、缺陷共享稳定模块 ID，不用旧资产文本自动生成目录。旧记录不被删除、归档或迁移。
- Master 或 CLI 打开的会话可在面板会话列表直接接入；收起面板不等于关闭会话。有明确关闭和空闲释放。

## CLI

```sh
cli-anything-platform -p 1 --json browser open http://127.0.0.1:8840
cli-anything-platform -p 1 --json browser list
cli-anything-platform -p 1 --json browser snapshot SESSION
cli-anything-platform -p 1 --json browser action SESSION click --revision REV --target e0
cli-anything-platform -p 1 --json browser close SESSION
cli-anything-platform -p 1 --json browser source-open local /allowed/project/frontend
cli-anything-platform -p 1 --json browser open http://127.0.0.1:PORT/ --runtime-id RUNTIME_ID
cli-anything-platform -p 1 --json browser source-close RUNTIME_ID
```

Runner 跨主机连接需配置 `RUNNER_TOKEN` / `EXECUTOR_TS_TOKEN`；新接口在未配置 token 时仅允许 loopback caller。

## 独立验收

- 真实 Chromium 协议：`cd runner && PW_CHROMIUM_PATH=<chromium> node tests/browser-session-live.mjs`。验证点击目标、同 URL 子状态、深层导航、截图哈希、陈旧 revision、跨会话访问、只读请求和关闭。此受控用例仅验证协议，不评估业务发现质量。
- 定向 Django：`python manage.py test tests.test_product_module_catalog tests.test_browser_session_scope tests.test_source_preview --settings=config.test_settings --noinput`。验证稳定模块 ID、重命名三类资产、越权、静态产物及缺少 Docker 无宿主机执行。另 Tool schema 对齐测试通过。
- 真正的网页入口：构建 Runner 和前端，安装 agent-harness CLI 及 Python Playwright 后，在仓库根目录运行 `PW_CHROMIUM_PATH=<chromium> python tools/browser-workflow-acceptance.py`。实际 Platform 前端使用空 SQLite 项目，平台内嵌浏览器和 Master/CLI 共用同一会话；真实用例管理和缺陷管理成为测试管理的同级子模块。使用该真实前端的本地已有构建产物验证源码目录 → 独立静态预览 → 同一浏览器启动，不代表全栈启动。
- 当前环境没有 Docker 与真实视觉模型，无法验证从未构建 npm 源码完整构建、在线视觉识别准确度以及全栈部署。全部验收不使用用户既有历史需求或实际数据，不调用在线模型。
- **尚未完成**：从每一页面的真实交互与静态源码、数据流、数据库约束恢复完整的业务条件、限制、预期和原子需求。当前保存真实页面/动作、网络时间窗口与可用源码引用，建立了后续需求语义挖掘的输入；这些证据不是直接的业务验收。下一步必须独立对真实模型视觉质量与页面功能块的跨源码/数据库语义进行验证，不以候选数量或截图数量充数。
