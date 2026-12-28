# 回归与 CI

基线为 `65c168c`。本地使用 Python 3.12、Node 24、Playwright 1.62、系统 Chromium 及临时 SQLite。所有被测服务均为隔离样例。

## 验证记录

- 本地选定 248 项回归通过，用时 281.649 秒，零跳过。运行期间修正配方输入校验，受影响的四个模块另行运行 22 项，全部通过，其中 21 项和原回归重叠。下方命令在最终版本会发现 249 项。未运行完整仓库的所有测试。
- 从临时空库操作真实页面，覆盖自动建议、比较结果刷新、单因素对照、独立断言草稿、会审、执行、缺陷、复跑和报告，再导入退货与无读库权限的场次记录。浏览器未报告页面异常。复制存档并删去原版差异后，核对脚本如期拒绝了被改动的结论。
- 前端生产构建完成。Vite 提示现有依赖注释以及部分产物体积超过 900 kB。Django 系统检查、迁移差异检查和上一轮状态探索离线核对均通过。
- [表单测试](../../backend/tests/test_form_exploration.py)包含真实浏览器回放、过期分析冲突、只读成员、缺失输入及证据校验等。页面验收单独运行。发布一条复核用例时仍触发 39 条 SQL 的查询量告警，超过现有阈值 30。未做并发负载验证。
- 运行 [verify.py](../../examples/form-counterexamples/verify.py) 可从存档重算表单、退货、场次三组结论。交叉验证同一复核记录、用例、实际输入、独立断言及报告。脚本只能核对有限的记录一致性，无法证明上传数据的来源。

## 上游 CI 失败原因与修复

[CI 记录](https://github.com/zimo-gitbase/platform/actions/runs/52203224970)和 [CD 记录](https://github.com/zimo-gitbase/platform/actions/runs/52203224880)中，后端运行 680 项，报 5 个错误、2 项失败。前端和浏览器执行器任务通过，NestJS 任务在依赖缓存阶段找不到 API 目录。该提交和此前的合入提交均出现此类任务失败。以下为本分支的改动，尚未验证 GitHub 托管执行结果。

| 问题 | 修复与本地验证 |
| --- | --- |
| 模型工具、流程设计和发布判断测试受运行机器配置影响 | 在未配置供应商的环境复现 3 个错误与 2 项失败。明确隔离测试用的模型协议和配置分支，增加未配置时不得调用模型的检查。工具循环上限改为确切轮数，未知工具需返回实际错误。未调用真实模型 |
| 两项环境配方测试取不到已创建的配方 | 系统已有 PyYAML，干净安装的依赖清单缺少该项。补充对应依赖，修正无效输入返 500 的行为。非法 YAML 不回显输入内容。测试验证返回 400 且没有新配方。四个受影响测试模块复跑 22 项通过 |
| 仓库没有 `api/` 目录 | CI 必须运行 Django 浏览器流程。若有 NestJS 目录，还需安装、生成客户端并构建。对只含 Django、NestJS 资料缺失和两套源码齐全三种目录状态分别运行了工作流的检测脚本，退出码依次为 0、1、0。未执行不存在的 NestJS 构建 |

## 重跑

先按[说明](README.md)安装依赖。从仓库根目录运行。这里只列选定模块，覆盖上轮 217 项、本轮表单分析和受影响模块。最新代码额外增加了一项错误配方不入库的检查。

```bash
npm --prefix frontend run build
python3 examples/state-exploration/verify.py
python3 examples/form-counterexamples/verify.py
cd backend
export PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test \
    test_state_exploration test_flow_lab test_behavior_review \
    test_loop test_ts_runner test_codegen \
    test_codegen_platforms test_report_cache test_report_perf \
    test_case_standard test_static_gate_flaky test_scheduler \
    test_regen test_matrix test_defect_source \
    test_coverage_backfill test_aimaster_requirement_spec test_aimaster_p1_features \
    test_e2e.TraceabilityE2ETest test_e2e.ListEndpointsTest test_ai_and_archscan.ArchScanTest \
    test_executor test_pipeline test_benchmarks_extra \
    test_api_ts test_reverse_requirements.ReverseRequirementsTests.test_model_failure_writes_nothing test_dual_source_mining.PolyglotCrossVerifyAndIdempotencyTests \
    test_aimaster_p2_features test_assertions test_e2e.FinalRoundTest \
    test_form_exploration test_envrecipes test_assistant_tools \
    test_release test_designer \
    --noinput -v 1
```

浏览器测试需要本机 Chromium，或将 `CHROMIUM_PATH` 设置为 Playwright 安装的可执行文件。缺失时请核对跳过项。
