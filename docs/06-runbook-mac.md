# Mac 本地运行手册（/Users/mac/项目/platform）

## 环境现状（2026-11-13 实测）
- Mac 已配对在线，平台文件已在目标目录。
- `docker` 命令未在 PATH 中检出：未装 Docker Desktop 时先用开发模式（SQLite）跑通，装好后切 docker-compose + MySQL。
- 系统 `python3` 为 macOS 自带版本，项目要求 Python 3.12：建议 `brew install python@3.12`，或直接用任意 3.12 解释器建 venv。start-dev.sh 用 python3 建 venv，如版本不是 3.12 请把脚本中的 python3 换成 python3.12。

## 启动
1. 终端进入项目目录：`cd /Users/mac/项目/platform`
2. `sh start-dev.sh` 启动后端（SQLite 开发库，自动 migrate）
3. 另开终端：`cd frontend && npm install && npm run dev`，浏览器打开 http://127.0.0.1:5173

## 验收链路（与后端自动化测试同一条）
建项目 → 导入需求文档（自动拆分）→ 在追溯矩阵看覆盖 → 建用例并挂需求 → 用例页一键生成代码 →
代码页编辑/保存/恢复版本 → 用例页填被测地址执行 → 失败自动生成 BUG → BUG 页反查需求与用例 →
需求详情页升版 → 用例变待复核、代码变已过期。

## 生产模式
安装 Docker Desktop 后：`cp .env.example .env`（改密码）→ `docker compose up -d` 起 MySQL/Redis/MinIO，
后端安装 backend/requirements-prod.txt（macOS 先 brew install mysql pkg-config）并设置 DB_ENGINE=mysql 后连接 MySQL；不设置时默认 SQLite 开发模式。

## 正式登录（本轮新增）
- 后端重启后打开前端：系统无账号时会自动跳到登录页，先「创建 Owner 并登录」（用户名默认 steven，密码至少 6 位，自己记住）。
- 之后每次打开平台都要登录；顶栏可退出。给成员建号：Owner 登录后调 POST /api/auth/users（或后续页面入口），成员各自登录使用，指派功能按账号区分。
- 浏览器插件同步元素需要 Token：登录后到「元素库」页点「复制我的登录 Token」，粘到插件弹窗里保存。
- 临时免登录（仅本地调试）：启动后端前设置环境变量 PLATFORM_AUTH_REQUIRED=0。

## 定时回归
另开一个终端在 platform 目录运行 `sh start-scheduler.sh`，它每分钟检查到期计划。
在「测试计划」页右侧「定时回归」卡里给计划设置每天时间或间隔小时并启用即可。

## 生产形态（Docker + MySQL，本机已装 Docker 时）
`sh start-prod.sh` 一条命令构建并启动 MySQL + 后端（gunicorn）+ 前端。
注意：生产容器里的后端访问 magpie 时，127.0.0.1 指容器自身；如需在容器里用大模型，
把 .env 的 MAGPIE_API_BASE 改成 host.docker.internal 地址并在 compose backend 服务加 extra_hosts。
本地开发模式（start-dev.sh + SQLite）不受影响，日常使用推荐开发模式。

## Appium
先启动 Appium 服务（默认 127.0.0.1:4723）并连上真机/模拟器，再执行 App 用例才会真跑；
未启动时 App 用例记为环境跳过。「接口发现」页的自检会显示 Appium 与 Docker 的状态。
