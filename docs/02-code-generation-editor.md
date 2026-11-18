# 用例一键生成代码、在线编辑调试与代码版本恢复

## 1. 一键生成
- 入口：用例详情页 / 用例列表批量勾选 →「生成代码」
- 接口用例 → pytest + requests 代码：按接口定义（方法、路径、参数、断言）渲染模板，含 fixture、参数化、日志、异常处理、类型标注，符合 PEP 8
- UI 用例 → PO 代码：页面对象类（只含定位与动作）+ pytest 用例（只含步骤与断言），定位来自元素库
- 生成即落库：创建 CodeArtifact 并生成 CodeVersion v1（source=ai_generated），与用例版本绑定（codegen 时的 testcase_version 写死到版本记录）

## 2. 页面查看与编辑（高权限）
- 用例详情页内嵌 Monaco Editor 展示关联代码，语法高亮、只读/编辑按权限切换
- 权限：Owner / 项目管理员 / 被指派的用例维护人可编辑；其他成员只读。Steven 单人模式下 Owner 可编辑全部
- 每次保存 = 新 CodeVersion（source=manual_edit，含 diff 与说明），不覆盖历史

## 3. 在线调试
- 调试在隔离执行容器中运行单条/单个文件，限时、限资源、只能访问测试/预发环境
- DebugRun 记录：代码版本、环境、输入参数、stdout/stderr、退出码、截图/响应证据
- 调试通过不等于正式执行结果，二者分表存储，避免污染回归统计

## 4. 版本历史与恢复
- 代码详情侧边栏：版本列表（版本号、时间、作者、来源、说明）、任意两版本 diff
- 一键恢复：选目标版本 → 确认为新版本（见 docs/01 恢复规则）→ 可选立即调试验证
- 代码与追溯挂钩：CodeArtifact 必绑 testcase；经 testcase 可达 requirement 与 defect。BUG 修复建议可关联到具体代码版本，回归时自动选用例当前代码版本执行
