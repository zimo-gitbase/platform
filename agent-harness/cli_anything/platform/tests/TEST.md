# TEST.md — cli-anything-platform

## Part 1 — Test plan

### Inventory

| File | Planned tests | Scope |
|---|---|---|
| `test_core.py` | 54 | path normalization, HTTP client, config precedence, output formatting, JSON parsing, project resolution, Click surface |
| `test_full_e2e.py` | 20 | read-only real-backend workflows, installed-command subprocess tests, REPL help |
| **Total** | **74** | |

### Unit test plan (`test_core.py`)

**`core.client`**
- `normalize_path` prefixes `/api` for bare paths and preserves `/api/...`.
- GET returns decoded JSON and forwards the `Authorization` header.
- Query parameters are URL-encoded and repeated values are supported.
- POST sends a UTF-8 JSON body and receives JSON back.
- 4xx responses raise `PlatformError` with the server's `error` message.
- 401 responses append the "run auth login" hint.
- Connection failures produce an actionable message mentioning `--base-url`.
- Binary downloads return raw bytes.

**`core.config`**
- CLI flags override environment variables, which override the config file.
- Default base URL is used when nothing is configured.
- `mask_token` hides short and long tokens.
- `save_config` writes mode 0600 and `load_config` round-trips.
- Invalid base URL, project id and timeout are rejected.
- `update_config` removes keys when passed `None`.

**`core.output`**
- `display_width` counts CJK characters as two columns.
- `truncate` respects display width and appends `…`.
- `table` aligns mixed CJK/ASCII rows.
- `emit` honors `ctx.obj["json"]`.

**`core.parsing`**
- Inline JSON object parses.
- `@file.json` parses.
- Invalid JSON raises `ClickException`.
- Non-object JSON is rejected by `load_json_object`.

**`core.projects`**
- Explicit project wins.
- Configured project wins over discovery.
- A single visible project is auto-selected.
- Zero projects raises a create-project hint.
- Multiple projects raise an error listing IDs.

**CLI surface**
- Root `--help` lists all 14 top-level commands.
- Every command group `--help` exits 0.
- `--json` works after a subcommand (`project list --json`).
- `config path` prints the isolated config path.
- `config show` masks the token.
- `auth login --save` stores the token and `auth me` works (fake server).
- `project list --json` returns server data (fake server).
- `api call GET /health/ --json` normalizes to `/api/health/` (fake server).
- `project use 2` persists `project_id` (fake server).

### E2E test plan (`test_full_e2e.py`)

All E2E reads target the real platform backend at `PLATFORM_BASE_URL`
(default `http://127.0.0.1:8000`). The local SQLite copy is used; no real
backend data is touched. Mutating endpoints are exercised in `test_core.py`
against a fake server so the database is not polluted.

1. **Backend reachable** — `status --json` reports `health.status == "ok"`.
2. **Auth context** — `auth me --json` returns the expected shape.
3. **Projects** — `project list --json` returns at least one project.
4. **Requirements** — list for a real project returns `requirements`.
5. **Test cases** — list returns `testcases` and a `total`.
6. **Defects** — list returns `defects` and a `total`.
7. **Requirement detail** — `requirement get <id> --json` returns matching ID.
8. **Test case detail** — `testcase get <id> --json` returns matching ID.
9. **Defect detail** — `defect get <id> --json` returns matching ID.
10. **Project report** — `project report --json` has `counts` and `coverage`.
11. **Quality gate** — `quality gate --json` has `passed`/`blockers`.
12. **Traceability** — `quality matrix --json` has rows.
13. **Raw API** — `api call GET /health/ --json` reaches `/api/health/`.
14. **Installed command** — `_resolve_cli("cli-anything-platform")` runs
    `--version` and `project list --json` via subprocess.
15. **REPL help** — `repl --help` exits 0.

### Realistic workflow scenarios

**Workflow A — requirement to execution readiness**
- Simulates: a tester importing a spec, generating cases, then inspecting the
  execution queue.
- Operations: `requirement list` → `testcase list --kind api --all` →
  `quality matrix`.
- Verified: counts are non-negative; every testcase row has `id`, `code`,
  `status`; matrix rows link requirement codes to case counts.

**Workflow B — release gate review**
- Simulates: a release manager checking whether the project may ship.
- Operations: `project report` → `quality gate` → `quality risk` →
  `defect list --status new`.
- Verified: report counts match list totals; gate has a boolean verdict and a
  blocker list; risk rows carry scores.

**Workflow C — pipeline inspection**
- Simulates: checking the latest one-click pipeline and exporting its report.
- Operations: `pipeline list` → `pipeline get <id>` → `pipeline report <id>`.
- Verified: the run has stages; report output starts with `#` (Markdown) or
  `<!DOCTYPE`/`<html` (HTML).

**Workflow D — asset inventory**
- Simulates: reviewing UI elements and knowledge coverage before a regression.
- Operations: `asset elements list` → `asset knowledge show` →
  `asset env check`.
- Verified: page rows have numeric counts; knowledge stats are integers; env
  checks expose boolean `ok`.

### Output verification

- JSON is parsed with `json.loads`; required keys are asserted.
- Human output is checked for table headers and non-empty content.
- CLI subprocess tests assert exit code 0 and parse stdout as JSON where
  `--json` is used.
- No graceful skip: if the backend is unreachable, E2E tests **fail** with an
  instruction to start the backend.

---

## Part 2 — Test results

### Environment

| Item | Value |
|---|---|
| Date | 2026-12-02 |
| Python | 3.14 (`agent-harness/.venv`), Click 8.5.1 |
| CLI install | `pip install -e .` → `cli-anything-platform` 1.0.0 |
| Backend | `http://127.0.0.1:8000`, SQLite copy, `PLATFORM_AUTH_REQUIRED=0` |
| Test project | `#2 bili-music 验收` (272 requirements / 336 test cases / 118 defects) |

### Command

```bash
cd agent-harness
PATH="$PWD/.venv/bin:$PATH" CLI_ANYTHING_FORCE_INSTALLED=1 \
  .venv/bin/python -m pytest cli_anything/platform/tests/ -q
```

### Result

```
74 passed in 12.14s
```

| Suite | Tests | Result | Notes |
|---|---|---|---|
| `test_core.py` | 54 | PASS | Fake HTTP server; config/output/parsing/project resolution/Click surface |
| `test_full_e2e.py` | 20 | PASS | Real backend; installed `cli-anything-platform` resolved from PATH |
| **Total** | **74** | **PASS** | |

### E2E checks actually exercised

- `status --json`, `auth me --json`, `project list --json`
- `requirement list/get`, `testcase list/get`, `defect list/get`
- `project report`, `quality gate`, `quality matrix`, `quality risk`
- `pipeline list`, `pipeline get`, `pipeline report -o report.md` (real Markdown artifact)
- `asset elements list`, `asset knowledge show`, `asset env check`
- `api call GET /health/` (path normalization to `/api/health/`)
- Installed console script `--version` and `project list --json` via subprocess
- `repl --help`; separate manual REPL smoke test with piped `status`/`exit`

### Manual smoke output (REPL)

```
$ printf 'status\nexit\n' | .venv/bin/cli-anything-platform repl
◆ platform [no project] ❯ status
● 后端 http://127.0.0.1:8000：可用
● 账号：免登录/未登录（需登录：否）
● 默认项目：未设置（共 6 个项目）
◆ platform [no project] ❯ exit
  ▸ Goodbye!
```

### Coverage gaps and rationale

- **Mutating endpoints** (create requirement/case/plan/run, defect status, backups)
  are covered against the fake server only. Running them against the local
  SQLite copy would leave permanent rows because the backend exposes no delete
  endpoints for projects/requirements.
- **SSE** (`/api/stream/...`) is intentionally not exercised; `api call` performs
  a normal bounded request and is not an event-stream client.
- **AImaster sessions and ISO variants** are reachable via `api call` but are not
  curated; see `PLATFORM.md` §5.
- **Auth-enabled mode** was not tested live because the running backend uses
  `PLATFORM_AUTH_REQUIRED=0`; login/token persistence is covered by
  `test_core.py` (`test_auth_login_saves_token`).


