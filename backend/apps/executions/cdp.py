import json
import os
import urllib.request
from typing import Any


def run_cdp_probe(url: str, throttle_preset: str = "none", timeout: int = 20) -> dict[str, Any]:
    """
    通过 runner (Playwright CDP) 对目标页面执行底层性能、JS 异常与弱网探测。
    """
    runner_url = (os.environ.get("EXECUTOR_TS_URL") or "http://127.0.0.1:8931").rstrip("/")
    payload = {"url": url, "throttlePreset": throttle_preset, "timeoutMs": timeout * 1000}
    try:
        req = urllib.request.Request(
            f"{runner_url}/cdp-probe",
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout + 5) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return {"ok": False, "url": url, "error": f"CDP 探测服务不可达 ({runner_url}): {exc}"}
