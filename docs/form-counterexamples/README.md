# 表单探索和反例检索

**测试管理 → 流程验证 → 自主探索 → 科技馆预约**。将路径上限设为 24。示例使用本机浏览器、临时 SQLite 和真实 HTTP，缺陷与业务决定均为合成材料。上一轮的[状态地图](../state-exploration/README.md)仍可使用。

## 先看反例

团体领队先核对参观人数，再按确认或取消。页面切换到下午才显示交通选项。平台读出参观人数最少 1 人、最多 6 人。在表单中试填空值、0、7，浏览器分别给出必填缺失、低于下限、高于上限。三次均未发出 POST，未观察到数据库变动。服务端是否也会拒绝这些输入尚无证据。

[条件与待查问题](sample/conditions.png) · [反例及邻近对照](sample/counterexamples.png) · [逐步证据](sample/evidence.png)

对照「确认预约」成功后的首步页面人数和末步数据人数。18 条确认路径中有 16 条相符、2 条不符。3 条取消路径不参加此次比较。测试仅对每组选择条件取消一次，没有覆盖全部取消组合。

| 时段与交通 | 确认弹窗人数 | 确认响应人数 | 预约表人数 | 刷新后人数 | 剩余名额 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 下午接驳 | 4 | 4 | 4 | 4 | 6 |
| 下午接驳 | 5 | 5 | 4 | 4 | 5 |
| 下午接驳 | 6 | 6 | 5 | 5 | 4 |

- 点击「对照 form-21」和「反例 form-15」能看到，初始均有 10 个名额，只改人数就出现差异。实测记录可推翻“每次显示相同人数”的描述，但登记范围可能受业务约定影响。真实业务中首先要向负责人核对领队是否另行登记。
- 人工采用[合成决定 VISIT-08](../../examples/form-counterexamples/decision.json)，要求名单包含全部访客。打开反例的「复核本条路径」，填写风险、反例、验证方案、独立依据和冲突处理意见。八项预期单独填写，未从实测值生成。保留原角色、实际表单输入、弹窗选择和步骤，生成用例及冻结计划。
- 运行探索时版本，凭证、预约表、刷新后三处记录 4 人，均偏离预期 5 人。通过缺陷页按原计划切换修正版重放。报告保留一次失败、一次通过和一个待处理缺陷。取消路径、输入拦截、导入记录和反例搜索均不算正式执行。

[审批表单](sample/approval.png) · [失败和复现](sample/defect.png) · [执行报告](sample/report.png) · [完整探索导出](sample/forms.json) · [复核及执行明细](sample/acceptance.json)

## 在另一个产品使用

1. 有脱敏轨迹的项目可直接用「导入脱敏轨迹」，参考[退货样例](../../examples/form-counterexamples/refunds.json)。首步可附 `inputs` 保存业务输入。每步需要角色、操作、实际 HTTP 响应和 UI 读数。有读库条件时同时给出 `before` 和 `db`。没有时显式填 `"storage":"unobserved"` 并省略这两个对象。缺少前置数据时不跨轨迹合并状态，也不推荐单因素对照。
2. 已有 Python Playwright 用例可引入[独立采集函数](../../examples/form-counterexamples/observations.py)。测试方提供动作、响应匹配条件、完成等待、输入和字段映射。采集函数只导出显式选定的标量。选择器和响应匹配逻辑保留在测试方的用例中。不要选择个人资料、认证字段或未经脱敏的内容。此函数适合在页面离开前能读取对应 JSON 的交互。请先核对单位、口径和时点。
3. [独立场次样例](../../examples/form-counterexamples/seat_capture.py)实际驱动另一套预约页面，无需读库或在平台注册新执行器。场次接口返回 `open`，示例映射为“可预订”。上午场页面却显示“已满”且预订按钮不可用。[页面截图](sample/seats.png) · [可导入记录](sample/seats.json)。
4. 在「反例检索」按角色、末步操作、响应范围选择两个字段，或选择自动发现的同名字段差异。对退货样例选择失败响应，对比初始数量与末步数量。得到[一条相符、一条反例、一条读数缺失](sample/refunds.png)。重开历史采集可重算最近 20 组比较。导入只作数据分析，不执行文件中的操作，也不会自动发布规则。

## 从干净环境复跑

从仓库根目录运行。只核对本分支已保存的证据时，直接使用 `python3 examples/form-counterexamples/verify.py`。此命令逐条重算比较及预期差异，不验证证据来源，不重新执行产品。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt playwright==1.62.0
# 系统已有 Chromium 时可以跳过，也可设置 CHROMIUM_PATH
backend/.venv/bin/python -m playwright install chromium
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python examples/form-counterexamples/demo.py --output /tmp/forms-demo --port 5191 --keep
```

脚本迁移临时空库，先从独立场次应用采集页面与接口读数，再操作构建后的真实平台。验收后可在本机访问[预约反例](http://127.0.0.1:5191/flow-lab/1?study=1)、[缺陷](http://127.0.0.1:5191/defect/1)、[退货](http://127.0.0.1:5191/flow-lab/1?study=2)和[场次](http://127.0.0.1:5191/flow-lab/1?study=3)。不加 `--keep` 可自动退出，Ctrl+C 清理临时库。演示关闭认证，只绑定本机回环地址。输出目录保留截图和 JSON，可运行 `python3 examples/form-counterexamples/verify.py /tmp/forms-demo` 核对。

## 范围与局限

| 已知差距 | 本轮处理 | 边界 |
| --- | --- | --- |
| 只枚举按钮，漏掉条件必填项 | [浏览器驱动](../../backend/apps/flow_lab/forms/driver.py)读取可见下拉项及一个有界整数输入，切换后重新读取控件 | 自动执行仅限登记的科技馆表单及之前的订单、器材应用。尚不支持任意远端表单、文件上传或多个联动数字框 |
| 同一结果可能来自不同输入 | 状态地图区分输入，缺少持久化证据时保持未知。原生拦截单列 | 表单上限 1–32 条，150 秒后停止派发新路径。预算耗尽会显示未执行数。边界拦截只在第一组选择条件试填 |
| 相同字段名容易误导 | [比较器](../../backend/apps/flow_lab/forms/compare.py)查找同名差异，支持人工另选字段。不同类型或字段缺失单列。邻近对照需要相同起始数据、动作、角色、依赖条件和唯一输入变化 | 仅比较等值，数值和字符串不强制转换。对照只代表已观察条件，不能证明根因 |
| 从评审到重放丢失表单上下文 | [重放器](../../backend/apps/flow_lab/journeys.py)冻结输入、按钮与版本，核验实际步骤和响应，证据不足时不判通过 | 采集结果由确定性逻辑分析，未调用真实模型。跨服务异步、真实身份系统及生产负载仍待验证 |

[验证命令及 CI 调整](regression.md)
