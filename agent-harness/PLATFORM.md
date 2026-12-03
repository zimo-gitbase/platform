# PLATFORM.md — CLI architecture for the platform test platform

This document is the software-specific SOP produced in Phase 1–2 of the
CLI-Anything methodology. It records what the platform is, which real backend
the CLI drives, how the command surface was designed, and what is intentionally
left to the generic escape hatch.

## 1. Source analysis

| Item | Finding |
|---|---|
| Project | `platform` — an AI-assisted software test platform |
| Frontend | Vue 3 + Element Plus (`frontend/`) |
| Backend | Django 4.2 application (`backend/`), function-based views returning `{ok: ...}` style JSON |
| API contract | `backend/config/urls.py` — 150+ routes under `/api/` |
| Persistence | SQLite by default (`DB_ENGINE=sqlite`), configurable to PostgreSQL/MySQL |
| Auth | `Authorization: Bearer <token>`; `/api/auth/login`, `/api/auth/setup`, `/api/auth/me` |
| Local auth mode | `PLATFORM_AUTH_REQUIRED=0` for development (no token required) |
| Frontend client | `frontend/src/api.ts` — mirrors the REST contract and was used as the primary endpoint map |

The platform is not a desktop GUI: its "real software" is the Django backend.
Every CLI command therefore calls a live HTTP endpoint. The CLI never
reimplements requirement parsing, case generation, execution or reporting — the
backend remains the single source of truth. This is the same principle the
CLI-Anything harness applies to GIMP/Blender/LibreOffice, with the platform API
playing the role of the native backend.

## 2. Domain model

```
Project
├── Requirement ── versions, acceptance criteria
│   └── TestCase ── steps, code artifacts, assertions
│       ├── ExecutionResult ── evidence, attribution
│       └── Defect ── severity, status, versions, fix suggestion
├── TestPlan ── snapshot of testcase versions, schedule
├── PipelineRun ── env check → prepare → execute → fuzz/security/perf → report
├── PerfRun / SecurityRun / ChaosRun / ApiFuzzRun / CoverageJob
├── DiscoveredApi / PageObject / TestDataBatch
└── ProjectKnowledge ── requirement, API, schema, UI element snapshot
```

All project-scoped resources share the `/api/projects/<id>/...` prefix. Entity
details use top-level routes such as `/api/requirements/<id>/`,
`/api/testcases/<id>/` and `/api/defects/<id>/`.

## 3. Command architecture

The CLI has four layers:

1. **Connection/config** — `core/config.py`, `core/client.py`
2. **Output** — JSON (`--json`) or aligned human tables (`core/output.py`)
3. **Project context** — `core/projects.py` resolves `--project` → env → config
   → single-project fallback
4. **Command groups** — thin wrappers in `commands/`

### Command map

| CLI group | Backend endpoints | Notes |
|---|---|---|
| `config` | local file | `base_url`, `token`, `project_id`, `timeout` |
| `auth` | `/api/auth/*` | login, logout, me, setup, users, user-create |
| `project` | `/api/projects/`, `/report/`, `/members` | list, create, use, current, overview, report, health |
| `requirement` | `/api/projects/<id>/requirements/`, `/api/requirements/<id>/*` | list, get, create, import (multipart), upgrade, regenerate, generate-cases, ai-cases |
| `testcase` | `/api/projects/<id>/testcases/`, `/api/testcases/<id>/*` | list, get, create, run, run-concurrent, run-platform, review, generate-code, assertions |
| `defect` | `/api/projects/<id>/defects/`, `/api/defects/<id>/*` | list, get, status, assign, triage, fix-suggestion, submit-external |
| `plan` | `/api/projects/<id>/plans/`, `/api/plans/<id>/*` | list, create, run (browser/device matrix), schedule |
| `pipeline` | `/api/projects/<id>/pipeline-runs`, `/api/pipeline-runs/<id>/*` | list, create, get, report (md/html), brief, briefs |
| `run perf` | `/api/projects/<id>/perf-runs` | k6 / lighthouse |
| `run security` | `/api/projects/<id>/security-runs`, `/api/security-runs/<id>/ai-analyze` | 5 engines, baseline, AI analysis |
| `run chaos` | `/api/projects/<id>/chaos-runs` | latency/bandwidth/timeout/slicer |
| `run fuzz` | `/api/projects/<id>/api-fuzz` | Schemathesis property-based fuzzing |
| `run coverage` | `/api/projects/<id>/coverage-jobs`, `/api/coverage-jobs/<id>` | rule/LLM case backfill |
| `run explore` | `/api/projects/<id>/exploratory/*`, `/api/exploratory-runs/<id>` | plan/run/list/get |
| `quality` | `/traceability`, `/gate`, `/risk-ranking`, `/release-decision`, `/capability-audit`, `/effectiveness`, `/benchmarks`, `/trend`, `/drift`, `/standard-report`, `/reproductions` | read-mostly quality views + reproduction runs |
| `asset elements` | `/elements/`, `/elements/crawl`, `/elements/page-object`, `/elements/mobile` | list, crawl, page-object, generate-case |
| `asset testdata` | `/testdata/`, `/testdata/<id>/`, `/testdata/cleanup` | factory batches |
| `asset discovery` | `/discover/`, `/discover/postman`, `/discover/generate-cases`, `/api-contract` | API discovery |
| `asset knowledge` | `/knowledge`, `/knowledge/rebuild`, `/knowledge/search`, `/knowledge/versions` | project knowledge base |
| `asset env` | `/environments/check`, `/environments/provision`, `/env-recipes` | environment readiness |
| `admin audit` | `/api/audit-logs` | filter by action/project |
| `admin maintenance` | `/api/maintenance` | backup and dry-run prune |
| `admin scheduler` | `/api/scheduler/status`, `/missed-runs` | scheduler observability |
| `admin task-check` | `/api/projects/<id>/task-checks`, `/api/task-checks/<id>` | project health checks |
| `admin gate-schedule` | `/api/projects/<id>/gate-schedule` | periodic gate evaluation |
| `api call` | any route | generic escape hatch for uncurated endpoints |

## 4. Design decisions

- **Thin client, no business logic.** Commands translate flags into JSON bodies
  and render responses. This keeps CLI behavior identical to the web UI.
- **Project context is explicit but ergonomic.** `--project/-p` wins; otherwise
  `PLATFORM_PROJECT`, then the config file. If exactly one project is visible it
  is used automatically; with many projects the error lists valid IDs.
- **`--json` is available everywhere.** The root flag is injected into every
  subcommand, so both `--json status` and `status --json` work. All JSON is
  UTF-8 and keeps server field names unchanged.
- **Human output is tabular and width-aware.** CJK characters count as two
  columns, and long titles are truncated with `…`; use `--json` when full text
  matters.
- **Mutations are never silent.** Commands print the returned ID/status. Risky
  operations (`admin maintenance prune`) default to dry-run and require
  `--confirm`.
- **Binary endpoints stream to disk.** `pipeline report -o file` and
  `api call ... -o file --raw` write bytes without decoding.
- **REPL is the default entry.** Running the CLI with no subcommand opens the
  unified CLI-Anything REPL skin; commands inside the REPL are the same Click
  tree as one-shot mode.

## 5. Coverage and intentional gaps

- All primary workflows used by the web UI have a curated command.
- The remaining long tail (ISO process audit variants, assistant/AImaster
  sessions, SSE streams, task-check PATCH, design/flows endpoints) is reachable
  through `api call`. SSE endpoints are intentionally not streamed: `api call`
  performs a normal request, so avoid long-lived `/stream/` routes.
- There is no project-delete endpoint in the backend; the CLI does not invent
  one.
- Mutation E2E tests are run against a fake HTTP server so the local platform
  database is not polluted. Read-only E2E tests run against the real backend on
  `127.0.0.1:8000`.

## 6. Running the harness

```bash
cd agent-harness
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[repl]"
cli-anything-platform status
cli-anything-platform repl
pytest cli_anything/platform/tests/ -v
```

The backend must be running (`sh start-dev.sh` from the repository root) for
anything except `config`/`--help`.
