# 生产化加固（2026-11-20）

## 1. 凭据加密
- `apps/core/crypto.py`：Fernet 加密，密钥由 `PLATFORM_SECRET_KEY`（缺省用 Django SECRET_KEY）派生；
  带 `enc:v1:` 前缀，历史明文可平滑读。
- `apps/core/fields.py`：`EncryptedTextField` 透明加解密。
- `Project.db_url` 改为加密字段（迁移 0016 会加密存量数据）；知识库 `sources.db_path` 同样加密存储。
- 展示脱敏：`mask()` 保留协议/主机，隐藏账号密码；DSN 仍可被只读断言正常使用。
- 依赖：`cryptography==50.0.2`（已写入 requirements）。

## 2. 多项目隔离
- 复用既有 `ProjectMember`（owner/admin/tester/developer/viewer）。
- 新中间件 `apps/core/isolation.py`：在 `process_view` 阶段解析 URL 中的
  project/case/requirement/defect/artifact/result/plan，校验成员；非成员 API 返回 403。
- 项目列表按「owner 或成员」过滤；superuser 不受限。
- 开关：`PLATFORM_ENFORCE_PROJECT_ISOLATION=0` 可关闭（默认开）。
- 迁移 0017 把既有用户补为存量项目成员，避免升级后突然失去访问；新项目只有创建者。

## 3. 调度器分布式锁
- `SchedulerLock`（迁移 executions/0005）+ `apps/executions/locks.py`：DB 行锁 + 过期时间（TTL）。
- `run_due_plans` 命令启动即抢锁，抢不到直接跳过；结束释放。多实例不会重复跑计划。

## 4. 备份 / 清理
- `python manage.py backup [--keep 7] [--dry-run]`
  - SQLite：文件快照到 `PLATFORM_BACKUP_DIR`（默认 `backend/backups/`），按保留份数清理；
  - Postgres/MySQL：调用 `pg_dump`/`mysqldump`，缺工具明确报错。
- `python manage.py prune_runs --days 30 [--dry-run]`：删除过期执行记录与 `media/evidence/run-*` 证据目录。

## 5. 效果基准（历史缺陷可检测性）
- `apps/projects/benchmark.py` + `/api/projects/<id>/effectiveness` + 「质量结论 → 效果基准」页。
- **代理口径**（页面上明确写出）：关联召回（挂了用例）、断言召回（用例有可执行断言）、
  可复现（有代码产物且执行过）；按缺陷来源分组（执行失败/安全扫描/Fuzz/其他）。
- 真实召回需要故障注入，平台不改业务代码，因此不把代理指标冒充召回结论。
- bili-music 实测：112 条缺陷中 6 条执行失败类 100% 有链路+断言；安全扫描类 98 条无用例挂接；
  总代理召回 5.4%。

## 验证
- `tests/test_production.py` 7 条：加密落库/脱敏/解密、隔离 403/成员 200、列表过滤、
  锁互斥/释放/过期、备份保留、清理、基准计算。
- 全量 250 tests 通过；前端构建通过。
