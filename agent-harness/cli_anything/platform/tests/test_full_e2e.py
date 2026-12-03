"""End-to-end tests against the real platform backend.

These tests are read-only: they list and inspect real data but never mutate it.
Mutation paths are covered against a fake server in ``test_core.py`` so the
local platform database is not polluted.

The backend must be running. If it is not, these tests fail (no silent skip) —
that is the CLI-Anything rule for a missing real backend.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[3]
BASE_URL = os.environ.get("PLATFORM_BASE_URL", "http://127.0.0.1:8000").rstrip("/")


def _resolve_cli(name: str = "cli-anything-platform") -> list[str]:
    force = os.environ.get("CLI_ANYTHING_FORCE_INSTALLED", "").strip() == "1"
    path = shutil.which(name)
    if path:
        return [path]
    if force:
        raise RuntimeError(f"{name} not found in PATH. Install with: pip install -e .")
    return [sys.executable, "-m", "cli_anything.platform"]


CLI = _resolve_cli()


def _env(tmp_config: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["PLATFORM_BASE_URL"] = BASE_URL
    env["CLI_ANYTHING_PLATFORM_CONFIG"] = str(tmp_config)
    env["PYTHONPATH"] = str(HARNESS_ROOT)
    return env


def _run(args: list[str], tmp_config: Path, *, timeout: int = 90) -> subprocess.CompletedProcess:
    return subprocess.run(
        CLI + args,
        cwd=str(HARNESS_ROOT),
        env=_env(tmp_config),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _json(args: list[str], tmp_config: Path) -> dict:
    result = _run(args, tmp_config)
    if result.returncode != 0:
        raise AssertionError(
            f"command failed ({result.returncode}): {' '.join(args)}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    try:
        return json.loads(result.stdout)
    except ValueError as exc:
        raise AssertionError(f"stdout is not JSON:\n{result.stdout}") from exc


@pytest.fixture(scope="session", autouse=True)
def backend_available() -> None:
    try:
        with urllib.request.urlopen(BASE_URL + "/api/health/", timeout=5) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, ValueError, TimeoutError) as exc:
        pytest.fail(
            f"platform backend is not reachable at {BASE_URL} ({exc}). "
            "Start it with: sh start-dev.sh"
        )
    if payload.get("status") != "ok":
        pytest.fail(f"platform backend unhealthy: {payload}")


@pytest.fixture(scope="session")
def tmp_config(tmp_path_factory) -> Path:
    return tmp_path_factory.mktemp("cfg") / "config.json"


@pytest.fixture(scope="session")
def project_id(tmp_config: Path) -> int:
    payload = _json(["project", "list", "--json"], tmp_config)
    projects = [p for p in payload.get("projects", []) if p.get("id")]
    if not projects:
        pytest.fail("the backend returned no projects; create one with project create")
    # Prefer the demo project used by the local SQLite copy, then the first one.
    preferred = next((p for p in projects if p["id"] == 2), projects[0])
    return int(preferred["id"])


# ---------------------------------------------------------------------------
# basic surface
# ---------------------------------------------------------------------------


def test_status_reports_healthy_backend(tmp_config):
    payload = _json(["status", "--json"], tmp_config)
    assert payload["health"]["status"] == "ok"
    assert payload["base_url"] == BASE_URL
    assert payload["project_count"] >= 1


def test_auth_me_shape(tmp_config):
    payload = _json(["auth", "me", "--json"], tmp_config)
    assert "auth_required" in payload
    assert "setup_needed" in payload


def test_project_list_shape(tmp_config):
    payload = _json(["project", "list", "--json"], tmp_config)
    projects = payload["projects"]
    assert projects
    first = projects[0]
    for key in ("id", "name", "key", "role", "can_write"):
        assert key in first


def test_requirements_list(project_id: int, tmp_config):
    payload = _json(
        ["-p", str(project_id), "requirement", "list", "--limit", "5", "--json"], tmp_config
    )
    assert payload["total"] >= 0
    for row in payload["requirements"]:
        assert row["id"] and row["code"]


def test_testcases_list(project_id: int, tmp_config):
    payload = _json(
        ["-p", str(project_id), "testcase", "list", "--limit", "5", "--json"], tmp_config
    )
    assert isinstance(payload["testcases"], list)
    for row in payload["testcases"]:
        assert row["id"] and row["code"] and row["status"]


def test_defects_list(project_id: int, tmp_config):
    payload = _json(
        ["-p", str(project_id), "defect", "list", "--limit", "5", "--json"], tmp_config
    )
    assert isinstance(payload["defects"], list)
    for row in payload["defects"]:
        assert row["id"] and row["code"]


def test_requirement_detail(project_id: int, tmp_config):
    listing = _json(
        ["-p", str(project_id), "requirement", "list", "--limit", "1", "--json"], tmp_config
    )
    if not listing["requirements"]:
        pytest.skip("project has no requirements")
    requirement_id = listing["requirements"][0]["id"]
    payload = _json(["requirement", "get", str(requirement_id), "--json"], tmp_config)
    assert payload["id"] == requirement_id
    assert payload["code"]


def test_testcase_detail(project_id: int, tmp_config):
    listing = _json(
        ["-p", str(project_id), "testcase", "list", "--limit", "1", "--json"], tmp_config
    )
    if not listing["testcases"]:
        pytest.skip("project has no testcases")
    testcase_id = listing["testcases"][0]["id"]
    payload = _json(["testcase", "get", str(testcase_id), "--json"], tmp_config)
    assert payload["id"] == testcase_id
    assert payload["code"]


def test_defect_detail(project_id: int, tmp_config):
    listing = _json(
        ["-p", str(project_id), "defect", "list", "--limit", "1", "--json"], tmp_config
    )
    if not listing["defects"]:
        pytest.skip("project has no defects")
    defect_id = listing["defects"][0]["id"]
    payload = _json(["defect", "get", str(defect_id), "--json"], tmp_config)
    assert payload["id"] == defect_id
    assert payload["severity"]


def test_project_report(project_id: int, tmp_config):
    payload = _json(["-p", str(project_id), "project", "report", "--json"], tmp_config)
    assert "counts" in payload
    assert "coverage" in payload
    assert payload["counts"]["requirements"] >= 0


def test_quality_gate(project_id: int, tmp_config):
    payload = _json(["-p", str(project_id), "quality", "gate", "--json"], tmp_config)
    assert isinstance(payload["passed"], bool)
    assert isinstance(payload["blockers"], list)


def test_traceability_matrix(project_id: int, tmp_config):
    payload = _json(["-p", str(project_id), "quality", "matrix", "--json"], tmp_config)
    assert isinstance(payload["rows"], list)


def test_raw_api_normalizes_path(tmp_config):
    payload = _json(["api", "call", "GET", "/health/", "--json"], tmp_config)
    assert payload["status"] == "ok"


# ---------------------------------------------------------------------------
# realistic workflows
# ---------------------------------------------------------------------------


def test_workflow_requirement_to_execution(project_id: int, tmp_config):
    matrix = _json(["-p", str(project_id), "quality", "matrix", "--json"], tmp_config)
    cases = _json(
        ["-p", str(project_id), "testcase", "list", "--kind", "api", "--limit", "10", "--json"],
        tmp_config,
    )
    for row in matrix["rows"]:
        assert row["testcase_count"] >= 0
        assert row["requirement"]["code"].startswith("REQ-")
    for row in cases["testcases"]:
        assert row["kind"] == "api"


def test_workflow_release_gate(project_id: int, tmp_config):
    report = _json(["-p", str(project_id), "project", "report", "--json"], tmp_config)
    gate = _json(["-p", str(project_id), "quality", "gate", "--json"], tmp_config)
    risk = _json(
        ["-p", str(project_id), "quality", "risk", "--limit", "5", "--json"], tmp_config
    )
    assert report["counts"]["testcases"] >= 0
    assert isinstance(gate["passed"], bool)
    assert isinstance(risk["rows"], list)
    for row in risk["rows"]:
        assert "score" in row


def test_workflow_pipeline(project_id: int, tmp_config):
    listing = _json(["-p", str(project_id), "pipeline", "list", "--json"], tmp_config)
    runs = listing["runs"]
    if not runs:
        pytest.skip("project has no pipeline runs")
    run_id = runs[0]["id"]
    detail = _json(["pipeline", "get", str(run_id), "--json"], tmp_config)
    assert detail["id"] == run_id
    assert isinstance(detail.get("stages"), list)

    output = Path(tmp_config).parent / "pipeline-report.md"
    result = _run(
        ["pipeline", "report", str(run_id), "--format", "md", "-o", str(output)],
        tmp_config,
    )
    assert result.returncode == 0, result.stderr
    assert output.exists() and output.stat().st_size > 0
    text = output.read_text(encoding="utf-8", errors="replace")
    assert text.lstrip().startswith("#") or "<html" in text[:500].lower()


def test_workflow_assets(project_id: int, tmp_config):
    elements = _json(["-p", str(project_id), "asset", "elements", "list", "--json"], tmp_config)
    knowledge = _json(["-p", str(project_id), "asset", "knowledge", "show", "--json"], tmp_config)
    env = _json(["-p", str(project_id), "asset", "env", "check", "--json"], tmp_config)
    assert isinstance(elements.get("pages"), list)
    assert isinstance(knowledge.get("stats", {}), dict)
    assert isinstance(env.get("checks"), list)
    for check in env["checks"]:
        assert isinstance(check.get("ok"), bool)


# ---------------------------------------------------------------------------
# installed command + REPL surface
# ---------------------------------------------------------------------------


def test_installed_cli_version(tmp_config):
    result = _run(["--version"], tmp_config)
    assert result.returncode == 0
    assert "1.0.0" in result.stdout


def test_installed_cli_project_list(tmp_config):
    payload = _json(["project", "list", "--json"], tmp_config)
    assert payload["projects"]


def test_repl_help(tmp_config):
    result = _run(["repl", "--help"], tmp_config)
    assert result.returncode == 0
    assert "REPL" in result.stdout or "交互式" in result.stdout
