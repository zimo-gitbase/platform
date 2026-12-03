# AI Master 代码反推需求集成方案

## 一、背景与目标

### 当前问题

项目 #8 暴露的根本问题是 AI Master 阶段 1 只能"凭感觉"写需求：
- 没有代码库静态盘点，模型只能扫目录凭印象；
- 没有证据链，每条需求无法追溯到源码；
- 没有独立复核，生成错误难以发现；
- 没有质量门槛，12 条一句话摘要能顺利落库。

虽然我们已经加了 `document_content` + 字数门槛，但这只能阻止"一句话需求"，不能保证：
- 需求覆盖代码全貌（路由、模型、服务、UI）；
- 每条需求有实现证据（path:line）；
- 需求可验证（EARS 句式 + 可执行验收标准）；
- 漂移检测（代码变更后需求未更新）。

### 调研共识

业界现在比较一致的做法：

> **先静态盘点代码 → 按模块提取可观察行为 → 用 EARS 写成可验证需求 → 独立复核 + 证据链 → 人工补业务背景 → 持续检测规格漂移。**

关键原则：**extract, don't invent（提取，而不是发明）**。

---

## 二、集成方案总览

### 新增功能模块

| 功能 | 分类 | 优先级 | 对应调研工具 |
|---|---|---|---|
| `analyze_codebase` | 静态分析 | P0 | spec-gen analyze、specmine |
| `review_requirement_spec` | 独立复核 | P0 | reqskill reviewer、spec-gen drift |
| `detect_requirement_drift` | 漂移检测 | P2 | specmine CI check、spec-gen drift |
| 证据链存储与校验 | 数据层 | P0 | specmine `path:line` |
| EARS 句式强制 | 质量门槛 | P1 | Kiro WHEN/IF/WHILE、EARS 官方 |
| 验收标准可执行检查 | 质量门槛 | P1 | Thoughtworks SDD |
| 人工澄清卡片 | 交互层 | P1 | Brownfield 11问、reqskill 上下文倾倒 |

### 数据模型扩展

```python
# backend/apps/requirements_mgmt/models.py

class RequirementEvidence(models.Model):
    """需求证据链：每条需求必须有至少一条 path:line 证据。"""
    requirement_version = models.ForeignKey(RequirementVersion, on_delete=models.CASCADE, related_name="evidences")
    file_path = models.CharField(max_length=500)
    line_number = models.PositiveIntegerField(null=True, blank=True)  # None 表示整个文件
    snippet = models.TextField(blank=True)  # 代码片段，便于前端展示
    confidence = models.CharField(max_length=20, choices=[("high","高"),("medium","中"),("low","低")], default="medium")
    created_at = models.DateTimeField(auto_now_add=True)

class RequirementReviewIssue(models.Model):
    """复核问题：fresh-context reviewer 发现的问题。"""
    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="review_issues")
    category = models.CharField(max_length=20, choices=[
        ("omission","遗漏行为"),
        ("contradiction","矛盾"),
        ("misclassification","误分类"),
        ("ui_description","UI描述冒充需求"),
        ("scenario_gap","场景缺口"),
        ("no_evidence","无证据"),
        ("untestable","不可测试"),
    ])
    description = models.TextField()
    code_location = models.CharField(max_length=500, blank=True)  # 相关代码位置
    fix_suggestion = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=[("open","待处理"),("resolved","已解决"),("wontfix","不修复")], default="open")
    created_at = models.DateTimeField(auto_now_add=True)

class CodebaseScanResult(TimeStampedModel):
    """代码库静态分析结果：路由、模型、服务、UI、配置、测试清单。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="codebase_scans")
    scan_type = models.CharField(max_length=20, choices=[
        ("route","路由"),
        ("model","数据模型"),
        ("service","服务层"),
        ("ui","UI组件"),
        ("config","配置"),
        ("test","测试"),
    ])
    inventory = models.JSONField(default=dict)  # {file: [item_name, ...]}
    summary = models.TextField(blank=True)
    scan_timestamp = models.DateTimeField(auto_now_add=True)
```

---

## 三、核心工具实现

### 3.1 `analyze_codebase` 工具

**目的：** 先静态盘点，再让 LLM 读；减少"凭感觉扫仓库"。

**输入：**
- `project_id: int`
- `scan_types: list[str]` — 可选 `["route", "model", "service", "ui", "config", "test"]`

**输出：**
```json
{
  "ok": true,
  "scans": [
    {
      "scan_type": "route",
      "inventory": {
        "backend/apps/projects/views.py": ["GET /api/projects/", "POST /api/projects/"],
        "backend/apps/requirements_mgmt/views.py": ["GET /api/requirements/", ...]
      },
      "summary": "发现 23 条路由，覆盖 projects、requirements_mgmt、executions 三个应用"
    },
    {
      "scan_type": "model",
      "inventory": {
        "backend/apps/projects/models.py": ["Project", "Iteration", "Baseline", "ProjectMember"],
        "backend/apps/requirements_mgmt/models.py": ["RequirementDocument", "Requirement", "RequirementVersion"]
      },
      "summary": "发现 15 个数据模型"
    }
  ]
}
```

**实现要点：**

```python
# backend/apps/aimaster/platform_tools.py

def analyze_codebase(project_id: int, scan_types: list[str] | None = None) -> dict[str, Any]:
    """静态盘点代码库，生成 inventory，供 LLM 按模块提取需求。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import CodebaseScanResult
    import os
    import re
    
    project = Project.objects.get(id=project_id)
    # 假设项目根目录是 settings.BASE_DIR 或项目配置
    base_dir = "/Users/mac/projects/platform"  # 实际从配置读
    
    scan_types = scan_types or ["route", "model", "service", "ui", "config", "test"]
    results = []
    
    for scan_type in scan_types:
        if scan_type == "route":
            inventory = _scan_routes(base_dir)
        elif scan_type == "model":
            inventory = _scan_models(base_dir)
        elif scan_type == "service":
            inventory = _scan_services(base_dir)
        elif scan_type == "ui":
            inventory = _scan_ui_components(base_dir)
        elif scan_type == "config":
            inventory = _scan_configs(base_dir)
        elif scan_type == "test":
            inventory = _scan_tests(base_dir)
        else:
            continue
        
        scan_result = CodebaseScanResult.objects.create(
            project=project,
            scan_type=scan_type,
            inventory=inventory,
            summary=_generate_summary(scan_type, inventory),
        )
        results.append({
            "scan_type": scan_type,
            "inventory": inventory,
            "summary": scan_result.summary,
        })
    
    return {"ok": True, "scans": results}

def _scan_routes(base_dir: str) -> dict[str, list[str]]:
    """扫描路由：解析 Django urls.py、Flask 路由、FastAPI 路由等。"""
    # 实现：用 AST 或正则解析 views.py 和 urls.py
    # 返回 {file_path: ["GET /api/xxx", "POST /api/yyy"]}
    pass

def _scan_models(base_dir: str) -> dict[str, list[str]]:
    """扫描数据模型：解析 Django models.py、SQLAlchemy 模型等。"""
    # 实现：用 AST 解析 models.py，提取 class XXX(models.Model)
    pass

# 其他 _scan_* 类似
```

**集成到 AI Master harness：**

```python
# backend/apps/aimaster/harness.py

TOOL_SCHEMAS.append({
    "type": "function",
    "function": {
        "name": "analyze_codebase",
        "description": "【阶段0】静态盘点代码库，生成路由、模型、服务、UI、配置、测试清单，供按模块提取需求",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer", "description": "项目 ID"},
                "scan_types": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["route", "model", "service", "ui", "config", "test"]},
                    "description": "要扫描的类型，默认全部",
                },
            },
            "required": ["project_id"],
        },
    },
})
```

---

### 3.2 增强 `create_requirements_batch`

**新增字段：**

```python
def create_requirements_batch(
    project_id: int,
    requirements: list[dict[str, Any]],
    doc_title: str = "AI Master 自动生成需求规格说明书",
    document_content: str = "",
) -> dict[str, Any]:
    # ... 现有逻辑 ...
    
    # 新增字段校验
    for index, item in enumerate(requirements):
        # 证据链必填
        evidences = item.get("evidences", [])
        if not evidences:
            issues.append({
                "index": index,
                "field": "evidences",
                "message": "每条需求必须至少一条 path:line 证据",
            })
        
        # 置信度
        confidence = item.get("confidence", "medium")
        if confidence not in ["high", "medium", "low"]:
            issues.append({
                "index": index,
                "field": "confidence",
                "message": "confidence 必须是 high/medium/low",
            })
        
        # 非目标（可选，但鼓励填）
        non_goals = item.get("non_goals", "")
        if not non_goals:
            # 只警告，不拒绝
            pass
        
        # 待确认问题（可选）
        open_questions = item.get("open_questions", "")
    
    if issues:
        return {"ok": False, "error": "需求规格书未通过质量门槛，未写入任何数据；请补全后重试", "issues": issues}
    
    # 落库时存储证据链
    with transaction.atomic():
        # ... 创建 RequirementDocument 和 Requirement ...
        
        for item in requirements:
            # ... 创建 Requirement 和 RequirementVersion ...
            
            # 存储证据链
            for evidence in item.get("evidences", []):
                RequirementEvidence.objects.create(
                    requirement_version=version,
                    file_path=evidence.get("file_path", ""),
                    line_number=evidence.get("line_number"),
                    snippet=evidence.get("snippet", ""),
                    confidence=item.get("confidence", "medium"),
                )
```

**工具 schema 更新：**

```python
# backend/apps/aimaster/harness.py

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "create_requirements_batch",
            "description": "【阶段1】落库模块化需求规格书全文（Markdown）与逐功能点需求；内容过浅会被整体拒绝并要求重写",
            "parameters": {
                "type": "object",
                "properties": {
                    "project_id": {"type": "integer"},
                    "document_content": {
                        "type": "string",
                        "description": "完整 Markdown 规格书：按 ## 模块分节，每节含模块目标、功能点、业务规则、异常/边界、验收标准",
                    },
                    "requirements": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "module": {"type": "string", "description": "模块名，必须与 document_content 中的 ## 模块 章节对应"},
                                "title": {"type": "string", "description": "功能点标题"},
                                "content": {
                                    "type": "string",
                                    "description": "功能点完整说明：触发条件、输入、处理规则、输出、异常/边界，至少 150 字",
                                },
                                "acceptance_criteria": {
                                    "type": "string",
                                    "description": "可测试的验收标准（EARS 句式或 Given/When/Then），至少 30 字",
                                },
                                "evidences": {
                                    "type": "array",
                                    "description": "证据链：至少一条 path:line",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "file_path": {"type": "string", "description": "文件路径"},
                                            "line_number": {"type": "integer", "description": "行号（可选）"},
                                            "snippet": {"type": "string", "description": "代码片段（可选）"},
                                        },
                                        "required": ["file_path"],
                                    },
                                },
                                "confidence": {
                                    "type": "string",
                                    "enum": ["high", "medium", "low"],
                                    "description": "置信度：high（确定）/ medium（推测）/ low（不确定）",
                                },
                                "non_goals": {
                                    "type": "string",
                                    "description": "非目标：明确不做什么（可选但鼓励）",
                                },
                                "open_questions": {
                                    "type": "string",
                                    "description": "待确认问题：代码无法证明的业务背景（可选）",
                                },
                            },
                            "required": ["module", "title", "content", "acceptance_criteria", "evidences", "confidence"],
                        },
                    },
                    "doc_title": {"type": "string", "description": "规格书标题"},
                },
                "required": ["project_id", "document_content", "requirements"],
            },
        },
    }
]
```

---

### 3.3 `review_requirement_spec` 工具（P0）

**目的：** 用 fresh-context reviewer 子代理独立复核，发现遗漏、矛盾、误分类、无证据等问题。

**输入：**
- `project_id: int`
- `requirement_ids: list[int]` — 要复核的需求 ID 列表（可选，不填则复核全部未复核的）

**输出：**
```json
{
  "ok": true,
  "issues": [
    {
      "requirement_id": 123,
      "category": "omission",
      "description": "代码有权限校验（admin_required），需求未提及",
      "code_location": "backend/apps/projects/views.py:45",
      "fix_suggestion": "补充权限需求：只有 admin 可创建项目"
    },
    {
      "requirement_id": 124,
      "category": "no_evidence",
      "description": "需求引用 backend/xxx.py:100，但该文件只有 50 行",
      "code_location": "",
      "fix_suggestion": "更新证据链为正确的 path:line"
    }
  ]
}
```

**实现：**

```python
# backend/apps/aimaster/platform_tools.py

def review_requirement_spec(project_id: int, requirement_ids: list[int] | None = None) -> dict[str, Any]:
    """【阶段1.5】独立复核需求规格：用 fresh-context reviewer 子代理对照代码审查。"""
    from apps.projects.models import Project
    from apps.requirements_mgmt.models import Requirement, RequirementReviewIssue
    
    project = Project.objects.get(id=project_id)
    if requirement_ids:
        requirements = Requirement.objects.filter(id__in=requirement_ids, project=project)
    else:
        requirements = Requirement.objects.filter(project=project, review_issues__isnull=True).distinct()
    
    issues = []
    for req in requirements:
        # 读取需求内容与证据
        version = req.versions.order_by("-version_no").first()
        if not version:
            continue
        
        evidences = version.evidences.all()
        
        # 调用 LLM reviewer（这里需要集成 LLM API，或者通过 AI Master harness 调用）
        # 伪代码示意：
        review_result = _call_llm_reviewer({
            "requirement": {
                "title": req.title,
                "content": version.content,
                "acceptance_criteria": version.acceptance_criteria,
                "evidences": [{"file": e.file_path, "line": e.line_number} for e in evidences],
            },
            "codebase": _get_codebase_snapshot(project),
        })
        
        for issue_data in review_result.get("issues", []):
            issue = RequirementReviewIssue.objects.create(
                requirement=req,
                category=issue_data["category"],
                description=issue_data["description"],
                code_location=issue_data.get("code_location", ""),
                fix_suggestion=issue_data.get("fix_suggestion", ""),
            )
            issues.append({
                "requirement_id": req.id,
                "category": issue.category,
                "description": issue.description,
                "code_location": issue.code_location,
                "fix_suggestion": issue.fix_suggestion,
            })
    
    return {"ok": True, "issues": issues}
```

**集成到 AI Master harness：**

```python
TOOL_SCHEMAS.append({
    "type": "function",
    "function": {
        "name": "review_requirement_spec",
        "description": "【阶段1.5】独立复核需求规格：fresh-context reviewer 对照代码审查，输出遗漏/矛盾/误分类/无证据/不可测试等问题",
        "parameters": {
            "type": "object",
            "properties": {
                "project_id": {"type": "integer"},
                "requirement_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "要复核的需求 ID 列表（可选，不填则复核全部未复核的）",
                },
            },
            "required": ["project_id"],
        },
    },
})
```

---

### 3.4 `detect_requirement_drift` 工具（P2）

**目的：** 代码变更后，标记哪些需求 stale / uncovered / orphaned。

**输入：**
- `project_id: int`
- `git_diff: str` — git diff 输出（可选，不填则自动 git diff main）

**输出：**
```json
{
  "ok": true,
  "drift": [
    {
      "file": "backend/apps/projects/views.py",
      "changed_lines": "+30,-10",
      "affected_requirements": [123, 124],
      "drift_type": "stale",
      "message": "文件已修改，但需求 REQ-001、REQ-002 未更新"
    },
    {
      "file": "backend/apps/newapp/models.py",
      "changed_lines": "+50",
      "affected_requirements": [],
      "drift_type": "uncovered",
      "message": "新增文件，无需求覆盖"
    }
  ]
}
```

**实现：**

参考 specmine 的 `index.json` + CI check，或 spec-gen 的 drift 检测。

---

## 四、AI Master 工作流升级

### 新增"阶段 0：代码盘点"

```python
# backend/apps/aimaster/harness.py

_build_master_system_prompt():
    # 在现有的 7 阶段之前插入阶段 0
    
    prompt += """
### 阶段 0：代码库静态盘点（仅针对已有项目的需求反推）

如果用户要求"从现有代码生成需求"或"反推需求"，必须先执行阶段 0：

1. 调用 `analyze_codebase(project_id, ["route", "model", "service", "ui", "config", "test"])`
2. 读取返回的 inventory，按模块聚类（3-8 个领域）
3. 对每个领域提取：
   - entities：数据实体、字段、关系
   - operations：增删改查、状态变更
   - rules：校验、权限、配额
   - side_effects：通知、下载、缓存、外部调用
   - errors：异常分支、重试、降级
   - ui：页面/组件/入口（如果有前端）
4. 输出 JSON：
   {
     "domains": [
       {
         "name": "项目管理",
         "files": ["backend/apps/projects/views.py", "backend/apps/projects/models.py"],
         "entities": ["Project", "Iteration", "Baseline"],
         "operations": ["创建项目", "列出项目", "删除项目"],
         "rules": ["owner 才能删除项目", "项目 key 唯一"],
         "side_effects": ["发送通知"],
         "errors": ["项目不存在返回 404"],
         "ui": []
       }
     ]
   }

5. 完成阶段 0 后，进入阶段 1（需求规格书落库），此时 `document_content` 和 `requirements` 必须基于阶段 0 的事实 JSON 编写，每条需求必须带 evidences。

### 阶段 1：需求规格书质量门槛（不满足不得进入阶段2）

- **证据链必填**：每条需求必须至少一条 `evidences: [{file_path, line_number?, snippet?}]`，找不到证据就写进 `open_questions`，不得编造 path:line。
- **EARS 句式**：验收标准必须覆盖至少一种 EARS 句式：
  - Event-driven: `WHEN <trigger>, THE SYSTEM SHALL <response>`
  - State-driven: `WHILE <state>, THE SYSTEM SHALL <response>`
  - Unwanted behaviour: `IF <condition>, THEN THE SYSTEM SHALL <response>`
- **置信度**：每条需求必须标注 `confidence: high/medium/low`
- **非目标**（鼓励）：明确不做什么
- **待确认问题**（鼓励）：代码无法证明的业务背景

### 阶段 1.5：独立复核

调用 `review_requirement_spec(project_id)` 后，AI Master 必须：
1. 读取返回的 issues
2. 逐条向用户展示问题（category、description、fix_suggestion）
3. 用户确认后，修复问题（更新需求或标记 wontfix）
4. 重新落库

### 阶段 2–7：用例生成与执行

（保持不变）
"""
```

---

## 五、前端集成

### 5.1 新增"从代码反推需求"入口

在项目详情页新增按钮：**"从代码生成需求"**

流程：
1. 用户点击按钮 → 前端调用 `POST /api/aimaster/analyze-codebase/`
2. 后端调用 `analyze_codebase(project_id)` → 返回 inventory
3. 前端展示 inventory，让用户确认
4. 用户点击"生成需求" → 前端调用 `POST /api/aimaster/sessions/` 启动 AI Master 会话
5. AI Master 阶段 0 读取 inventory → 阶段 1 写需求 → 阶段 1.5 复核 → 展示问题给用户
6. 用户逐条确认/修复 → 最终落库

### 5.2 需求详情页展示证据链

在需求详情页新增"证据链"标签页：
- 显示 `RequirementEvidence` 列表（file_path, line_number, snippet, confidence）
- 点击 path:line 可跳转到代码（如果集成了 GitLab/GitHub）

### 5.3 需求复核问题面板

在需求详情页新增"复核问题"标签页：
- 显示 `RequirementReviewIssue` 列表（category, description, code_location, fix_suggestion）
- 用户可标记问题为"已解决"或"不修复"

---

## 六、实施计划

### P0（本周）

- [ ] 新增数据模型：`RequirementEvidence`、`RequirementReviewIssue`、`CodebaseScanResult`
- [ ] 实现 `analyze_codebase` 工具（先支持 Django route + model 扫描）
- [ ] 增强 `create_requirements_batch`：增加 evidences、confidence、non_goals、open_questions 字段
- [ ] 更新 AI Master harness：增加阶段 0、工具 schema、系统提示词
- [ ] 编写测试用例

### P1（下周）

- [ ] 实现 `review_requirement_spec` 工具（集成 LLM reviewer）
- [ ] 前端：新增"从代码生成需求"入口
- [ ] 前端：需求详情页展示证据链与复核问题
- [ ] EARS 句式强制校验
- [ ] 验收标准可执行性检查

### P2（下下周）

- [ ] 实现 `detect_requirement_drift` 工具
- [ ] 前端：需求漂移检测报告页面
- [ ] 人工澄清卡片（11 个角色化问题）
- [ ] 完整端到端测试

---

## 七、参考资料

调研报告中的关键工具与论文：
- [spec-gen](https://github.com/kchanqualys-org/spec-gen)
- [specmine](https://github.com/dspachos/specmine)
- [spec-miner](https://www.skillselion.com/skills/jeffallan/claude-skills/spec-miner)
- [EARS 官方说明](https://alistairmavin.com/ears/)
- [Brownfield 文档重建实验](https://llm-coding.github.io/brownfield-experiment)
- [Thoughtworks: Spec-driven development](https://www.thoughtworks.com/en-us/insights/blog/agile-engineering-practices/spec-driven-development-unpacking-2025-new-engineering-practices)
