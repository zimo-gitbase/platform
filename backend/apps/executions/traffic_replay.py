import concurrent.futures
import json
import logging
import re
import time
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)

_SENSITIVE_KEYS = re.compile(
    r"(password|passwd|secret|token|authorization|cookie|api_key|apikey|id_card|mobile|phone)",
    re.IGNORECASE,
)


def sanitize_data(obj: Any) -> Any:
    """递归脱敏字典/列表中的敏感字段，保留数据结构。"""
    if isinstance(obj, dict):
        result = {}
        for k, v in obj.items():
            if _SENSITIVE_KEYS.search(str(k)):
                result[k] = "***REDACTED***"
            else:
                result[k] = sanitize_data(v)
        return result
    if isinstance(obj, list):
        return [sanitize_data(item) for item in obj]
    return obj


def parse_har_traffic(har_data: dict[str, Any]) -> list[dict[str, Any]]:
    """从 HAR (HTTP Archive) 格式中提取标准化的 HTTP 流量记录并自动脱敏。"""
    entries = har_data.get("log", {}).get("entries", []) if isinstance(har_data, dict) else []
    records: list[dict[str, Any]] = []
    for entry in entries:
        req = entry.get("request", {})
        resp = entry.get("response", {})
        url = req.get("url", "")
        method = (req.get("method") or "GET").upper()
        headers = {h["name"]: h["value"] for h in req.get("headers", []) if "name" in h and "value" in h}
        post_text = (req.get("postData") or {}).get("text", "")
        try:
            body = json.loads(post_text) if post_text else None
        except Exception:
            body = post_text or None
        records.append({
            "method": method,
            "url": url,
            "headers": sanitize_data(headers),
            "body": sanitize_data(body),
            "expected_status": int(resp.get("status") or 200),
        })
    return records


def traffic_to_testcase_payload(record: dict[str, Any], project_id: int) -> dict[str, Any]:
    """将单条脱敏后的真实流量转化为平台标准回归用例结构。"""
    method = record.get("method", "GET")
    url = record.get("url", "/")
    expected_status = int(record.get("expected_status") or 200)
    return {
        "project_id": project_id,
        "title": f"[流量回放] {method} {url[:80]}",
        "tags": ["traffic_replay", "regression", f"method:{method.lower()}"],
        "test_data": {
            "request": {
                "method": method,
                "url": url,
                "headers": record.get("headers") or {},
                "body": record.get("body"),
            },
            "assertions": [
                {"type": "status_code", "expected": expected_status},
            ],
        },
    }


def _replay_one(
    idx: int,
    rec: dict[str, Any],
    base: str,
    override_headers: dict[str, str] | None,
    timeout: int,
) -> dict[str, Any]:
    method = rec.get("method", "GET")
    raw_url = rec.get("url", "/")
    path = raw_url if raw_url.startswith("/") else "/" + raw_url.split("/", 3)[-1] if "://" in raw_url else f"/{raw_url}"
    target_url = f"{base}{path}"
    headers = {**(rec.get("headers") or {}), **(override_headers or {})}
    headers.pop("Content-Length", None)
    headers.pop("Host", None)

    body = rec.get("body")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if isinstance(body, (dict, list)) else (str(body).encode("utf-8") if body else None)
    if data is not None and "Content-Type" not in headers:
        headers["Content-Type"] = "application/json; charset=utf-8"

    t0 = time.monotonic()
    actual_status = 0
    error_msg = ""
    try:
        req = urllib.request.Request(target_url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            actual_status = resp.status
    except urllib.error.HTTPError as exc:
        actual_status = exc.code
    except Exception as exc:
        error_msg = str(exc)
    latency_ms = round((time.monotonic() - t0) * 1000, 1)

    expected_status = int(rec.get("expected_status") or 200)
    ok = (actual_status == expected_status) and not error_msg
    return {
        "index": idx,
        "method": method,
        "url": target_url,
        "expected_status": expected_status,
        "actual_status": actual_status,
        "latency_ms": latency_ms,
        "ok": ok,
        "error": error_msg,
    }


def replay_traffic(
    records: list[dict[str, Any]],
    target_base_url: str,
    override_headers: dict[str, str] | None = None,
    timeout: int = 10,
    concurrency: int = 10,
) -> dict[str, Any]:
    """
    Shadow Testing 并发流量回放：使用线程池并发向目标环境重放录制流量并比对状态码。
    """
    base = target_base_url.rstrip("/")
    if not records:
        return {"total": 0, "passed": 0, "failed": 0, "results": []}

    workers = max(1, min(concurrency, len(records)))
    results: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_replay_one, idx, rec, base, override_headers, timeout)
            for idx, rec in enumerate(records)
        ]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    results.sort(key=lambda r: r["index"])
    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    return {"total": len(records), "passed": passed, "failed": failed, "results": results}
