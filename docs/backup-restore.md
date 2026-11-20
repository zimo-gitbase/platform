# 备份恢复演练（restore_backup）

> 目标：让"备份能不能恢复"这件事从口头承诺变成可演练、可验证的流程。
> 命令：`backend/apps/executions/management/commands/restore_backup.py`

## 1. 命令

```bash
cd backend

# 演练：把一份 SQLite 备份恢复到目标库（必须先停后端/调度器）
DB_ENGINE=sqlite .venv/bin/python manage.py restore_backup \
    --file /data/backup/platform-20261121T020000Z.sqlite3 \
    --target /data/platform/db.sqlite3 \
    --confirm
```

参数：

| 参数 | 必填 | 说明 |
|---|---|---|
| `--file` | 是 | SQLite 备份文件路径 |
| `--target` | 是 | 恢复到的目标 SQLite 路径（不存在则创建） |
| `--confirm` | 是 | 危险操作确认开关；缺失直接 `CommandError` 拒绝，不动任何文件 |

输出摘要包含：源文件与大小、源 sha256、目标与大小、原目标备份路径、WAL/SHM 备份路径、`PRAGMA integrity_check` 结果、UTC 时间戳。

## 2. 执行顺序（命令内部保证）

1. 缺 `--confirm` → 立即拒绝，**不做任何文件操作**。
2. 校验源文件存在、是普通文件、文件头为 `SQLite format 3\0`；非 SQLite 直接拒绝。
3. 目标已存在时：必须是 SQLite 文件（拒绝覆盖 `notes.txt` 这类无关文件），
   把目标复制为 `<target>.bak.<UTC>`，并把同目录的 `<target>-wal` / `<target>-shm`
   挪到 `<target>.bak.<UTC>-wal` / `-shm`（**避免旧 WAL 应用到新库造成损坏**）。
4. 源文件先复制到同目录临时文件 → 校验 sha256 与源一致 → `os.replace` 原子替换目标。
5. 打开恢复后的库执行 `PRAGMA integrity_check`，首行必须是 `ok`。
6. 任一步失败（复制/校验/完整性）→ **回滚**：把 `.bak.<utc>` 复制回目标、
   把 WAL/SHM 挪回原位；目标原本不存在则删除半成品；最后抛 `CommandError` 说明原因。

## 3. 演练步骤（建议每季度一次）

```bash
# 0) 先做一次当前库的备份（停服务后冷备，或 sqlite3 .backup 热备）
cd backend
sqlite3 db.sqlite3 ".backup '/tmp/drill-src.sqlite3'"
sqlite3 /tmp/drill-src.sqlite3 "PRAGMA integrity_check;"   # 期望 ok

# 1) 在临时目标上演练，不碰生产文件
cp /tmp/drill-src.sqlite3 /tmp/drill-target.sqlite3
DB_ENGINE=sqlite .venv/bin/python manage.py restore_backup \
    --file /tmp/drill-src.sqlite3 --target /tmp/drill-target.sqlite3 --confirm

# 2) 核对业务数据（以迁移表和关键业务表计数为例）
sqlite3 /tmp/drill-target.sqlite3 \
  "SELECT COUNT(*) FROM django_migrations; SELECT COUNT(*) FROM projects_project;"

# 3) 真机演练（维护窗口内，已停后端 + 调度器）
#    确认无误后再执行第 1 节的生产路径命令；观察启动日志与 manage.py check
DB_ENGINE=sqlite .venv/bin/python manage.py check
```

演练记录建议保留：时间窗口、备份文件 sha256、恢复摘要输出、核对的表计数、执行人。

## 4. 风险与前置条件

- **必须停服务**：后端、调度器（`run_due_plans`）、任何持有数据库连接的进程都要停。
  SQLite 单写者，服务在跑时替换文件会出现 `database is locked` 或读到半旧页。
- **覆盖不可逆**（除 `.bak.<utc>`）：恢复后原库内容只存在于备份文件里；确认无误前别删。
- **WAL 陷阱**：目标库存在 `-wal` 时，若只替换主文件，下次打开会把旧 WAL 重放到新库上导致损坏。
  命令会先挪走 sidecar；手工操作时也必须处理。
- **磁盘空间**：同目录需要容纳"源备份 + 目标副本 + 临时副本"三份，预留 ≥3 倍库大小。
- **权限**：目标目录需可写；`integrity_check` 以只读 URI 打开，不会改动数据。
- **完整性 ≠ 业务正确**：`integrity_check` 只查页结构/索引一致性，查不出"恢复到三天前的数据"
  这类逻辑问题，必须配合业务计数核对。

## 5. 非 SQLite（MySQL / PostgreSQL）说明

本命令**只支持 SQLite**，并且刻意拒绝其它格式（`SQLite format 3\0` 文件头校验），
不会对 MySQL 备份做"看起来成功"的假恢复。生产 `DB_ENGINE=mysql` 时请用原生工具：

```bash
# MySQL 逻辑备份恢复（目标库先建好，恢复前同样先备份现有库）
mysql -h <host> -u <user> -p <db> < backup.sql

# PostgreSQL
pg_restore --clean --if-exists -h <host> -U <user> -d <db> backup.dump
```

此时"恢复后校验"改用各库自带手段：MySQL `CHECK TABLE` / `mysqlcheck -c`，
PostgreSQL `pg_dump -s` 对比与业务计数 SQL。演练步骤与风险（停服务、覆盖不可逆、磁盘空间）相同；
若后续接入 MySQL 恢复，建议新增 `restore_backup_mysql` 独立命令，而不是放宽本命令的格式校验。
