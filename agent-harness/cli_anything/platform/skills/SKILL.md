---
name: "cli-anything-platform"
description: >-
  Command-line interface for the platform software test platform.
  Manages projects, requirements, test cases, defects, plans, pipelines,
  performance/security/chaos/fuzz runs, quality gates and test assets through
  the platform Django REST API. Built with the CLI-Anything harness pattern.
---

# cli-anything-platform

CLI harness for **platform** — an AI-assisted software test platform. Every
command calls the real Django backend; the CLI does not reimplement parsing,
generation, execution or reporting.

## Installation

```bash
cd agent-harness
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[repl]"
```

Requires Python 3.10+ and a running backend (`sh start-dev.sh`).

## Configuration

```bash
cli-anything-platform config set base_url http://127.0.0.1:8000
cli-anything-platform auth login --username <user>
cli-anything-platform project use <project-id>
```

Environment variables: `PLATFORM_BASE_URL`, `PLATFORM_TOKEN`,
`PLATFORM_PROJECT`, `PLATFORM_TIMEOUT`, `PLATFORM_JSON=1`.

## Command groups

| Group | Commands |
|---|---|
| status | one-shot health/auth/project/asset summary |
| config | show, path, set, unset |
| auth | login, logout, me, setup, users, user-create |
| project | list, create, use, current, overview, report, health, members |
| requirement | list, get, create, import, upgrade, regenerate, generate-cases, ai-cases |
| testcase | list, get, create, run, run-concurrent, run-platform, review, generate-code, assertions |
| defect | list, get, status, assign, triage, fix-suggestion, submit-external |
| plan | list, create, run, schedule |
| pipeline | list, create, get, report, brief, briefs |
| run | perf, security, chaos, fuzz, coverage, explore |
| quality | matrix, gate, risk, release, capability, effectiveness, benchmark, trend, drift, standard-report, reproductions |
| asset | elements, testdata, discovery, knowledge, env |
| admin | audit, maintenance, scheduler, task-check, gate-schedule, process-audit |
| api | call `<METHOD> <PATH>` for any uncurated endpoint |
| repl | interactive mode (default when no subcommand) |

## For AI agents

- **Always pass `--json`** (it works before or after the subcommand) and parse
  stdout. Human tables are for people.
- **Set the project** with `-p <id>` per command or persist it with
  `project use <id>`. Without it, a single-project account auto-selects, and a
  multi-project account gets an error listing valid IDs.
- **Check before mutating**: `project overview`, `quality gate`, `quality risk`,
  `defect list`, `plan list`.
- **Use `@file.json`** for large payloads: `--data @payload.json` or
  `--config @pipeline.json`.
- **Escape hatch**: `api call GET /projects/2/report/ --json` reaches any
  backend route. Pass `--query key=value` for query args and `-o file --raw`
  for binary downloads.
- **Exit codes**: 0 success, 1 API/config error (message on stderr), 2 usage.
- **Do not stream SSE** (`/api/stream/...`) through `api call`; they are
  long-lived. Poll status endpoints instead (`pipeline get`, `coverage get`,
  `run explore list`).
- **Mutations are real**: creating requirements/cases/plans/runs writes to the
  configured backend. Use a dedicated project for experiments.

## Common workflows

### Daily quality check

```bash
cli-anything-platform status --json
cli-anything-platform -p 2 project report --json
cli-anything-platform -p 2 quality gate --min-coverage 0.9 --json
cli-anything-platform -p 2 quality risk --limit 10 --json
```

### Requirement → cases → execution

```bash
cli-anything-platform -p 2 requirement import --file spec.md --json
cli-anything-platform -p 2 requirement generate-cases 6 --json
cli-anything-platform -p 2 testcase list --kind api --json
cli-anything-platform -p 2 testcase run 29 --base-url http://127.0.0.1:8840 --json
```

### Defect triage loop

```bash
cli-anything-platform -p 2 defect list --status new --json
cli-anything-platform defect triage 1 --json
cli-anything-platform defect assign 1 --assignee zemo --json
cli-anything-platform defect status 1 --status fixed --note "已修复" --json
```

### One-click pipeline

```bash
cli-anything-platform -p 2 pipeline create --config @pipeline.json --json
cli-anything-platform pipeline get 8 --json
cli-anything-platform pipeline report 8 --format md -o report.md
```

## Notes

- `admin maintenance prune` is a dry-run unless `--confirm` is passed.
- `config show` masks the token; the token file is mode 0600.
- Human tables truncate long CJK titles; use `--json` for full content.
- Endpoints not curated (AImaster sessions, ISO variants, design/flows) remain
  available via `api call`.
