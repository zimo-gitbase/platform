# 自动化数据断言生成（阶段 2+）

## 目标
不再依赖人写 SQL：从**真实 schema**（数据库 introspection / Prisma / SQL / Django models）与**需求文本**推导可执行的数据断言，直接写进用例 `test_data.data_checks`，执行时自动运行。

## 实现
- `apps/projects/assertions.py`
  - `table_candidates()`：按列名/类型/命名约定生成"违规查询"，查询结果为空 = 通过（`expect=empty`）：
    - 主键/标识：非空、唯一；
    - `*_id` 外键：必须指向父表（父表按单复数/基础名匹配）；
    - 金额/数量类数值：不为负；
    - 必填文本（name/title/email/phone/code…）：非空串；
    - 跳过 password/secret/token 等敏感列。
  - `llm_candidates()`：把需求约束交给大模型写 SQL，随后**强校验**——只读 SELECT/WITH、单条、引用的表必须在 schema 内；不合格进入 `rejected` 并给出原因，绝不写入。
  - `apply_to_case()`：写入新用例版本（保留审计），同 SQL 去重。
- 接口：
  - `POST /api/projects/<id>/assertions/generate` → 候选（规则 + AI，AI 失败自动回退规则并说明）
  - `POST /api/testcases/<id>/assertions/apply` → 应用所选
  - `POST /api/testcases/<id>/assertions/run` → 立即执行（只读），形成执行记录与证据；失败建 BUG
- 执行侧：`dbcheck.run_checks` 支持 `expect=empty|non_empty`，向后兼容 `expect_rows_min`。
- 未配置被测库（`db_url`/知识库 `db_path`）→ **409 配置错误**，不记为用例失败、不建 BUG。

## 验证
- 11 条单元/接口测试：schema 推导、只读校验、AI 产出被校验/丢弃、版本写入与去重、expect 语义、缺库 409、违规数据失败建单。

## 老博/老巴对抗视角
| 质疑 | 处理 |
|---|---|
| "AI 写 SQL 会不会乱删数据？" | 只读正则 + 单条语句 + 表存在性校验；执行层再校验一次 |
| "没人写 SQL 就不算自动？" | 规则断言完全独立于 AI；AI 只是补充语义 |
| "空结果=通过，会不会永远通过？" | 违规查询语义明确；用例执行时真实跑，有违规行即失败 |
| "缺库算产品 BUG？" | 已改为 409 配置错误，不建单 |

## 边界
- schema 里没有 nullable/unique/enum 元信息（DB introspection 只取列名/类型），唯一/非空是**命名约定推断**，置信度已在候选上标注。
- 没有自动发现跨表业务不变量（如"订单总额=明细之和"），这类需 AI 或人工补充。
- MySQL 方言的标识符引用未做专门适配（当前用无引号标识符，合法标识符可用）。
