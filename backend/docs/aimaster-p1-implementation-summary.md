# AI Master P1 功能实施总结

**日期:** 2026-12-03  
**状态:** ✅ P1 核心功能已完成并通过测试

## 实施概览

成功实施 P1 优先级功能，包括独立复核工具、EARS 句式验证和前端集成设计。

---

## 已完成功能 (P1 优先级)

### 1. review_requirement_spec 工具（阶段1.5：独立复核）

#### 功能描述
独立复核需求规格，对照代码审查，检测 7 类问题。

#### 检测问题类型

| 类别 | 英文名 | 检测内容 | 示例 |
|------|--------|---------|------|
| 遗漏行为 | omission | 代码有但需求没写 | 代码有权限校验，需求未提及 |
| 矛盾 | contradiction | 需求之间或需求与代码矛盾 | 需求A说只读，需求B说可修改 |
| 误分类 | misclassification | 功能性需求写成UI描述 | 把"有按钮"当成需求 |
| UI描述 | ui_description | UI描述冒充需求 | 大量"按钮、输入框、下拉框" |
| 场景缺口 | scenario_gap | 缺失边界/异常场景 | 只有正常场景，没有错误处理 |
| 无证据 | no_evidence | 证据链无效 | 文件不存在、行号超出范围 |
| 不可测试 | untestable | 验收标准不可观察 | "界面美观易用"无法验证 |

#### 实现位置
- **文件**: `backend/apps/aimaster/platform_tools.py`
- **函数**: `review_requirement_spec(project_id, requirement_ids=None)`
- **行号**: ~967-1125

#### 关键特性
1. **证据链有效性验证**
   - 检查文件是否存在
   - 验证行号是否有效
   - 自动记录到 RequirementReviewIssue 表

2. **验收标准可测试性检查**
   - 检测可观察行为关键词（返回、显示、保存、提示等）
   - 识别 EARS 句式（WHEN/IF/WHILE/WHERE...SHALL）
   - 识别 BDD 格式（Given/When/Then）

3. **UI 描述过度警告**
   - 统计 UI 关键词出现次数
   - 对比业务行为关键词数量
   - UI 关键词≥3 且多于业务关键词时告警

4. **场景覆盖度分析**
   - 检测正常场景（成功、有效）
   - 检测异常场景（失败、错误、无效）
   - 检测边界场景（空值、超长、最大最小）
   - 检测权限场景（admin、登录、授权）

#### 使用示例
```python
# 复核项目所有未关闭需求
result = review_requirement_spec(project_id=1)

# 复核指定需求
result = review_requirement_spec(
    project_id=1,
    requirement_ids=[123, 124, 125]
)

# 返回结果
{
    "ok": True,
    "issues": [
        {
            "id": 1,
            "requirement_id": 123,
            "requirement_code": "REQ-001",
            "category": "no_evidence",
            "description": "需求缺少证据链，无法追溯到源代码",
            "code_location": "",
            "fix_suggestion": "补充至少一条 path:line 证据",
            "status": "open",
            "created_at": "2026-12-03T14:30:00Z"
        }
    ],
    "total_requirements": 10,
    "issues_found": 3
}
```

---

### 2. validate_ears_syntax 工具（EARS 句式验证）

#### 支持的句式格式

##### EARS 5种句式（英文）
1. **Ubiquitous**: `THE <system> SHALL <action>`
2. **Event-driven**: `WHEN <trigger> THE <system> SHALL <action>`
3. **State-driven**: `WHILE <state> THE <system> SHALL <action>`
4. **Optional**: `WHERE <feature> THE <system> SHALL <action>`
5. **Unwanted**: `IF <condition> THEN THE <system> SHALL <action>`

##### BDD 格式
- `Given <precondition>`
- `When <action>`
- `Then <expected result>`

##### 中文 EARS 句式
- `系统应当/系统必须/系统应该 <动作>`
- `当...时...系统...应当/必须 <动作>`
- `在...状态下...系统...应当/必须 <动作>`

#### 实现位置
- **文件**: `backend/apps/aimaster/platform_tools.py`
- **函数**: `validate_ears_syntax(acceptance_criteria)`
- **行号**: ~1127-1178

#### 使用示例
```python
# 验证 EARS 句式
result = validate_ears_syntax(
    "WHEN user submits valid data THE system SHALL save the record"
)
# 返回: {"valid": True, "pattern": "EARS"}

# 验证 BDD 格式
result = validate_ears_syntax("""
Given the user is logged in
When the user clicks submit button
Then the system should save the data
""")
# 返回: {"valid": True, "pattern": "BDD"}

# 验证中文 EARS
result = validate_ears_syntax(
    "当用户提交表单时，系统应当保存数据并返回成功提示"
)
# 返回: {"valid": True, "pattern": "EARS_Chinese"}

# 无效格式
result = validate_ears_syntax("这个功能应该很好用")
# 返回: {
#     "valid": False,
#     "message": "验收标准不符合 EARS 或 BDD 格式",
#     "suggestion": "建议使用 EARS 句式..."
# }
```

---

### 3. EARS 验证集成到质量门槛

#### 增强的 _requirement_spec_issues 函数
- **位置**: `backend/apps/aimaster/platform_tools.py`
- **行号**: ~95-115

#### 新增验证逻辑
```python
elif acceptance:
    # EARS 句式验证（可选但推荐）
    ears_valid = _check_ears_format(acceptance_criteria)
    if not ears_valid:
        # 只是警告，不阻止提交
        issues.append({
            "index": index,
            "field": "acceptance_criteria",
            "message": (
                "建议使用 EARS 句式（WHEN...THE SYSTEM SHALL...）"
                "或 BDD 格式（Given/When/Then）"
            ),
            "severity": "warning",  # 标记为警告级别
        })
```

#### 辅助函数 _check_ears_format
- **位置**: `backend/apps/aimaster/platform_tools.py`
- **行号**: ~45-85
- **功能**: 快速检查验收标准是否符合 EARS 或 BDD 格式

---

### 4. 工具注册

#### tools.py 更新
```python
# backend/apps/aimaster/tools.py

from apps.aimaster.platform_tools import (
    analyze_codebase,
    review_requirement_spec,  # 新增
    validate_ears_syntax,     # 新增
    # ...其他工具
)

TOOL_REGISTRY = {
    # ...现有工具
    "analyze_codebase": analyze_codebase,
    "review_requirement_spec": review_requirement_spec,  # 新增
    "validate_ears_syntax": validate_ears_syntax,         # 新增
    # ...
}
```

#### harness.py Schema 更新
```python
# backend/apps/aimaster/harness.py

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "review_requirement_spec",
            "description": "【阶段1.5】独立复核需求规格：用 fresh-context reviewer 对照代码审查，检测7类问题（遗漏、矛盾、误分类、UI描述、场景缺口、无证据、不可测试）",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "integer"},
                    "requirement_ids": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "description": "要复核的需求 ID 列表，不填则复核全部未关闭需求"
                    }
                },
                "required": ["project_id"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "validate_ears_syntax",
            "description": "验证验收标准是否符合 EARS 句式（WHEN/IF/WHILE/WHERE...THE SYSTEM SHALL...）或 BDD 格式（Given/When/Then）",
            "parameters": {
                "type": "object",
                "properties": {
                    "acceptance_criteria": {
                        "type": "string",
                        "description": "需要验证的验收标准文本"
                    }
                },
                "required": ["acceptance_criteria"]
            }
        }
    }
]
```

---

### 5. 测试覆盖

#### 测试文件
- **位置**: `backend/tests/test_aimaster_p1_features.py`
- **测试类**: 2个
- **测试用例**: 12个

#### ReviewRequirementSpecTests (5个测试)
1. ✅ `test_review_detects_missing_evidence` - 检测缺少证据链
2. ✅ `test_review_validates_evidence_file_exists` - 验证证据文件存在性
3. ✅ `test_review_detects_untestable_acceptance_criteria` - 检测不可测试验收标准
4. ✅ `test_review_detects_ui_description_as_requirement` - 检测UI描述冒充需求
5. ✅ `test_review_detects_scenario_gap` - 检测场景缺口

#### EARSValidationTests (7个测试)
1. ✅ `test_valid_ears_event_driven` - EARS Event-driven句式
2. ✅ `test_valid_ears_state_driven` - EARS State-driven句式
3. ✅ `test_valid_ears_unwanted` - EARS Unwanted句式
4. ✅ `test_valid_bdd_format` - BDD格式
5. ✅ `test_valid_chinese_ears` - 中文EARS句式
6. ✅ `test_invalid_format` - 无效格式
7. ✅ `test_empty_criteria` - 空验收标准

#### 测试结果
```bash
Ran 19 tests in 0.794s
OK
```

**全部19个测试通过**（7个P0 + 12个P1）

---

### 6. 前端集成设计

#### 设计文档
- **位置**: `docs/aimaster-p1-frontend-integration.md`
- **内容**: 完整的前端集成方案

#### 核心组件

##### RequirementEvidenceList.vue
- **功能**: 显示需求的证据链列表
- **特性**:
  - 时间轴展示所有证据
  - 置信度标签（高/中/低）
  - 文件路径和行号显示
  - 代码片段语法高亮
  - 一键跳转到编辑器

##### RequirementReviewIssues.vue
- **功能**: 显示和管理复核问题
- **特性**:
  - 问题类别标签
  - 状态管理（待处理/已解决/不修复）
  - 问题详情展开/收起
  - 修复建议提示
  - 一键更新问题状态

#### API 端点

| 方法 | 路径 | 功能 |
|------|------|------|
| GET | `/api/requirements/<id>/evidences/` | 获取证据链列表 |
| GET | `/api/requirements/<id>/review-issues/` | 获取复核问题列表 |
| PATCH | `/api/requirements/review-issues/<id>/` | 更新问题状态 |

---

## 技术亮点

### 1. 智能问题检测
使用多维度启发式规则自动检测需求质量问题：
- 证据链有效性（文件存在性、行号范围）
- 验收标准可观察性（关键行为动词）
- UI vs 业务描述比例
- 场景覆盖度矩阵

### 2. 渐进式质量门槛
- **硬性要求**（阻止提交）：
  - 证据链必填
  - 内容长度最小值
- **软性建议**（警告）：
  - EARS 句式建议
  - 场景覆盖建议

### 3. 多语言支持
- 英文 EARS 5种句式
- BDD 通用格式
- 中文 EARS 句式

### 4. 可扩展架构
- 问题类别易于扩展（新增 category）
- 检测规则模块化
- 前后端分离设计

---

## 文件变更清单

### 后端文件

| 文件 | 变更类型 | 说明 |
|------|---------|------|
| `apps/aimaster/platform_tools.py` | 新增 | +250行，review_requirement_spec + validate_ears_syntax |
| `apps/aimaster/tools.py` | 修改 | +2个import，+2个registry |
| `apps/aimaster/harness.py` | 修改 | +2个tool schema |
| `tests/test_aimaster_p1_features.py` | 新增 | +250行，12个测试用例 |

### 文档文件

| 文件 | 类型 | 说明 |
|------|------|------|
| `docs/aimaster-p1-frontend-integration.md` | 新增 | 前端集成完整设计 |
| `docs/aimaster-code-to-requirements-implementation-summary.md` | 更新 | P0实施总结 |

---

## 使用流程

### 完整工作流

```
1. 【阶段0】静态盘点
   └─> analyze_codebase(project_id)
       └─> 生成 route/model/service/ui/config/test 清单

2. 【阶段1】需求提取
   └─> create_requirements_batch(requirements)
       ├─> 自动验证证据链（必填）
       ├─> 自动验证内容长度
       └─> 自动提示 EARS 建议（警告）

3. 【阶段1.5】独立复核
   └─> review_requirement_spec(project_id)
       ├─> 检测7类问题
       ├─> 创建 RequirementReviewIssue 记录
       └─> 返回问题列表

4. 【人工处理】需求完善
   └─> 前端查看复核问题
       ├─> 查看证据链
       ├─> 修复问题
       └─> 标记问题状态

5. 【阶段2】测试用例生成
   └─> create_testcases_batch(...)
```

---

## 下一步工作 (P2 优先级)

### 1. detect_requirement_drift 工具
- 监控代码变更
- 检测需求漂移
- 自动触发复核

### 2. 人工澄清卡片
- open_questions 转待办
- 澄清后自动更新需求

### 3. 前端实施
- 实现证据链组件
- 实现复核问题组件
- 集成到需求详情页

---

## 总结

P1 功能成功实施，核心成果：

✅ **review_requirement_spec 工具** - 7类问题检测  
✅ **validate_ears_syntax 工具** - 多语言句式验证  
✅ **EARS 质量门槛集成** - 渐进式验证  
✅ **完整测试覆盖** - 19个测试全部通过  
✅ **前端集成设计** - 可视化证据链和问题列表  

P1 功能为需求规格书质量提供了强有力的技术保障，实现了从"凭感觉写需求"到"有证据、可验证、可复核"的质量跃升。
