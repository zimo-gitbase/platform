# 需求 — 用例 — BUG 三向追溯与版本管理

## 1. 追溯关系（显式建模，不靠文本猜）
- 需求 → 用例：`RequirementCaseLink(requirement_version, testcase_version, link_type=覆盖/验证/衍生, created_by, iteration)`
- 用例 → BUG：`CaseDefectLink(testcase, execution_result, defect)`，由失败的执行结果自动产生，也可手工补链
- 需求 → BUG：两条来源并存 —— (a) 经用例传递的间接关联（可查询推导）；(b) 建 BUG 时快照直连 `RequirementDefectLink`，保证即使后续用例改版，历史 BUG 当时对应的需求版本不丢失
- 反向查询必须都成立：需求详情页 → 关联用例列表 + 关联 BUG 列表；用例详情页 → 来源需求（含版本）+ 历史 BUG；BUG 详情页 → 来源需求版本 + 触发用例（可多条）+ 失败执行记录

## 2. 追溯矩阵（页面）
- 矩阵视图：行=需求条目，列=用例数 / 已生成代码数 / BUG 数 / 最近执行结果 / 覆盖状态
- 覆盖率口径：有至少 1 条已启用用例的需求占比；无用例需求高亮为「未覆盖」，BUG 无需求关联高亮为「孤儿 BUG」并提示补链

## 3. 版本管理（四类对象统一规则）
对象：需求 Requirement、测试用例 TestCase、BUG Defect、测试代码 CodeArtifact
- 每次实质修改生成新版本行（`xxx_version` 表），主表只指向 `current_version`，历史版本不可变、不可删
- 版本号：对象内自增整数 + 展示号如 `REQ-102 v3`；同时记录所属迭代 Iteration（如 Sprint/Release）
- 每版本必含：变更人、变更时间、变更说明、diff 摘要、来源（人工/AI生成/导入/恢复）
- 恢复：恢复不是覆盖，而是把目标历史版本内容复制为新版本（如代码 v5 恢复 v2 → 生成 v6，内容=v2），保证审计链完整

## 4. 迭代变更影响分析
触发：需求版本升级、用例改版、代码改版、BUG 状态/版本变化
- 沿追溯链扩散：需求 v(n)→v(n+1) 时，其关联用例标记 `needs_review`，关联未关闭 BUG 标记 `impacted_by_req_change`，已生成代码标记 `stale`（提示重新生成或人工确认）
- 影响报告：生成 ImpactAnalysis 记录，列出受影响用例/代码/BUG、建议动作（复核/重跑/重新生成），负责人默认取对象 assignee，无指派时回落到项目 Owner
- 迭代基线：每个 Iteration 可冻结一条 Baseline（需求版本集 + 用例版本集 + 代码版本集），报告与回归都以基线为准，避免迭代中途改动污染已执行结果
- 执行快照：每次执行记录当时使用的需求版本、用例版本、代码版本，后续改版不回溯篡改历史结果
