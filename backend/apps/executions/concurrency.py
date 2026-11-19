"""并发/幂等探测：对同一接口同时发 N 个请求，比较响应与状态。

不做断言式判定，只给出可解释信号：
- 状态码分布
- 响应体去重后的数量（写接口若出现多种结果，提示可能非幂等）
- 总耗时与最慢请求
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor


def _artifact_request(case) -> tuple[str, str, dict]:
    artifact = case.code_artifacts.first()
    if not artifact:
        return "", "", {}
    version = artifact.versions.order_by("-version_no").first()
    content = version.content if version else ""
    method, path = "GET", ""
    m = re.search(r"(?:requests|request)\.request\(\s*['\"](\w+)['\"]\s*,\s*f?['\"][^'\"]*?\{base_url\}([^'\"?]+)", content)
    if m:
        method, path = m.group(1).upper(), m.group(2)
    else:
        m = re.search(r"request\.fetch\(\s*BASE_URL\s*\+\s*['\"]([^'\"?]+)['\"]\s*,\s*\{\s*method:\s*['\"](\w+)['\"]", content)
        if m:
            method, path = m.group(2).upper(), m.group(1)
    return method, path, {}


def run_concurrent(case, base_url: str, n: int = 5, timeout: int = 20) -> dict:
    import requests
    method, path, _ = _artifact_request(case)
    if not path:
        raise ValueError("无法从用例代码里解析请求路径")
    url = base_url.rstrip("/") + path
    n = max(2, min(int(n or 5), 20))

    def call(i):
        started = time.time()
        try:
            resp = requests.request(method, url, timeout=timeout)
            body = resp.text or ""
            digest = hashlib.sha256(body.encode()).hexdigest()[:16]
            return {"i": i, "status": resp.status_code, "digest": digest,
                    "ms": int((time.time() - started) * 1000), "len": len(body)}
        except Exception as exc:
            return {"i": i, "status": 0, "digest": "", "error": str(exc)[:200],
                    "ms": int((time.time() - started) * 1000), "len": 0}

    with ThreadPoolExecutor(max_workers=n) as pool:
        results = list(pool.map(call, range(n)))

    statuses = sorted({r["status"] for r in results})
    digests = {r["digest"] for r in results if r["digest"]}
    write_like = method in ("POST", "PUT", "PATCH", "DELETE")
    signals = []
    if 0 in statuses:
        signals.append("存在连接失败/超时")
    if len(statuses) > 1:
        signals.append(f"并发下状态码不一致：{statuses}")
    if write_like and len(digests) > 1:
        signals.append("写接口并发响应不一致，疑似非幂等或存在竞态")
    if any(r.get("error") for r in results):
        signals.append("部分请求异常，见 results")
    return {"method": method, "path": path, "url": url, "n": n,
            "statuses": statuses, "distinct_bodies": len(digests),
            "max_ms": max(r["ms"] for r in results),
            "avg_ms": sum(r["ms"] for r in results) // len(results),
            "signals": signals, "results": results,
            "idempotent_hint": bool(write_like and len(digests) <= 1 and 0 not in statuses)}
