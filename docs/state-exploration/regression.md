# 验证范围

本轮在临时 SQLite 库、Chromium 和构建后的 Vue 页面完成验收。全部应用仅监听本机地址。两次正式执行都经过真实的 pytest 进程。合成的原版存在预设业务错误，预期一条用例失败，修正版预期同一条用例通过。

- 后端选定 217 项回归通过，耗时 118.818 秒，跳过 0 项。其中有 13 项来自[本轮测试](../../backend/tests/test_state_exploration.py)。覆盖真实页面探测、补探、过期版本、权限、未知输入、跨层冲突、记录缺失、角色差异、拒绝无证据发布、用例执行与重建计划。
- [页面验收](../../examples/state-exploration/demo.py)另行运行。从“测试管理”进入，逐项填写会审表单并刷新，发布后复现失败，查看缺陷，复跑修正版，手动重建计划，再查看报告，探索订单并导入文稿。手动重建的计划只检查快照与版本选择器，未再触发正式执行。
- Django 系统检查与迁移差异检查通过。前端生产构建成功，有依赖注释和产物体积警告。
- 对同一本地样例，合并创建时的版本数据与快照写入，复用已读取的项目和关联记录。首次失败执行从 31 条 SQL 降至告警阈值 30 以内，单条会审发布从 44 降至 39，仍超过 30。发布包括事务保存点、需求与证据落库、用例、工件及计划写入。尚未做多用户压力测试。
- 测试中的缺失浏览器、代码生成失败和调度异常属于有意覆盖的错误分支。未调用外部被测服务或真实模型。未验证生产环境权限、系统定时任务、MySQL 或任意第三方页面的自动接入。

## 复跑选定回归

需先按[运行指南](README.md)安装依赖及 Chromium。从仓库根目录运行以下命令。若浏览器相关测试跳过，需检查本机的 Playwright 与 Chromium 安装。

```bash
npm --prefix frontend run build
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
    --noinput -v 1
```
