# AI Master 浏览器与 CLI 能力实测（2026-12-29）

基线：`5b1156a5ba36269860fb74efc4876b89cb2560ec`。today 由 main 创建，不包含昨天的需求挖掘开发分支。本次仅审计，不修改生产实现。

## 实际能力

在隔离环境构建当前 Platform 前端与 Runner，使用新建的一次性 SQLite 项目；不使用既有需求、用例、缺陷、密钥或生产数据。通过 Master 的真实工具调度入口 `_execute_with_gate` 调用工具，而非模拟其执行结果；没有可用的真实模型配置，因此不能证明模型自主决策。

| 能力 | 实测结果 |
| --- | --- |
| Master 启动项目进程 | 通过 `start_bg_task` 启动明确的前后端服务命令和 Runner，HTTP 健康检查成功。尚不等于只给 GitHub/本地路径即可自动识别依赖、构建并启动任意项目。 |
| Master 调用 CLI | 通过 `run_local_cmd` 真正执行 `cli-anything-platform --base-url <隔离服务> --json project list`，退出码 0，读到真实独立项目。CLI v1.0.0 没有专用浏览器会话命令。 |
| 目标前端 | Chromium 打开真实 Platform 测试管理/需求管理页，双源挖掘按钮呈现，截图完成。 |
| Master 自主浏览器 | **失败**。Runner 健康正常，但 `POST /browser-agent` 实际返回 404；Master 工具重试后仍为 HTTP Error 404。 |
| Runner 浏览器实现 | `runAutonomousBrowserAgent` 的编译产物可直接启动 Chromium 及点击。独立两链接协议探针明确要求点击第二个链接，却点击第一个，证明 goal 未用于选择动作；不是产品质量得分。 |
| 现有爬虫 | **部分通过**。Runner `/crawl` 在真实产品完成 3 次页面/状态记录、3 张 JPEG 截图、2 次导航及 43 个网络观察。根页面及回到测试管理可能是同一页面，不将状态数等同模块数。 |
| Master 视觉 | 从真实爬虫截图调用 `inspect_image_multimodal`，读到 55,887 字节 JPEG，返回 `vision_called=false`；没有调用外部模型，也没有产生视觉分析结论。真实模型是否理解页面必须另验。 |
| 内嵌可交互浏览器 | 本轮源码核对未发现持久交互会话/API/前端浏览器面板；现有 Runner 是后端受管浏览器，爬虫与自主代理是一次性执行。 |
| 测试管理模块目录 | 三类资产已有 `module` 字符串字段，前端按斜杠拆层级、一部分自定义模块放 localStorage，并从资产动态汇总；尚非独立、跨终端、稳定 ID 的业务模块注册表。 |

## 原因与下一步

- `backend/apps/aimaster/tools.py` 的 `run_autonomous_browser` 发往 `/browser-agent`，但 `runner/src/server.ts` 未注册该入口；直接注册旧实现仍不够，因为 `runner/src/browser_agent.ts` 固定取第一个未访问 DOM 元素，不依据目标，也不能持续下达动作或交回视觉。
- `inspect_image_multimodal` 是独立文件识图工具，无模型 Key 时只读图并编码。其返回的 ok 不是视觉成功。
- `backend/apps/requirements_mgmt/repo_sources.py` 负责物化源码，未提供从任意源码地址到已运行产品的受控启动闭环。本地路径必须对运行服务的机器实际可访问。
- `frontend/src/views/TestManagement.vue` 模块树按资产字符串和浏览器本地模块汇总。以后应使用同一份后端模块目录（ID、父节点、页面证据、技术/待确认分类），需求、用例、缺陷共同引用。
- 优先实现受控项目启动会话（识别启动配置、隔离依赖和权限、端口探活与停止）；持久浏览器会话（open、snapshot、screenshot、click、fill、back、wait、close，结构化结果与动作前后证据）。让 Master/CLI 和前端内嵌控制面板共用同一会话。不能把任意目标网页的脚本或指令直接视为可信执行命令。
- 页面层级以顶层真实导航、角色入口（例如登录）、真实子页面和触发关系为依据，不以 URL 分段、文件目录、数据表、图片猜测直接划分。区分可复用详情、同页弹窗/状态、真正独立子模块；无法归属页面的技术规则放独立技术模块或待确认。源码、接口、数据流和数据库约束用于关联业务页面、原子需求和可独立验证的规则。
- 独立验收：从真实源码启动一个独立空产品；实际通过 Master 工具/CLI 打开浏览器，选定某个具体页面动作并确认目标状态，截图送经授权的真实视觉模型，保留模型返回与实测证据；从页面转移生成可复核的树，验证三类资产共享同一模块 ID。不能以 mock、页面数或截图数代替质量验收。

实测完成后隔离项目需求数仍为 0，关闭了测试服务；未合并 main。
