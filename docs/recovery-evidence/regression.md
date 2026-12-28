# 验证范围与命令

基于 `main` 的 `29a210b` 继续开发，保留原票务流程、表单检索和旧版脚本指纹。验证使用 Python 3.12、Node 24、Playwright、系统 Chromium 和临时 SQLite。

## 本地检查

- 选定的 293 项 Django 回归全部通过，用时 401.640 秒，零跳过。5 项票务前端测试通过。状态探索、表单、主动退票、出票补偿的存档均核对通过。删除失败差异、改写流水编号、错配执行版本或响应版本的四份副本均被拒绝。

- [恢复测试](../../backend/tests/test_recovery_evidence.py)共 7 项。覆盖有界比较、缺测、布尔值与整数、字段类型变化、历史重算、过期写入、只读用户、未登记参数、浏览器不可用、并发区间与日志、版本和脚本不一致。正常采集、复核、发布和两版重放使用真实服务与浏览器。仅对拒绝分支注入缺少浏览器和错误版本的记录。
- 从测试管理的「流程验证」入口触发浏览器采集，切换到持续离线再返回，手工输入结算条件，刷新核对历史，导出后比对 API。进评审页核对冲突与离线问题，重复添加同一条件只生成两条逐步断言。保存草稿、重载、确认生成计划、批量执行、查看缺陷并复跑。最后导入出库样例，再采集已有退票路径，核实报告的执行计数不受影响。完整流程见[验收脚本](../../examples/recovery-evidence/demo.py)。
- 前端生产构建成功。Vite 对依赖中的注释和超过 900 kB 的分块有警告。Django 系统检查通过，未产生迁移差异。发布一条复核用例触发 39 次 SQL 查询告警，现有阈值为 30。未测高并发发布吞吐。
- 只运行下列模块，未运行全仓所有测试。CI 的浏览器任务已纳入恢复测试，未触发远程 CI 或部署。模型侧验证未配置供应商时的离线提示，未向真实供应商发出请求。

## 复跑命令

在仓库根目录，按[说明](README.md)准备依赖。

```bash
npm --prefix frontend run build
python3 examples/state-exploration/verify.py
python3 examples/form-counterexamples/verify.py
python3 examples/crossmodule-consistency/verify.py --check-source
node --test frontend/tests/ticket-evidence.test.mjs
python3 examples/recovery-evidence/verify.py
cd backend
export PLATFORM_SKIP_DOTENV=1 PYTHONPATH=tests DJANGO_SETTINGS_MODULE=config.test_settings
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
.venv/bin/python manage.py check
.venv/bin/python manage.py makemigrations --check --dry-run
.venv/bin/python manage.py test test_recovery_evidence \
    test_crossmodule_acceptance test_crossmodule_api test_crossmodule_driver \
    test_crossmodule_evidence test_crossmodule_fixture test_crossmodule_replay \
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

需要 Chromium。若本机已有浏览器，可将 `CHROMIUM_PATH` 指向相应可执行文件。未安装时注意核对跳过项。
