# 按流程发现需求并验证用例

**最容易漏掉的失败发生在第四步。** 买家付款 36 元，连续两次取消。两次接口都返回 200，页面都显示“已取消”。在重复退款版中，第二次取消后退款变成 72 元，净收为负 36 元。单验 HTTP 会漏检。按合成会审决定 ORDER-03 核对退款笔数、库存与净收后，平台在第 4 步报告两项差异。

[查看逐步观察](sample/observations.png) · [独立会审](sample/review.png) · [检出矩阵](sample/matrix.png) · [差异](sample/comparison.png) · [缺陷复现](sample/defect.png) · [项目报告](sample/report.png) · [导入配送轨迹](sample/import.png)

## 在本机复跑

从仓库根目录运行。验收使用 Python 3.12、Node 24 和 Chromium。已准备好依赖时只需构建前端并运行最后一行。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt playwright
# 系统没有 Chromium 时执行下一行，或设置 CHROMIUM_PATH
backend/.venv/bin/python -m playwright install chromium
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python examples/order-flow/demo.py --output /tmp/order-demo --port 5186 --keep
```

启动器创建临时平台库、执行迁移并打开无头 Chromium。看到“验收通过”后，可打开 [本机订单实验](http://127.0.0.1:5186/flow-lab/1?study=1&tab=matrix)、[缺陷](http://127.0.0.1:5186/defect/1) 或 [报告](http://127.0.0.1:5186/report/1)。端口被占用时省略 `--port 5186`，用程序输出的地址。去掉 `--keep` 会在验收后退出。按 Ctrl+C 退出保留的服务并清理临时库。

仅限本机隔离验收。启动器跳过项目环境文件，禁用登录和自动安装，仅监听回环地址。不要转发这个端口。演示不修改原有项目数据。已有平台可按常规方式运行 Django 迁移及前端构建，从「测试管理 → 流程验证」进入。

## 如何从观察得到可以复核的规则

1. 点击「采集订单样例」。适配器从页面读取操作控件，在已知的订单业务路径上组合省略付款、重复提交、变更角色、退款不可用、并发等干预。每一步保留操作前数据、角色、请求记录、接口响应、页面状态和操作后读库结果。源码引用指向具体写入位置，仅供定位。
2. 在「流程与风险」展开跨场景缺口，核对前置状态、角色对照、重试和依赖故障是否真的出现。点击「证据」查看已记录事实、推断、未验证假设及冲突。只有同一条件下归一化后的观测量才适合比较。多个来源一致仍需核实业务意图。
3. 进入「独立会审」。采集后规则、决定编号和断言均为空。逐步填写或导入 [合成会审决定](../../examples/order-flow/decisions.json)，修改风险、反例、验证方案和待确认问题。提交前需核实依据，存在冲突还需说明处理理由。文件中 ORDER 编号只用于演示，平台无法验证实际签批人或文件权威性。
4. 确认后一次生成 8 个需求版本、8 条可执行用例、8 份 Python 工件及 1 份冻结计划。任一决定无效则整批回滚。并发修改返回冲突。发布后更改规则需要重新采集，历史证据保留。
5. 在「故障检出矩阵」启动实验。先跑正常对照，再逐个引入故障。对照失败时停止评分，执行中断可继续。点格子查看逐步实测值，可导出 [完整实验 JSON](sample/experiment.json)。漏检时列出已观测到变化但没有断言的字段，供复测与会审。并发顺序变化可能完全合法，不能自动采用对照值作为预期。
6. 从「运行冻结计划」选择重复退款版并批量执行。展开 BUG-001 的失败记录，按原计划复跑，选择正常版。版本、判定依据和逐步证据随结果保存。复跑通过后仍保留历史失败和缺陷，关闭需人工决定。故障实验和正式执行分开统计。

## 功能差距与验证

基线为 [上一轮证据复核](../evidence-review/README.md) 的 `44bdb5e`。

| 环节 | 之前缺少什么 | 本轮实现与验证 |
| --- | --- | --- |
| 需求发现 | 单次 GET 或一次点击无法说明状态变化和副作用 | 8 条流程、23 步。用操作前后快照、接口和 UI 交叉核对，保留源码位置与待确认问题 |
| 用例质量 | 已生成且能通过的用例可能遗漏关键字段 | 独立录入 48 项断言。同一个重复退款故障，单验 200 时漏检，补充资金断言后检出 |
| 执行与隔离 | 多步写操作易受前次运行影响，运行中断容易被误判 | 每条流程独立建库和浏览器上下文。校验冻结工件、会审快照、JUnit 与逐步结果。未完成或版本不符时不判成功，不建业务缺陷 |
| 失败与复现 | 仅有失败文本很难区分页面、接口和数据层 | 查看具体步骤及期望与实测值，关联原用例版本、执行结果、需求和计划 |
| 质量统计 | 主动注入的错误会污染项目通过率 | 6 个版本 × 8 个场景共 48 次实验执行，报告中正式执行与缺陷仍为 0。后续两次正式执行共 16 条，15 通过、1 失败、0 跳过、1 个缺陷 |
| 其他产品 | 单个订单适配器无法描述任意被测系统 | 可导入脱敏轨迹，识别跨层冲突和缺口，转入证据复核。新的写操作和多步自动重放需要相应的可隔离适配器 |

### 场景与反例

| 场景 | 判定重点 | 应能发现的反例 |
| --- | --- | --- |
| 付款后取消 | 完整退款、库存和订单状态 | 接口与页面成功，订单表未更新 |
| 未付款取消 | 释放占用、无退款 | 未收款却产生退款 |
| 重复取消 | 退款与库存只变动一次 | 接口两次成功并重复退款 |
| 访客尝试取消 | 403、订单与资金不变 | 接口拒绝但发生了写入 |
| 退款故障后重试 | 503 后保留原状，恢复后退款一次 | 失败先释放库存，重试再次释放 |
| 争抢最后一件库存 | 只允许一个成功，订单数为 1、库存为 0 | 两个并发提交都成功，库存为负 |
| 付款与取消同时发生 | 两种处理顺序都允许，最终取消、库存恢复且净收为零 | 取消后仍有净扣款 |
| 发货后取消 | 拒绝直接取消，保留付款、库存和发货状态 | 已发货却允许直接退款 |

[验收明细](sample/acceptance.json) 包含正式失败、复跑结果编号、适配器版本与逐场景检出情况。实测检出的五种预设故障为库存未恢复、重复退款、返回成功却未写入、页面已取消但订单未更新、并发超卖。5/5 仅描述这五个变体。每次并发操作经两个本机 HTTP 连接同步发起，单次执行不能证明所有调度顺序均正确。样例基于 SQLite，未模拟真实支付清算、消息迟到或分布式事务。

## 导入其他产品的记录

可先上传 [合成配送轨迹](../../examples/order-flow/delivery-traces.json)。第一条的页面和接口显示“已接单”，库中仍是“待接单”。先核实采样时间、是否允许异步同步及最终时限，再填写冲突处理依据。另一条记录用于对照访客权限。

上传前自行去除敏感数据。前端限制 1 MB。顶层 `traces` 支持 1 至 20 条轨迹，每条有唯一 `key`、标题 `title` 和 1 至 20 个 `steps`。步骤包含 `role`、`action`、`before`、`api`、`ui`、`db`，可选布尔值 `outage`。前后快照需要字符串 `state`，接口需要整数 `http`。每层至多 20 个标量字段。统一各层状态含义后再导入。平台只将文件内容作为数据处理，不执行其中的指令。进入证据复核后可使用已有 GET 或 UI 规则发布用例。

## 单独验证弱断言会漏掉什么

```bash
backend/.venv/bin/python examples/order-flow/sensitivity.py --output /tmp/order-check
```

这个独立实验重新采集一次重复取消流程，同一份观察建立两份独立评审记录。脚本从页面逐项填写规则，保存草稿、刷新核对后发布。两组各自只跑正常对照和重复退款版，不计算完整矩阵得分。最后从用例详情单独执行一次正常版。查看[未断言的变化](sample/missed.png)和[两组原始结果](sample/sensitivity.json)。

## 开发验证

```bash
cd backend
PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings \
  PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python manage.py test test_flow_lab test_behavior_review --noinput
```

浏览器测试需要 Python Playwright 和 Chromium。缺少依赖时检查测试输出中的跳过数。流程生成与比较在本机确定性运行，不调用模型。真实模型、外部产品、生产数据库和常驻调度器均未纳入这次验收。

本轮在 SQLite 上用 `CaptureQueriesContext` 对 8 条流程设置回归检查。整批发布最多 30 条查询，读取冻结脚本最多 5 条，正常版执行服务最多 25 条。正式执行使用一个 pytest 会话，每条用例仍有独立数据库、浏览器上下文和结果编号。包含建缺陷的正式执行请求从 65 条 SQL 降至 37 条，仍超过现有 30 条告警线。上一轮单场景证据发布接口复跑时为 41 条。以上计数受事务和数据库后端影响。

<details>
<summary>本轮 204 项定向回归的命令</summary>

在 backend 目录下运行。覆盖证据复核、用例生成、计划、执行、缺陷、追溯、报告和模型不可用时的处理。测试中的 503、500 和调度数据库异常是显式验证错误处理的输入。

```bash
PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python manage.py test \
  test_flow_lab test_behavior_review test_loop \
  test_ts_runner test_codegen test_codegen_platforms \
  test_report_cache test_report_perf test_case_standard \
  test_static_gate_flaky test_scheduler test_regen \
  test_matrix test_defect_source test_coverage_backfill \
  test_aimaster_requirement_spec test_aimaster_p1_features test_e2e.TraceabilityE2ETest \
  test_e2e.ListEndpointsTest test_ai_and_archscan.ArchScanTest test_executor \
  test_pipeline test_benchmarks_extra test_api_ts \
  test_reverse_requirements.ReverseRequirementsTests.test_model_failure_writes_nothing test_dual_source_mining.PolyglotCrossVerifyAndIdempotencyTests test_aimaster_p2_features \
  test_assertions test_e2e.FinalRoundTest --noinput -v 1
```

</details>
