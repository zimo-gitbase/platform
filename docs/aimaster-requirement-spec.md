# AI Master 需求规格书能力（阶段 1）

## 背景

项目 #8 的 AI Master 阶段 1 曾把整个音乐项目落成 12 条一句话模块摘要：每条需求正文
59–164 字，验收标准虽非空，但没有模块章节、功能点清单和边界说明，后续用例只能按模块
冒烟，无法覆盖功能点。

根因不在模型本身，而在平台只提供了「批量落库 Requirement」的工具：

- `create_requirements_batch` 只要求 `title`，`content` 缺失时会退化成标题；
- `RequirementDocument` 没有正文字段，所谓「规格书」只有标题；
- 工具没有质量校验，浅内容会被静默接受；
- 阶段 1 的提示词只写「按功能模块拆分」，没有规定模块文档结构和功能点粒度。

## 新契约

`create_requirements_batch(project_id, document_content, requirements, doc_title)`

### document_content

完整 Markdown 规格书，按 `## 模块名` 分节。每个模块章节至少 200 字，包含：

- 模块目标、用户角色与入口；
- 功能点清单；
- 业务规则、异常与边界；
- 可验收标准。

### requirements

每条需求是一个可独立验收的功能点，必须包含：

| 字段 | 要求 |
| --- | --- |
| `module` | 必填，且规格书中存在对应 `## 模块` 章节 |
| `title` | 必填，模块内不重复 |
| `content` | 至少 150 字：触发条件、输入、处理规则、输出、异常/边界 |
| `acceptance_criteria` | 至少 30 字，可转成测试断言 |
| `feature_points` | 可选，落库时追加到需求正文 |

单次最多 300 条；超过时要求分批，不再静默截断。

### 质量门槛

工具在写入前整体校验；任何一项不满足都返回 `ok=false` 与 `issues`，不创建文档或需求。
AI Master 必须按 `issues` 补全后重试，不得缩小规格或删除字段。

## 数据

- `RequirementDocument` 新增 `content` 字段，保存规格书全文；
- `import_document()` 导入时也会保存原文，便于回溯；
- **不修改已有项目数据**：项目 #8 的 12 条需求与 104 条用例保持原样。

## 验证

```bash
cd backend
/Users/mac/projects/platform/backend/.venv/bin/python manage.py test \
  tests.test_aimaster_requirement_spec apps.aimaster.tests_harness
# Ran 16 tests ... OK
```

测试覆盖：

- 12 条一句话需求被整体拒绝，且不落库；
- 正文过短（低于 150 字）即使规格书完整也会被拒绝；
- 缺模块章节被拒绝；
- 合规的模块规格书与逐功能点需求被正确落库，文档全文可读回；
- 导入文档保留原文；
- 工具 schema 强制 `document_content` 与四个需求字段；
- 系统提示词包含阶段 1 质量门槛。
