# cli-anything-platform

Command-line harness for the **platform** software test platform. It talks to
the real Django backend over the REST API — requirements, test cases, defects,
plans, pipelines, performance/security/chaos runs, quality gates, assets and
operations — with both human tables and `--json` output.

Built with the [CLI-Anything](https://github.com/HKUDS/CLI-Anything) harness
methodology. See `../../PLATFORM.md` for the architecture analysis.

## Requirements

- Python **3.10+**
- A running platform backend (default `http://127.0.0.1:8000`)
- Optional: `prompt-toolkit` for the best REPL experience

Start the backend from the platform repository root:

```bash
sh start-dev.sh
# or, for a local SQLite run:
cd backend && PLATFORM_AUTH_REQUIRED=0 DB_ENGINE=sqlite python manage.py runserver 127.0.0.1:8000
```

## Install

```bash
cd agent-harness
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[repl]"
```

Verify:

```bash
cli-anything-platform --version
cli-anything-platform --help
which cli-anything-platform
```

You can also run it without installing:

```bash
PYTHONPATH=. python3 -m cli_anything.platform --help
```

## First run

```bash
# Point at the backend (or use PLATFORM_BASE_URL)
cli-anything-platform config set base_url http://127.0.0.1:8000

# If auth is enabled:
cli-anything-platform auth login --username steven
cli-anything-platform auth me

# Pick a default project
cli-anything-platform project list
cli-anything-platform project use 2

# One-shot health/context summary
cli-anything-platform status
```

Configuration is stored at `~/.config/cli-anything-platform/config.json`
(override with `CLI_ANYTHING_PLATFORM_CONFIG`). Tokens are written with mode
`0600` and masked by `config show`.

Environment variables take precedence over the config file:

| Variable | Meaning |
|---|---|
| `PLATFORM_BASE_URL` | Backend base URL |
| `PLATFORM_TOKEN` | Bearer token |
| `PLATFORM_PROJECT` | Default project ID |
| `PLATFORM_TIMEOUT` | Request timeout in seconds |
| `PLATFORM_JSON=1` | Force JSON output |

Command-line flags take precedence over everything:
`--base-url`, `--token`, `--project/-p`, `--timeout`, `--json`.

## Command overview

```
cli-anything-platform
├── status                     health + auth + project + asset counts
├── config                     show / path / set / unset
├── auth                       login / logout / me / setup / users / user-create
├── project                    list / create / use / current / overview / report / health
│   └── members                list / add / remove
├── requirement                list / get / create / import / upgrade / regenerate / generate-cases / ai-cases
├── testcase                   list / get / create / run / run-concurrent / run-platform
│   ├── review / generate-code
│   └── assertions             generate / apply / run
├── defect                     list / get / status / assign / triage / fix-suggestion / submit-external
├── plan                       list / create / run / schedule
├── pipeline                   list / create / get / report / brief / briefs
├── run
│   ├── perf                   list / create
│   ├── security               list / create / baseline / analyze
│   ├── chaos                  list / create
│   ├── fuzz                   list / create / cancel
│   ├── coverage               list / create / get / cancel
│   └── explore                plan / run / list / get
├── quality                    matrix / gate / risk / release / capability / effectiveness
│   ├── benchmark / trend / drift / standard-report
│   └── reproductions          list / seed / run
├── asset
│   ├── elements               list / crawl / crawl-job / crawl-cancel / page-object
│   │   ├── mobile             sync
│   │   └── generate-case
│   ├── testdata               list / generate / detail / cleanup
│   ├── discovery              list / scan / postman / generate-cases / contract
│   ├── knowledge              show / rebuild / search / versions
│   └── env                    check / provision / recipes / recipe-create / recipe-action
├── admin
│   ├── audit                  list
│   ├── maintenance            show / backup / prune
│   ├── scheduler              status / missed
│   ├── task-check             list / create / run / delete
│   └── gate-schedule / process-audit
├── api call <METHOD> <PATH>   any uncurated endpoint
└── repl                       interactive mode (default with no subcommand)
```

Every command accepts `--json` (before or after the subcommand).

## Examples

### Inspect a project

```bash
cli-anything-platform -p 2 project overview
cli-anything-platform -p 2 project report
cli-anything-platform -p 2 quality matrix
cli-anything-platform -p 2 quality gate --min-coverage 0.9
```

### Work with test assets

```bash
cli-anything-platform -p 2 requirement list --limit 10
cli-anything-platform -p 2 requirement get 6
cli-anything-platform -p 2 requirement create --title "支持导出歌单" --content "用户可导出 JSON"
cli-anything-platform -p 2 requirement import --file docs/requirements.md --title "v2 需求"
cli-anything-platform -p 2 testcase list --kind api --all
cli-anything-platform -p 2 testcase get 29
cli-anything-platform -p 2 testcase run 29 --base-url http://127.0.0.1:8840
```

### Defects

```bash
cli-anything-platform -p 2 defect list --status new --limit 10
cli-anything-platform defect get 1
cli-anything-platform defect assign 1 --assignee zimo
cli-anything-platform defect status 1 --status triaged --note "已确认"
cli-anything-platform defect triage 1
```

### Plans and pipelines

```bash
cli-anything-platform -p 2 plan list
cli-anything-platform -p 2 plan create --name " nightly " --case 29 --case 30
cli-anything-platform plan run 13 --base-url http://127.0.0.1:8840
cli-anything-platform plan schedule 13 --enable --type daily --time 02:00
cli-anything-platform -p 2 pipeline create --config @pipeline.json
cli-anything-platform pipeline report 8 --format md -o report.md
```

### Specialized runs

```bash
cli-anything-platform -p 2 run perf create --target-url http://127.0.0.1:8840/__health --vus 10
cli-anything-platform -p 2 run security create --engine gitleaks --target /path/to/code
cli-anything-platform -p 2 run chaos create --target-url http://127.0.0.1:8840/__health --toxic latency
cli-anything-platform -p 2 run fuzz create --base-url http://127.0.0.1:8840
cli-anything-platform -p 2 run coverage create --mode rule
cli-anything-platform -p 2 run explore plan --api-id 1 --strategy mixed
```

### Assets and operations

```bash
cli-anything-platform -p 2 asset elements list
cli-anything-platform -p 2 asset elements page-object --lang python -o pages.py
cli-anything-platform -p 2 asset knowledge search 同步
cli-anything-platform -p 2 asset env check
cli-anything-platform admin audit list --limit 20 --action defect.status_change
cli-anything-platform admin maintenance prune --days 30          # dry-run
cli-anything-platform admin maintenance prune --days 30 --confirm
cli-anything-platform admin scheduler status
```

### JSON and raw endpoints

```bash
cli-anything-platform -p 2 requirement list --limit 3 --json
cli-anything-platform -p 2 testcase list --json | jq '.testcases[].code'
cli-anything-platform api call GET /projects/2/traceability --json
cli-anything-platform api call POST /projects/2/plans/ --data '{"name":"smoke","testcase_ids":[29]}'
cli-anything-platform api call GET /pipeline-runs/8/report --query format=md -o report.md --raw
```

`--data` accepts inline JSON, `@file.json`, or `-` for stdin.

## REPL

```bash
cli-anything-platform
# or
cli-anything-platform repl
```

Inside the REPL, commands are identical to one-shot mode:

```
platform [project:2] ❯ status
platform [project:2] ❯ requirement list --limit 5
platform [project:2] ❯ help
platform [project:2] ❯ exit
```

The REPL persists command history at `~/.cli-anything-platform/history`.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | API or configuration error (message on stderr) |
| 2 | Click usage error (bad flag/argument) |

## Tests

```bash
cd agent-harness
pytest cli_anything/platform/tests/ -v
# Force the installed console script for subprocess tests:
CLI_ANYTHING_FORCE_INSTALLED=1 pytest cli_anything/platform/tests/ -v
```

- `test_core.py` uses a local fake HTTP server for request/response, config,
  output and CLI behavior.
- `test_full_e2e.py` runs read-only workflows against the real backend at
  `PLATFORM_BASE_URL` (default `http://127.0.0.1:8000`) and the installed
  `cli-anything-platform` command.

## Safety notes

- Commands that change state print the server's returned IDs/status. There is
  no hidden batch mode.
- `admin maintenance prune` is dry-run unless `--confirm` is passed.
- The CLI does not store plaintext tokens in logs. `config show` masks them.
- Use `--project` or `project use` to avoid acting on the wrong project.

## License

MIT
