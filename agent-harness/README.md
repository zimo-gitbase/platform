# platform agent-harness

CLI harness for the **platform** test platform, generated with the
[CLI-Anything](https://github.com/HKUDS/CLI-Anything) methodology.

```
agent-harness/
├── PLATFORM.md                         # codebase analysis, command architecture, gaps
├── setup.py                            # pip-installable package
├── cli_anything/                       # PEP 420 namespace package (no __init__.py here)
│   └── platform/
│       ├── platform_cli.py             # Click entry point + REPL
│       ├── commands/                   # one module per domain
│       ├── core/                       # config, HTTP client, output, project context
│       ├── utils/repl_skin.py          # unified CLI-Anything REPL skin
│       ├── skills/SKILL.md             # agent-facing skill
│       ├── README.md                   # full usage guide
│       └── tests/                      # unit + real-backend E2E + TEST.md
└── .venv/                              # local test environment (ignored)
```

## Quick start

```bash
cd agent-harness
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[repl]"

cli-anything-platform status
cli-anything-platform project list
cli-anything-platform project use 2
cli-anything-platform -p 2 requirement list --limit 5
cli-anything-platform repl
```

The backend must be running at `http://127.0.0.1:8000` (override with
`--base-url` or `PLATFORM_BASE_URL`).

Full command reference: [`cli_anything/platform/README.md`](cli_anything/platform/README.md).
Architecture and coverage: [`PLATFORM.md`](PLATFORM.md).
Test plan and results: [`cli_anything/platform/tests/TEST.md`](cli_anything/platform/tests/TEST.md).

## Verify

```bash
PATH="$PWD/.venv/bin:$PATH" CLI_ANYTHING_FORCE_INSTALLED=1 \
  .venv/bin/python -m pytest cli_anything/platform/tests/ -q
# 74 passed
```
