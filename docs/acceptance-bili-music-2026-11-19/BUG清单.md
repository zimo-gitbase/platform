# BUG 清单 · 平台验收（2026-11-19）

> 仅报告，未修改任何业务代码。级别：P0 阻断 / P1 严重 / P2 一般 / P3 轻微。

## 汇总

| 编号 | 级别 | 所属 | 问题 |
|---|---|---|---|
| P-01 | P1 | 平台 | 缺陷详情接口同步调用大模型，单次 12–20 秒且每次刷新都重算 |
| P-02 | P1 | 平台 | 审计日志只有模型没有写入，全部为 0 条 |
| P-03 | P1 | 平台 | 自动生成的接口用例不填必填参数/请求体，生成即失败 |
| P-04 | P2 | 平台 | Fuzz 子进程启动失败返回 500，并留下永久 running 的僵尸记录 |
| P-05 | P2 | 平台 | 追溯矩阵导出未实现（README 宣称） |
| P-06 | P2 | 平台 | 引擎查找不含后端 venv/bin，按文档 pip 安装后仍报“未找到” |
| P-07 | P3 | 平台 | 故障演练 max_ms=0 被当成 0ms 上限，与前端“0=不限”语义冲突 |
| P-08 | P3 | 平台 | 缺陷风暴：单项目 112 条缺陷，无批量忽略/合并 |
| S-01 | P0 | bili-music | 畸形请求路径直接打挂 Node 服务（未捕获 Invalid URL） |
| S-02 | P3 | bili-music | 未声明方法返回 400 而非 405（ST204） |
| S-03 | P2 | bili-music | 契约声明合法的请求被拒，且返回未声明状态码（ST202/ST103） |

## 平台缺陷

### P-01 · 缺陷详情接口同步调用大模型，单次 12–20 秒且每次刷新都重算

- **级别**：P1　**模块**：缺陷
- **复现步骤**：

```
1. 创建一条由执行失败自动生成的缺陷（带证据）
2. GET /api/defects/{id}/ 连续 3 次
```

- **期望**：缺陷详情 < 500ms；修复建议应缓存或异步生成
- **实际**：11.95s / 13.42s / 19.78s；对照无证据缺陷 0.006s；期间页面整页空白
- **定位**：apps/defects/views.py 在 GET 中同步调用 build_fix_suggestion() → llm.chat_json()，无缓存、无超时降级
- **建议修复**：首次生成后写入 fix_suggestion 缓存（带 TTL/版本号），或改为异步任务 + 前端轮询；GET 不应触发 LLM

### P-02 · 审计日志只有模型没有写入，全部为 0 条

- **级别**：P1　**模块**：审计
- **复现步骤**：

```
产生 112 条缺陷、50 次执行、12 次扫描后查询 core_auditlog
```

- **期望**：README：缺陷提交免审批但全程记审计 → 应有对应审计记录
- **实际**：core_auditlog 记录数 = 0
- **定位**：AuditLog 仅在 migration 中出现，业务代码无任何写入点（grep 无 .objects.create）
- **建议修复**：在缺陷创建/状态变更、执行提交、扫描触发、计划运行处统一写审计（操作者、对象、前后值、来源 IP）

### P-03 · 自动生成的接口用例不填必填参数/请求体，生成即失败

- **级别**：P1　**模块**：用例与代码
- **复现步骤**：

```
由 OpenAPI（/api/search 声明 q 必填、/api/playlist 声明 POST body）生成用例并执行
```

- **期望**：生成的用例应带上必填 query 与示例请求体，可直接通过
- **实际**：代码只有 request.fetch(url, {method})；TC-006~009 全部 400 失败，自动建 6 条缺陷
- **定位**：codegen 只读取 method/path，未消费 parameters.required 与 requestBody
- **建议修复**：生成时填充 required 参数（类型默认值）与 requestBody 示例；无法确定时标注 TODO 而非直接断言 200

### P-04 · Fuzz 子进程启动失败返回 500，并留下永久 running 的僵尸记录

- **级别**：P2　**模块**：接口发现
- **复现步骤**：

```
设置 SCHEMATHESIS_BIN 指向损坏的 CLI 后 POST /api/projects/2/api-fuzz
```

- **期望**：返回明确 error + note，记录状态为 error
- **实际**：HTTP 500「服务器内部错误：No such file or directory」；记录 status=running、spec_version=0、note 为空，且无取消接口
- **定位**：subprocess.run 的 OSError 未捕获；run.spec_version 赋值后未 save()
- **建议修复**：捕获 OSError/Timeout，写 error + note 并 save；提供 cancel 接口；启动前做一次 --version 探活

### P-05 · 追溯矩阵导出未实现（README 宣称）

- **级别**：P2　**模块**：追溯矩阵
- **复现步骤**：

```
GET /api/projects/2/traceability/export
```

- **期望**：CSV/XLSX 导出
- **实际**：404；前端页面也无导出按钮
- **定位**：只有矩阵查询接口，无导出实现
- **建议修复**：增加 ?format=csv 导出，复用矩阵口径

### P-06 · 引擎查找不含后端 venv/bin，按文档 pip 安装后仍报“未找到”

- **级别**：P2　**模块**：接口发现
- **复现步骤**：

```
按 README 在 backend/.venv 安装 schemathesis，未设置 SCHEMATHESIS_BIN 时运行 Fuzz
```

- **期望**：能发现 venv 内的 schemathesis
- **实际**：skipped：未找到 Schemathesis（shutil.which 只查 PATH）
- **定位**：find_schemathesis() 只查环境变量与 PATH；venv 未激活时 PATH 不含 .venv/bin
- **建议修复**：查找顺序补 sys.executable 同目录（venv/bin），并在提示里给出该路径

### P-07 · 故障演练 max_ms=0 被当成 0ms 上限，与前端“0=不限”语义冲突

- **级别**：P3　**模块**：故障演练
- **复现步骤**：

```
POST /api/projects/2/chaos-runs，expectation={mode:completes,max_ms:0}
```

- **期望**：按“不限”处理，判定通过
- **实际**：status=failed，note「未按预期完成：200」
- **定位**：后端直接比较 fault_ms <= max_ms；前端只在 >0 时才传字段，接口层未统一
- **建议修复**：接口层把 0/None 归一为不限；note 使用错误文本而非状态码

### P-08 · 缺陷风暴：单项目 112 条缺陷，无批量忽略/合并

- **级别**：P3　**模块**：缺陷
- **复现步骤**：

```
对 bili-music 执行 OSV + Gitleaks + 用例回归
```

- **期望**：可按规则聚合、批量忽略、阈值告警
- **实际**：OSV 27 条高危 + Gitleaks 70 条高危 + 执行 6 条，全部逐条建单；矩阵里 106 条孤儿缺陷
- **定位**：按指纹去重但无聚合维度（同一依赖/同一规则批量命中）
- **建议修复**：按 engine+rule+包名聚合为一条，附命中条目数；支持批量忽略与基线

## 被测系统缺陷（bili-music）

### S-01 · 畸形请求路径直接打挂 Node 服务（未捕获 Invalid URL）

- **级别**：P0　**模块**：被测系统
- **复现步骤**：

```
向 http://127.0.0.1:8840 发送非法路径，如 ///////this-should-not-exist,.%3C%3E%21@
```

- **期望**：返回 400，服务保持存活
- **实际**：进程崩溃退出：TypeError: Invalid URL（server.mjs:127 new URL），整站不可用
- **定位**：server.mjs:127 直接 new URL(input, base)，未 try/catch；Fuzz 一次注入即命中
- **建议修复**：包 try/catch 返回 400；对 path 做长度/字符白名单；加进程级 uncaughtException 兜底与自动重启

### S-02 · 未声明方法返回 400 而非 405（ST204）

- **级别**：P3　**模块**：被测系统
- **复现步骤**：

```
TRACE /api/parse
```

- **期望**：405 Method Not Allowed
- **实际**：400 + 业务错误体
- **定位**：路由未区分方法与路径
- **建议修复**：对已声明路径的未知方法返回 405 并带 Allow 头

### S-03 · 契约声明合法的请求被拒，且返回未声明状态码（ST202/ST103）

- **级别**：P2　**模块**：被测系统
- **复现步骤**：

```
Schemathesis 按 OpenAPI 生成合法请求（含 TRACE 与空 body 场景）
```

- **期望**：合法请求 2xx；状态码在契约内
- **实际**：合法数据被拒 400，且存在未声明状态码
- **定位**：实现与 OpenAPI 契约不一致（缺参数校验分支/请求体要求未声明）
- **建议修复**：对齐契约：补 requestBody 声明与 400 响应；或修正实现

## 附：环境类问题（不计入缺陷，但影响验收）

| 现象 | 原因 | 处理 |
|---|---|---|
| 按 README 在 `backend/.venv` 装的 `schemathesis` 无法执行 | venv 迁移自旧路径 `/Users/mac/项目/platform`，console script 的 shebang 仍指向旧路径；且 finder 只查 PATH | 重建 venv 或修 shebang；平台侧补 venv/bin 查找 |
| ZAP 基线不可用 | 8090 无守护进程、无 docker 容器 | 按 README 的 docker run 命令启动后重跑 |
| Fuzz/Nuclei 把 SUT 打挂后后续阶段误报 | 阶段之间无健康门禁 | 见改进建议 #5 |