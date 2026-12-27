# 无说明书时的需求复核

基线为 `766caac`。下表按能改变验收结论的风险排序。

| 功能 | 基线实现和缺口 | 本分支验证入口 |
| --- | --- | --- |
| 需求发现 | `requirements_mgmt/blackbox.py` 从页面和接口生成模块级草稿，包含通用权限和成功状态预期。双源挖掘保留路径与运行记录，引用同一路由不能证明业务规则。 | 测试管理 → 行为证据复核。按明确的场景、上下文和观测量比对来源。证据不足、同一条件下互相矛盾的记录分别展示。 |
| 用例与预期 | `casegen.py` 的规则草稿用“结果与需求验收标准一致”作通用预期。生成草稿与证明业务正确是两个步骤。 | 复核人填写规则来源、断言、风险、反例、验证方法。发布产生普通需求、用例、可执行代码和计划。 |
| 计划与执行 | `executions/plans.py` 创建时保存版本号，执行时读取当前代码。缺失代码只计入内存摘要。 | 固定需求、用例、工件、引擎和代码版本。通过计划页面运行与复跑，数据库保存可关联的跳过原因。 |
| 结果与报告 | `executions/services.py` 依赖退出码和输出关键字，全跳过可能报通过。报告页面已有跳过栏，聚合缺少该字段。 | 用 pytest 的 JUnit 计数判断，报告区分通过、失败与跳过。 |
| 失败与缺陷 | `defects/services.py` 重复失败只保留第一次执行关联，缺陷按用例当前版本写复现步骤。 | 缺陷详情保留每一次失败、快照版本与计划入口，可按原计划复跑。 |
| 模型 | 既有逆向生成依赖模型。源代码或模型补全均无法替产品负责人决定业务规则。 | 新复核流程离线可运行。可选模型只建议有证据引用的澄清问题，不能发布用例。 |

本次验收采用本机隔离的场次余位样例。完整操作、测试结果和已知边界见本目录的验收记录。

## 本地复跑

从仓库根目录运行。下例使用 Python 3.12、Node 24、已安装的 Chromium 和一套空的临时 SQLite 数据库。需要使用其他 Chromium 时，可设置 `CHROMIUM_PATH` 指向可执行文件。没有系统 Chromium 时可在安装 Python 依赖后运行 `backend/.venv/bin/python -m playwright install chromium`。

```bash
python3 -m venv backend/.venv
backend/.venv/bin/python -m pip install -r backend/requirements.txt playwright
npm --prefix frontend ci
npm --prefix frontend run build
backend/.venv/bin/python examples/seat-review/demo.py --output /tmp/seat-demo --keep
```

复核页面、错误版和修正版的地址会显示在终端。打开页面，选择上午场，点击「运行冻结计划」，分别填写两个地址并执行。失败行可打开缺陷，展开失败证据查看差异并回到原计划。按 Ctrl+C 退出，临时库自动清理。省去 `--keep` 则完成验收即退出。

程序只绑定本机回环地址，禁用登录，跳过项目环境文件，运行合成业务样例。请在独立的本地工作区使用，避免端口转发。样例仅使用两个业务角色的本地操作来演示权限差异，不涉及真实身份认证。正式环境沿用项目原有登录和访问控制。

## 从自己的项目开始

1. 进入「测试管理 → 需求 → 行为证据复核」。可选择已有的接口资产或页面资产、手工创建场景、导入[观察文件](sample/observations.json)，或在需求详情选择「从本版证据复核」。复核入口不会自行访问被测地址。
2. 把操作前状态、角色、数据集、环境版本和触发动作写入场景上下文。同一个场景内才比较同名的观测量。HTTP 记录与页面状态需先按业务含义归一，例如这里用 `availability` 表示“当前是否显示可订”。相同请求路径不保证角色和数据相同，资产提取的候选必须人工核对。
3. 在证据对照中展开风险、反例和验证问题。多来源一致时保留推断。存在分歧时保留每条引用和原始值。缺少运行观察时只能保存草稿。模型可选，只能建议引用现有证据的问题，引用无效、离线或返回不可解析时显示规则来源。
4. 选择「评审与验收」，独立录入规则、业务风险、反例、验证方案和决定编号。可保存草稿，冲突还需说明采信依据。系统无法代替评审人核实编号的权威性。对接模型前应按项目规则清理证据中的敏感数据，点击建议按钮会将场景与观察发送给已配置的模型。
5. 验收方式可选择 GET 的具体相对路径、HTTP 状态及顶层 JSON 标量，或页面加载状态、可选的一次点击、可见元素及预期文本。只在授权的隔离环境中执行。评审通过后产生需求关联、用例、代码和计划，发布后的证据只读。升级需求后需重新复核，旧计划仍可用于历史复现。
6. 计划页可重复运行。缺陷详情保留最近 30 条失败关联。报告列出实际执行、缺陷与尚待复核的场景。测试通过不会自动关闭缺陷。用例关联覆盖率的分母是已入库需求，未发现的业务规则不计入。

### 导入约定

顶层 `scenarios` 数组支持 1 至 50 个场景。场景包含稳定英文标识 `key`、`title`、`context`、`observations`。同标识、相同内容复传不会产生重复记录。有相同引用但内容不同的记录时，整批回滚。变更条件或重采已发布的场景时采用新标识。页面文件限制为 1 MB，每个场景最多 100 条记录。

| 观察字段 | 含义 |
| --- | --- |
| `ref`、`note` | 稳定的证据引用与可复查摘要。附件由采集方保管，JSON 导入不会上传本地截图或数据库。 |
| `kind` | `ui`、`api`、`data` 表示实际观察，`code`、`schema`、`dependency`、`contract` 表示线索或契约。 |
| `facet` | `flow`、`data`、`boundary`、`permission`、`concurrency`、`error`、`dependency`。缺少运行记录的维度显示为待验证问题。 |
| `signal` 和 `value` | 可选，一起填写。单一场景中按观测量分组。布尔值与 0 或 1 分开比较，空值与缺失字段分开判定。 |

### 验收记录与样例证据

[浏览器验收明细](sample/acceptance.json) · [原始响应与读库结果](sample/trace.json) · [会审记录](../../examples/seat-review/decisions.md) · [TypeScript 实测](sample/playwright-ts.json)

| 场景 | 本地观测 | 处理 |
| --- | --- | --- |
| 上午场剩余 0 位 | [页面](sample/sut-full.png)显示已满且按钮停用，SQLite 读数为 0，列表接口返回 `open`。 | 保留冲突。缺少冲突说明时发布返回 HTTP 400。依据 SEAT-DEC-01 要求 `full`，原计划在错误版连续失败两次，共用 BUG-001。修正版通过。 |
| 下午场剩余 1 位 | [页面](sample/sut-available.png)与列表均显示可订。 | 先列为推断。依据 SEAT-DEC-04 单独生成浏览器测试，点击场次并校验可见文字，通过。 |
| 场次不存在 | HTTP 404 和业务错误码。 | 保留观察，尚未发布。 |
| 访客预订 | HTTP 403，预订数与余位不变。 | 保留观察，权限规则待复核。 |
| 两名会员争抢最后一个余位 | 同步发出的两个请求返回 201 和 409。预订表增加一条，余位归零。 | 接口和不同表的计数相符，保留推断。单次运行不能证明所有调度次序都正确。 |
| 取消后重新开放 | 未采集到取消流程。 | 保留未验证假设。 |

![复核冲突](sample/review-conflict.png)

![失败证据与计划复跑](sample/defect-evidence.png)

![报告与待复核风险](sample/report.png)

### 实测结果

| 检查 | 结果 |
| --- | --- |
| 空库迁移、Django 系统检查、模型与迁移一致性 | 完成迁移，系统检查无问题，无遗漏迁移 |
| 后端选定回归集 | 186 项全部通过，包含新增的 21 项行为复核测试。覆盖跨项目、角色、并发修改、事务回滚、幂等、历史版本与执行证据。 |
| Vue 生产构建、runner 编译 | 均通过。前端存在第三方包注释和构建体积警告。 |
| 真实 Chromium + Django + pytest | 从测试管理页面导入 6 个场景。2 个发布，4 个待复核。结果 #1 和 #2 失败，#3 和 #4 通过。未捕获浏览器异常为 0。 |
| TS 本地 Playwright CLI | 两版各执行 1 个 API 和 1 个 UI 测试。错误版 API 如期失败，另外 3 次通过。 |

发布一个场景会写入多种版本和关联。在 SQLite 演示中观测到每次发布约 41 条 SQL，超过当前 30 条的告警线，仍需评估大批量发布性能。

### 测试和边界

真实浏览器通过前端入口提交、发布、复跑并检查报告。验收脚本会断言错误版失败、修正版通过、无重复缺陷、无浏览器未处理异常。下列命令分别运行 TypeScript 模板的本地 Playwright Test CLI 以及本次选定的后端回归集。

```bash
npm --prefix runner ci
npm --prefix runner run build
backend/.venv/bin/python examples/seat-review/check_ts.py
cd backend
PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  .venv/bin/python manage.py test \
  test_behavior_review test_loop test_ts_runner test_codegen \
  test_codegen_platforms test_report_cache test_report_perf test_case_standard \
  test_static_gate_flaky test_scheduler test_regen test_matrix \
  test_defect_source test_coverage_backfill test_aimaster_requirement_spec test_aimaster_p1_features \
  test_e2e.TraceabilityE2ETest test_e2e.ListEndpointsTest test_ai_and_archscan.ArchScanTest test_executor \
  test_pipeline test_benchmarks_extra test_api_ts test_reverse_requirements.ReverseRequirementsTests.test_model_failure_writes_nothing \
  test_dual_source_mining.PolyglotCrossVerifyAndIdempotencyTests test_aimaster_p2_features test_assertions test_e2e.FinalRoundTest --noinput -v 1
```

- 选择了与需求挖掘、用例、执行、缺陷、报告和流水线相关的测试，未运行面向外部系统的采集或扫描。模型引用过滤通过标注的离线输入测试。未调用真实模型。TS 命令直接运行 Playwright Test，远程执行服务的交互只做协议回归。
- 已发布的验收条件由人工提供。候选推断以明确归一的观测量和引用为基础，无法自动证明跨环境事实或补全全部业务规则。复杂的多步 UI、写接口、权限与并发业务断言仍需定制用例。证据保存在项目库，外部引用的完整性由提供方维护。
- 计划冻结代码、语言、需求及用例版本。历史数据不足以定位版本时会跳过。被测构建、外部依赖、浏览器、数据集和并发调度仍需复跑人准备。新执行按地址和矩阵区分翻转，原地址原地换版仍可能混淆，旧执行没有目标标识时保留原隔离逻辑。
- 演示为本机单用户开发环境。尚未验证生产鉴权配置、分布式执行、多数据库和大规模导入性能。平台内执行代码继承现有的子进程隔离方式，不适合直接运行不可信代码。
