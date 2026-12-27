"""Exercise both reviewed TypeScript templates in the real Playwright Test CLI, locally."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from fixture import fixture

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
from apps.codegen.reviewed import render_check


def run():
    runner = ROOT / "runner"
    cli = runner / "node_modules/.bin/playwright"
    browser = os.getenv("CHROMIUM_PATH") or shutil.which("chromium")
    api = dict(path="/api/sessions/full", field="availability", status=200, expected="full")
    ui = dict(mode="ui", path="/", trigger='[data-slot="available"]', target="#state", status=200, expected="可预订")
    with tempfile.TemporaryDirectory(dir=runner, prefix="seat-review-") as temp:
        directory = Path(temp)
        config = {"testDir": ".", "workers": 1, "reporter":"json", "use": {"launchOptions":
                  {"executablePath": browser} if browser else {}}}
        (directory / "playwright.config.cjs").write_text("module.exports = " + json.dumps(config))
        for name, check in [("api", api), ("ui", ui)]:
            (directory / f"{name}.spec.ts").write_text(render_check(name, check, "ts"))
        runs = {}
        for fixed in (False, True):
            with fixture(fixed=fixed) as server:
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    result = subprocess.run([str(cli), "test"], cwd=temp, text=True, capture_output=True,
                                            timeout=90, env={**os.environ, "BASE_URL":f"http://127.0.0.1:{server.server_port}"})
                    report = json.loads(result.stdout)
                    statuses = {spec["title"]: spec["tests"][0]["results"][0]["status"]
                                for suite in report["suites"] for spec in suite["specs"]}
                    assert statuses == {"api":"passed" if fixed else "failed", "ui":"passed"}, statuses
                    assert result.returncode == (0 if fixed else 1)
                    if not fixed:
                        message = next(spec["tests"][0]["results"][0]["error"]["message"]
                                       for suite in report["suites"] for spec in suite["specs"] if spec["title"] == "api")
                        assert "full" in message and "open" in message
                    runs["fixed" if fixed else "faulty"] = statuses
                finally:
                    server.shutdown()
                    thread.join()
        print(json.dumps(runs, indent=2))


if __name__ == "__main__":
    run()
