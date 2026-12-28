# Automated Testing Platform

**Give it your code, UI, requirements and environment — it runs the whole
testing loop by itself: parse → discover → generate → execute → defects
→ report.**

An open-source, full-stack platform that turns requirements into executable
tests, runs them, files the bugs it finds, and tells you whether the build is
shippable. Built by a solo developer (ex-software-tester) as a working tool
for real projects, not a demo.

## What it does

- **Requirements → test cases → bugs, fully traceable.** Import Word / PDF /
  text requirements; the platform splits them into items, and every requirement,
  test case, bug and generated script is versioned. Change a requirement and it
  runs impact analysis and regenerates the affected cases.
- **Discovers the app on its own.** Point it at a running web app: a crawler
  walks the UI, captures a UI map, API traffic and auth state, and proposes test
  coverage — including authenticated flows behind a login.
- **Generates tests from 17 sources.** PRD, UI map, API spec (OpenAPI / GraphQL
  / Postman), HAR traffic, DB schema, source code, Git history, CI results,
  Docker logs, security scans, performance baselines, and more — as
  human-readable, editable Python.
- **Executes UI / API / performance / security / mobile.** Playwright runner
  with parallel shards, self-healing selectors, visual diffs, Appium for
  Android/iOS, plus k6, Lighthouse, OWASP ZAP, Semgrep, Gitleaks and more.
- **Files and tracks defects.** Failures become de-duplicated bugs with steps,
  screenshots, request/response and severity; regression picks only the tests
  affected by a change, and a quality gate gives a ship / no-ship verdict.
- **Works offline, LLM optional.** Rule-based generation always works; a local
  LLM (via a proxy) can improve coverage but is never required.

## Architecture

```
Frontend (Vue 3) ── API ── Backend (Django REST, MySQL)
                              │
                    Runner (TypeScript, Playwright)  ← executes UI/API/perf/security suites
                              │
                    ├── External engines: ZAP, Semgrep, OSV, Gitleaks, Nuclei, k6, Lighthouse, Toxiproxy
                    └── Local LLM via magpie proxy (optional, falls back to rules)
```

| Layer | Stack |
|---|---|
| Frontend | Vue 3, Element Plus, Pinia, Vue Router, Vite |
| Backend | Django REST Framework, MySQL, Redis, MinIO |
| Runner | TypeScript, Playwright, Appium |
| Security / quality | OWASP ZAP, Semgrep, OSV-Scanner, Gitleaks, Nuclei, Lighthouse |
| Performance | k6, Toxiproxy (chaos / latency) |
| AI (optional) | Local LLM via magpie proxy, rule-based fallback |

## Quickstart

```bash
# Production shape (MySQL + Redis + MinIO)
docker-compose up -d
# Development
cd backend && python manage.py runserver   # :8000
cd frontend && npm run dev                 # :5173
cd runner && npm run dev                   # :8931
```

See `docs/` for environment setup, Appium drivers, assertion generation,
exploratory testing, capability audit and production hardening.

## Status

Actively developed and used on real projects. The full feature checklist —
what is verified end-to-end, what is partial, and what is still planned — is
tracked in the repository. Contributions and issues are welcome.

中文详细手册见 [docs/internal-handbook.md](docs/internal-handbook.md)。
