# 阶段 3–5 自评报告（执行器 / 判断器 / 闭环）

> 2026-11-20　｜　方法：实现 + 单测 + 真实项目抽查 + 博尔顿/巴赫章程

## 阶段 3：执行器

| 目标 | 状态 | 证据 |
|---|---|---|
| 数据库断言执行 | ✅ | `dbcheck.py`：只读 SELECT、禁用写/多语句；SQLite 实测通过/失败；PG/MySQL 走 DSN |
| 数据断言接入执行 | ✅ | 执行后跑 `data_checks`，失败改判 `data` 类并写 attribution；结果里带 `data_checks` |
| 并发/幂等探测 | ✅（启发式） | `POST /api/testcases/{id}/run-concurrent`：N 并发、状态分布、响应差异、幂等提示 |
| 日志断言 | ✅（接口） | `POST /api/projects/{id}/log-check`：尾部读取、正则命中、行号 |
| 队列/定时任务/gRPC | ❌ | 未实现；当前只覆盖 HTTP + DB + 日志文件 |

**判定：核心完成，协议覆盖不全。** 老巴会问“消息重复消费怎么办”——目前答不了。

## 阶段 4：判断器

| 目标 | 状态 | 证据 |
|---|---|---|
| 归因（规则/LLM） | ✅ | 已有 environment/product/data/contract/flaky，环境类不建单 |
| 缺陷分诊 | ✅ | 定级/根因/复现/修复计划/补丁建议，24h 缓存，含知识引用 |
| 发布判断 | ✅ | `POST /api/projects/{id}/release-decision`：go/review/block + 理由 + 证据（缺陷/执行/覆盖/安全） |
| 可审计工具调用 | ✅（只读白名单） | `POST /api/projects/{id}/assistant/tool`：risk_ranking/regression_pick/knowledge_search/entity_graph/release_decision，逐次审计 |
| 助手自主调用工具 | ❌ | 工具 API 有了，助手仍是只读问答，不会自己决定调用 |

**判定：核心完成（证据链 + 结论 + 审计），自主性未达。**

## 阶段 5：闭环

| 目标 | 状态 | 证据 |
|---|---|---|
| 评审反哺 | ✅（记录） | `POST /api/testcases/{id}/review` → active/disabled/needs_review + CaseReview |
| 漂移检测 | ✅ | `GET /api/projects/{id}/drift`：代码基于旧用例版本、需求升版未重挂 |
| 发布门禁 | ✅ | `GET /api/projects/{id}/gate?min_coverage=`：覆盖 + 结论 + 阻断/提醒 |
| AI 质量度量 | ✅ | `GET /api/projects/{id}/ai-quality`：按来源统计采纳率、评审分布 |
| 自动学习（评审→提示词） | ❌ | 目前只把相似 active 用例作参考，没有把“被退回原因”反哺生成 |
| 定时门禁/趋势 | ❌ | 未接入调度器 |

**判定：数据与接口完成，自动学习与定时化未完成。**

## 博尔顿/巴赫视角（本阶段）

- 老博：“你的门禁通过，能排除什么？”——目前能排除“覆盖不足、critical、数据断言失败”，不能排除“业务规则错但断言没写”。
- 老巴：“并发探测说幂等，你信吗？”——它只看响应体，不看库；要配数据断言（`expect_rows_min`）才可信，这条已写进提示词但 AI 不一定每次给 SQL。
- 老巴：“日志断言为什么不自动挂到执行上？”——目前是独立接口，属于未闭环项。

## 总结

- 阶段 1、2：**完成**（含保留项，见各自报告）。
- 阶段 3、4：**核心完成**，协议/自主性有明确缺口。
- 阶段 5：**数据与接口完成**，自动学习与定时化未完成。

下一轮优先：助手工具自主调用 → 队列/任务断言 → 评审反哺生成 → 定时门禁。
