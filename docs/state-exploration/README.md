# 从可见操作发现业务路径

入口在 **测试管理 → 流程验证 → 自主探索**。本轮基于 `7190483`，保留上一轮的[订单业务实验](../order-flow/README.md)和[行为证据复核](../evidence-review/README.md)。

器材借用样例中，会员点击“确认归还”后，接口、事件记录和页面均显示“已归还”。器材表的可借数量已恢复为 1，借用状态却仍是“借用中”。刷新页面也回到了“借用中”。这组分歧为业务方留下两个问题。归还成功是否要求入账已经完成？若允许异步入账，允许延迟多久？

验收时采用独立编写的[合成决定 LIB-DEC-04](../../examples/state-exploration/decision.json)，要求成功响应时已经入账。项目里的真实判定仍应由负责人确认。实时页面和事件来自同一响应链，不能按多数票判断哪个状态正确。

[状态地图](sample/map.png) · [刷新差异与角色对照](sample/findings.png) · [逐层证据](sample/layers.png) · [人工断言](sample/approval.png) · [失败和复现](sample/defect.png) · [报告](sample/report.png)

## 怎样重现

如只想核对仓库中保存的样例，在根目录运行 `python3 examples/state-exploration/verify.py`。无需安装前后端依赖。它会重新计算两份状态地图，读取独立会审决定，逐条对照两次执行的实际字段，核查缺陷、计划和文稿假设。该检查只能发现记录间的不一致，无法验证原始记录的来源。重新采集请执行以下步骤。

从仓库根目录运行。需要 Python 3.12、Node 及可用的 Chromium，验收环境使用 Node 24。已有虚拟环境和前端依赖时，可跳过安装。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt playwright
# 没有系统 Chromium 时执行，也可以设置 CHROMIUM_PATH
backend/.venv/bin/python -m playwright install chromium
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python examples/state-exploration/demo.py --output /tmp/path-demo --port 5188 --keep
```

脚本从临时空库迁移开始，通过真实前端创建探索、补探、编辑规则、保存再刷新、发布、执行、查看缺陷并复跑。完成后打开[器材状态地图](http://127.0.0.1:5188/flow-lab/1?study=1)、[订单状态地图](http://127.0.0.1:5188/flow-lab/1?study=2)或[失败证据](http://127.0.0.1:5188/defect/1)。不加 `--keep` 时验收后自动退出，端口被占用可省略 `--port` 使用随机端口。按 Ctrl+C 退出并清理临时库。只绑定本机回环地址，跳过环境文件且关闭登录，请勿对外开放。

## 探索和复核

1. 选择器材借用，设置深度 3、上限 14。初次记录 8 条路径。角色对照会显示会员和访客在同一详情页借用器材分别得到 200 和 403。路径不会因重复回到同一页面而无限增长。
2. 在“未探索操作”里找到“确认归还”，选择“继续探索”。重新进入前置页面，只有角色、页面、控件和数据仍一致才点击。探索后共 9 条路径，5 个页面、8 个不同状态。若直接把初始深度设为 4，会同时探索其他分支，数量可不同。
3. 在“刷新后变化”中打开第 4 步，查看数据变化和完整快照，再进入“复核本条路径”。观察记录里保存运行事实、源码写入线索及冲突引用。风险、反例、验证方案和决定编号可编辑。需要处理跨层冲突，并至少给路径最后一步设置一条独立断言。
4. 生成用例及计划后，选“探索时版本”执行。展开失败记录查看原始步骤，再按原计划切换“修正版”复跑。两次使用相同的用例版本、代码、路径与 8 项业务断言，结果分别为一次失败和一次通过。修正版不会抹掉已经记录的失败。报告保留一个待处理缺陷。
5. 在“测试计划”勾选刚发布的用例，填写名称后点“创建计划”。[手动重建的计划](sample/rebuilt.png)也保留路径重放版本和原状态地图。该入口要求同一计划中的探索用例来自同一组，避免向需要真实地址的普通用例传入隔离版本。手动重建不会自动触发执行。
6. 切换到隔离订单应用。相同算法直接读取订单页面可见按钮，未调用上一轮的订单场景列表。预算 14 条时能看到未建单付款、访客操作和重复提交等路径。[查看订单地图](sample/orders.png)。

[器材路径导出](sample/library.json) · [订单路径导出](sample/orders.json) · [会审、执行、导入与缺陷验收明细](sample/acceptance.json)

## 用于其他产品

在“流程验证”导入[文稿审核脱敏轨迹](../../examples/state-exploration/document-traces.json)，切换到“状态地图”。两条轨迹在相同前置条件下连接到同一页面状态。撤回请求返回 409，审核单数量却从 1 变成了 0。先确认这是否为并行操作或补偿机制，再决定适用规则。

“另存副本”有控件记录，缺少操作结果。“发布”被禁用。选择“建立未验证假设”会生成有原始引用的待查记录，同一缺口重复操作返回原记录。获得运行证据前不能发布。导入数据不会触发点击、网络请求或代码执行。[查看脱敏记录分析](sample/documents.png)。

| 记录字段 | 用法 |
| --- | --- |
| `key`、`title`、`steps` | 沿用订单轨迹文件的顶层 `traces` 数组。最多 20 条轨迹，每条最多 20 步。上传前需去除敏感内容 |
| `role`、`action`、`before`、`api`、`ui`、`db` | 每步必填。前后快照含 `state`，接口含整数 `http`。先统一各来源中状态值的含义 |
| `before_ui`、`ui` | 用 `view` 和 `state` 区分操作前后的页面及业务状态。缺少页面状态时保留未知，读库结果不能填补此项。相邻步骤的界面或数据不连续时会提示断点 |
| `controls`、`disabled` | 操作前可用及禁用的控件名称数组，各不超过 30 项 |
| `next_controls`、`next_disabled` | 操作后控件清单。仅和同角色、同视图、相同状态及数据的清单进行比较 |
| `log`、`reload` | 可选的事件和刷新读数。只有相同业务含义的值才应填写到 `state` |

### 实现与证据边界

| 原有缺口 | 本轮实现 | 仍需核实 |
| --- | --- | --- |
| 元素库能记录页面和点击路径，订单探针预先编排了业务操作 | [广度优先探索](../../backend/apps/flow_lab/exploration/search.py)从页面按钮构建分支，每条路径使用空数据库和新的浏览器上下文 | 当前只自动驱动两个已注册的本机样例。新产品需要能重置数据、读取状态及识别页面就绪的适配器 |
| 同一 URL 可能对应不同画面和前置条件 | [状态对照](../../backend/apps/flow_lab/exploration/graph.py)区分角色、视图、页面状态、可用控件和数据。对比刷新、拒绝后变化、分叉和轨迹断点 | 未采集的隐藏状态仍可能造成误合并。关联两个状态点不能证明跨轨迹拼接的整条路径已执行 |
| 实测结果不一定正确 | 路径取自实际操作，预期由人工录入。可回看每步接口、读库、事件、刷新后状态及[独立规则执行器](../../backend/apps/flow_lab/exploration/checks.py)输出 | 业务编号需人工核实。真实模型、生产系统、跨服务延迟和实际身份系统未纳入本次验收 |
| 部分操作未测却容易被当作已覆盖 | 首轮深度 1–6、路径 1–24。到达 150 秒后停止派发新分支，可继续补探至每组 32 条。禁用和同名控件单列 | 上限控制新路径，已开始的浏览器步骤有各自超时。没有声称覆盖任意输入、表单、弹窗或所有并发顺序 |

本机应用通过 [browser.py](../../backend/apps/flow_lab/exploration/browser.py) 的注册表接入。适配器提供测试角色、临时服务、状态控件及快照读取器。当前一次操作对应一次 POST 和页面序号变化，后续接入其他交互协议需实现相应观察方式。平台接口只接受注册名或脱敏文件。自动探索依靠确定性规则，不调用模型。

### 测试

[查看本轮 217 项回归的复跑命令、验证范围和性能告警](regression.md)。只跑流程相关测试可用下面的命令。

```bash
cd backend
PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings \
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python manage.py test \
  test_state_exploration test_flow_lab test_behavior_review --noinput
```

浏览器相关测试需要 Playwright 和 Chromium。检查输出中的跳过数。独立应用的探索通过真实 Chromium 验证，文稿轨迹仅用于离线数据分析。
