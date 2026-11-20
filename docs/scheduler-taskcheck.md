# 门禁挂调度器 + 任务/队列断言（2026-11-20）

> 本轮目标：让门禁自动按间隔跑；让“积压/超时/消费”这类**非 HTTP** 质量信号能被定时检查并建单。

## 1. 门禁调度

- `Project` 新增：`gate_enabled / gate_interval_hours(默认24) / gate_min_coverage(默认0.8) / last_gate_at`（迁移 0014）。
- `apps/projects/gatesched.py`：`due_projects`（按间隔判定）、`run_due_gates`（跑 gate → 写 `ReleaseDecision(source=scheduled)` → 更新 last_gate_at）。
- 调度器：`manage.py run_due_plans` 每轮在跑完计划后追加门禁与任务检查；单项异常不阻断其他项。
- API：`GET/POST /api/projects/{id}/gate-schedule`（启用、间隔、覆盖阈值，审计）。
- 前端：报告页「定时门禁」区：开关、间隔、覆盖阈值、上次运行时间。

## 2. 任务/队列断言

- 模型 `TaskCheck`（迁移 0014）：`sql_absent`（查出“不该存在”的行，0 行通过）与 `redis_len`（LLEN ≤ 阈值）。
- 实现 `apps/executions/taskcheck.py`：
  - SQL 走 `dbcheck` 的只读校验（只允许单条 SELECT），DSN 取 `config.dsn` → 项目 `db_url` → 知识库 db_path；
  - Redis 用原生 RESP（AUTH/SELECT/LLEN），无额外依赖，连接超时 3s；
  - 结果写 `last_run_at/last_status/last_result`；**fail 建缺陷**（同标题未关闭去重），**error 不建缺陷**（环境类）。
- 调度：`run_due_task_checks` 按 `interval_minutes` 到期执行；API 可手动 `POST /api/task-checks/{id}/run`。
- 前端：报告页「任务 / 队列断言」列表（状态/上次运行/运行/删除）与新增弹窗。

## 3. 真实链路验证（临时项目 SCHEDDEMO，验证后删除）

```
plan 3 -> run 19 (5 cases)
gate SCHEDDEMO -> go
task 积压演示 -> fail
task 空表演示 -> pass
task 不可达队列 -> error
done: 1 plan(s), 1 gate(s), 3 task check(s)
第二轮：done: 0 plan(s), 0 gate(s), 0 task check(s)   ← 间隔未到，正确跳过
```

## 4. 老博/老巴对抗测试与修复

| 章程 | 发现 | 处理 |
|---|---|---|
| 老巴“一次门禁为什么两条记录” | `decide()` 内部落库 + `gatesched` 又落一条 → 每次门禁 2 条 ReleaseDecision | 改为 `decide(persist=False)` 由调度器单点写；单测断言恰好 1 条 |
| 老巴“空项目也能过门禁？” | 没有需求时覆盖率计算为 0，但原逻辑 `if total and rate<min` 直接跳过 → 空项目 passed | 新增阻断“项目没有需求条目，无法计算覆盖率门禁”，加单测 |
| 老巴“调度器挂了门禁还跑吗” | 计划执行抛异常时，门禁仍需运行 | 单测：mock 计划抛错 → 门禁仍落库，心跳记录错误 |
| 老博“error 和 fail 混在一起会怎样” | Redis 不可达若按 fail 处理会制造环境噪音缺陷 | error 只记录不建单，已单测 |
| 老博“检查间隔谁保证” | 手动运行不看间隔，调度器看间隔 | 手动 run 立即执行；调度路径按 `last_run_at + interval_minutes` 跳过，两轮实测为 0 |

## 5. 已知边界

- 只支持 SQL 与 Redis 列表；Kafka/RabbitMQ/SQS、定时任务框架（Celery Beat 等）尚未适配。
- “任务已消费”只能靠 SQL 条件表达（如 pending 超时行数为 0）；无法验证消息内容与 ack 语义。
- 门禁依赖调度进程常驻（`start-scheduler.sh`）；进程不在时页面会提示“调度器未运行”。
- 并发运行两个调度器可能重复执行同一门禁（未加分布式锁）。
