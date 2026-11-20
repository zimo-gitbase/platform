# 终期审计（2026-11-21）

对照《项目创建概念图纸》v1.2 逐项核验。结论先行：**L1（能跑）基本达成；L2（可信）部分达成；L3（自主）部分达成；概念里的“替代 75–85%”仍没有可证明数字。**

## 1. 证据基线

- 后端：**518 tests 全绿**；`manage.py check` 无问题；`makemigrations --check` 无漂移。
- 前端构建、NestJS 构建、runner 构建通过；NestJS 校验脚本（insights 51 / members 58 / environment 131 项）全过。
- CI：`.github/workflows/ci.yml` 四 job（backend/frontend/api/ci-status），YAML 可解析。
- 真实环境：iOS 模拟器（XCUITest）与 Android 模拟器（UiAutomator2）经平台执行（#2563/#2566），设备池 #2567/#2568；RabbitMQ/Kafka/SQS(LocalStack)/Celery、GraphQL/WebSocket、PostgreSQL 数据断言、Playwright TS、Android 元素采集（22 元素）均实测。
- 报告性能：995→13 SQL；大库 5200 用例缓存后双项目并发 p95 25.8ms/384rps。

## 2. 概念目标对照

| 概念条目 | 状态 | 说明 |
|---|---|---|
| 2.1 替代完整测试团队 | 部分 | 8 个角色都有模块与入口；“替代率”未度量 |
| 2.2 不限制技术栈 | 部分 | 识别 14 类清单；HTTP/DB/队列/gRPC/WS/GraphQL 适配；Java/Go 等以 SUT 测试命令覆盖；代码生成仅 py/ts |
| 2.3 不限制平台 | 部分 | Web/macOS/Android/iOS 实测；Windows 驱动有、无主机；Pad 仅视口；CLI 已接 |
| 2.4 标准执行 | 部分 | ISO 计划/审计/报告；单元/集成导入或直跑；功能/性能/安全/兼容/本地化/可访问性有路径；安装升级仅包校验；可维护性/可移植性未建 |
| 2.5 高级工程师视角 | 部分 | 风险排序/业务流/oracle/探索（接口+UI）/缺陷建议/诚实报告；需求质疑靠助手未强制 |
| 2.6 数据真实 | 基本达成 | 证据链、缺环境 409、AI 回退标注、代理指标明示；准确率/误报率未度量 |
| L1 可用 | 基本达成 | API/Web/macOS/Android/iOS/CLI/队列可跑；Windows 待主机 |
| L2 可信 | 部分 | 数据层验证真实；**归因准确率 ≥80%、误报 ≤10% 未测**（图纸硬指标） |
| L3 自主 | 部分 | 变更再生/回归/门禁/趋势/评审反哺有；Owner<30min、学习提升未测 |

## 3. 明确做不到 / 做不了（不是没写代码）

1. **无 Windows 主机**：WinAppDriver 驱动与安装包校验已实现，但无法在本机实测 Windows 应用/安装升级。
2. **无 bili-music 生产 DSN**：数据断言基建已在 PostgreSQL 容器真实验证；对 bili-music 真实库仍未验证（409）。
3. **归因准确率/误报率**：需要人工标注样本，平台已提供导入接口与页面，但当前没有人工标签，不能给出数字。
4. **历史缺陷全量召回**：5 条有明确接口的缺陷已真实复现（BUG-108/109/110/111/112，均与历史日志一致：期望 200/405、实际 400/500）；其余多为安全扫描/性能阈值/文件级问题，无法自动转成 HTTP 复现，需人工补步骤或故障注入。
5. **NestJS 完全原生**：已原生 capability-audit/effectiveness/test-plan/process-audit/environment-check/members（含 Prisma 模型与夹具同步）；其余代理，而 NestJS 用独立 PostgreSQL 库且 schema 未迁移这些表；当前保留代理，等数据库迁移决策。
6. **ISO 认证**：平台只能对齐 29119，认证需外部审计。
7. **多租户/团队/SSO**：概念 §8 明确非目标。

## 4. 建议的下一步（按收益）

1. 给 bili-music 只读 DSN → 跑真实数据断言与回归（把 #3 从未验证变已验证）。
2. 人工标注 20–50 条失败执行归因 → 出准确率/误报率，跨过 L2 硬指标。
3. 接一台 Windows 执行机（或云）→ 跑 WinAppDriver 与安装升级。
4. 为剩余缺陷补复现步骤（有明确 HTTP 路径的缺陷已全部覆盖）→ 真实召回率。
5. 决定 NestJS 数据库迁移策略，再谈 capability-audit 原生。

> 本审计只陈述可回查事实；没有把“代理指标/未验证”写成“通过”。


## 5. 追加实现（2026-11-21 晚）

- 移动元素库：Android 真实采集 22 元素（`capture_elements=true`）。
- UI 层探索式：真实 Playwright 页面执行 passed（pageerror/5xx/requestfailed 证据）。
- 本地化检查：`i18n_locale` TaskCheck（zh/en 键一致性）。
- 安装包校验（sha256/空文件/macOS codesign）+ 备份恢复（`--confirm`、integrity 回滚）。
- 部署：Docker Compose 七服务 + JSON 结构化日志/X-Request-ID；GitHub Actions CI。
- Jira 缺陷 push/pull 双向同步（状态映射、dry-run、快照）。
- NestJS 原生 capability-audit（Prisma 模型 + 导出/导入夹具），代理清单进一步缩小。
- 写操作缺数据断言纳入 ISO 退出准则（硬约束 3）。
