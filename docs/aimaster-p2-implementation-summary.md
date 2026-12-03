# AI Master P2 功能实施总结

**日期:** 2026-12-03  
**状态:** ✅ P2 功能已完成并通过测试 + 浏览器实测

## 实施概览

P2 优先级功能全部落地：需求漂移检测、人工澄清卡片、前端质量面板（证据链 / 复核问题 / 漂移告警 / 澄清卡片）。

---

## 已完成功能

### 1. detect_requirement_drift 工具（阶段1.6：漂移检测）

**目的**：代码演进后，对照证据链的代码哈希判断需求是否已过时。

**实现位置**：`backend/apps/aimaster/platform_tools.py`

**漂移类型**：
| 类型 | 含义 | 判定 |
|------|------|------|
| `file_missing` | 证据文件已删除 | 目标文件不存在 |
| `content_changed` | 证据代码已变更 | 行内容哈希不一致且片段已不在文件中 |
| `line_shifted` | 行号已偏移 | 行哈希不一致但片段仍在文件其它位置 |

**关键设计**：
- `RequirementEvidence.content_hash` 存储证据指向代码行的 sha256（`create_requirements_batch` 落库时自动计算）
- 检测时重新计算当前哈希对比基线
- 同一证据同类型 open 告警自动去重
- 生成 `RequirementDriftAlert` 记录

**返回示例**：
```json
{
  "ok": true,
  "checked_evidences": 12,
  "alerts": [
    {"id": 1, "requirement_id": 6, "requirement_code": "REQ-001",
     "drift_type": "content_changed", "file_path": "backend/apps/projects/models.py",
     "description": "证据代码内容已变更：backend/apps/projects/models.py:10"}
  ],
  "alerts_count": 1
}
```

### 2. create_clarification_cards 工具（阶段1.7：人工澄清）

**目的**：把需求正文中「待确认问题：」段落拆成人工澄清卡片，交人工补业务背景。

**实现位置**：`backend/apps/aimaster/platform_tools.py`

**关键设计**：
- 正则提取 `待确认问题：` 之后的段落，按换行/分号拆成多条
- 生成 `RequirementClarification`（pending 状态）
- 同需求同问题 pending 去重

### 3. 数据模型（migration 0004）

新增/扩展：
- `RequirementEvidence.content_hash`（漂移基线）
- `RequirementDriftAlert`（漂移告警：类型/描述/旧新哈希/状态）
- `RequirementClarification`（澄清卡片：问题/答案/状态/回答人）

### 4. 前端质量面板（RequirementQualityPanel.vue）

**集成位置**：`frontend/src/views/RequirementDetail.vue`（需求详情页底部整行）

**四个区块**：
1. **证据链**：置信度标签 + `path:line` + 代码片段 + 一键跳转源码
2. **复核问题**：类别/状态标签 + 描述 + 修复建议 + 已解决/不修复/重新打开
3. **需求漂移**：告警类型 + 描述 + 文件路径（有告警才显示）
4. **澄清卡片**：待澄清问题 + 输入答案 + 提交（有待办才显示）

**新增 API**（`frontend/src/api.ts`）：
- `requirementEvidences(id)`
- `requirementReviewIssues(id)`
- `updateReviewIssue(issueId, status)`
- `requirementDriftAlerts(id)`
- `requirementClarifications(id)`
- `answerClarification(cardId, answer)`

### 5. 后端 API 端点（config/urls.py）

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/requirements/<id>/evidences` | 证据链列表 |
| GET | `/api/requirements/<id>/review-issues` | 复核问题列表 |
| PATCH | `/api/requirements/review-issues/<id>` | 更新复核问题状态 |
| GET | `/api/requirements/<id>/drift-alerts` | 漂移告警列表 |
| GET | `/api/requirements/<id>/clarifications` | 澄清卡片列表 |
| PATCH | `/api/requirements/clarifications/<id>` | 回答澄清卡片 |

### 6. 工具注册

- `apps/aimaster/tools.py`：导入并注册 `detect_requirement_drift`、`create_clarification_cards`
- `apps/aimaster/harness.py`：新增两个 tool schema + 加入 `_PROJECT_SCOPED_TOOLS` + 系统提示新增「阶段1.5-1.7」闭环说明

---

## 测试覆盖

**文件**：`backend/tests/test_aimaster_p2_features.py`（9 个测试）

**漂移检测（5）**：
- 内容变更检测、文件删除检测、行号偏移检测、无漂移不告警、落库时存储哈希

**澄清卡片（2）**：
- 从 open_questions 拆卡、重复不重复建卡

**API（2）**：
- 证据链接口、回答澄清接口

**累计测试**：P0+P1+P2 = 28 个测试全部通过。

---

## 浏览器实测

启动前后端，登录后访问需求详情页，验证：
- ✅ 证据链区块渲染 2 条证据（置信度、路径、片段、源码按钮）
- ✅ 复核问题区块显示问题并可「已解决」→ 待处理数归零、状态变「已解决」、出现「重新打开」
- ✅ 需求漂移区块显示 content_changed 告警
- ✅ 澄清卡片输入答案提交 → 状态变「已澄清」、显示答案、待澄清数归零

---

## 文件变更清单

**后端**：
- `apps/requirements_mgmt/models.py`（+content_hash、+2模型）
- `apps/requirements_mgmt/views.py`（+6 API 视图）
- `apps/requirements_mgmt/migrations/0004_*.py`（迁移）
- `apps/aimaster/platform_tools.py`（+漂移/澄清工具+哈希helper）
- `apps/aimaster/tools.py`（注册）
- `apps/aimaster/harness.py`（schema+scoped+提示）
- `config/urls.py`（+6 路由）
- `tests/test_aimaster_p2_features.py`（+9 测试）

**前端**：
- `src/components/RequirementQualityPanel.vue`（新建）
- `src/views/RequirementDetail.vue`（集成面板）
- `src/api.ts`（+6 API 方法）

---

## 整体能力闭环

```
阶段0  analyze_codebase      静态盘点
阶段1  create_requirements_batch  提取需求（证据链+EARS+质量门槛）
阶段1.5 review_requirement_spec   独立复核 7 类问题
阶段1.6 detect_requirement_drift  漂移检测（哈希比对）
阶段1.7 create_clarification_cards 人工澄清卡片
前端    RequirementQualityPanel   证据链/复核/漂移/澄清 可视化 + 交互
```

至此 P0/P1/P2 全部落地，形成「提取—复核—漂移—澄清」的完整需求质量闭环。
