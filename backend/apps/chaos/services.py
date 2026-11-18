"""容错域（调研结论落地）：按 Principles of Chaos 的四步环做小型故障演练——
稳态假设（直连基线）→ 经 Toxiproxy 注入网络层故障 → 观测（经代理再测）→ 清理恢复。
爆炸半径控制：目标必须命中项目白名单或本机/内网（与安全扫描同一规则）；代理只监听
127.0.0.1 的高位端口；无论成败 finally 必删代理与 toxic，不留残留。
Toxiproxy 守护未运行时若本机有二进制则由平台拉起（tools/toxiproxy/ 或 TOXIPROXY_BIN）。
"""
from __future__ import annotations
import os
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import requests as http_requests

from apps.projects.security_scan import host_allowed

DEFAULT_API = "http://127.0.0.1:8474"
LISTEN_BASE_PORT = 18600


def _tools_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "tools"


def find_toxiproxy_binary() -> str | None:
    if "TOXIPROXY_BIN" in os.environ:
        p = os.environ["TOXIPROXY_BIN"]
        return p if p and Path(p).exists() else None
    cand = _tools_dir() / "toxiproxy" / "toxiproxy-server"
    if cand.exists():
        return str(cand)
    return shutil.which("toxiproxy-server") or shutil.which("toxiproxy")


def api_base() -> str:
    return os.environ.get("TOXIPROXY_URL", DEFAULT_API).rstrip("/")


def _api_alive(base: str) -> bool:
    try:
        return http_requests.get(f"{base}/proxies", timeout=2).status_code == 200
    except Exception:
        return False


def ensure_server() -> tuple[str | None, str]:
    base = api_base()
    if _api_alive(base):
        return base, ""
    binary = find_toxiproxy_binary()
    if not binary:
        return None, ("未找到 Toxiproxy：从 GitHub Shopify/toxiproxy releases 下载 toxiproxy-server 放 "
                      "platform/tools/toxiproxy/，或设置 TOXIPROXY_BIN / TOXIPROXY_URL 指向已运行的守护")
    parsed = urlparse(base)
    host = parsed.hostname or "127.0.0.1"
    port = str(parsed.port or 8474)
    log_path = Path(__file__).resolve().parents[3] / ".toxiproxy.log"
    try:
        with open(log_path, "ab") as log:
            subprocess.Popen([binary, "-host", host, "-port", port],
                             stdout=log, stderr=log, start_new_session=True)
    except Exception as exc:
        return None, f"Toxiproxy 启动失败：{exc}"
    for _ in range(20):
        if _api_alive(base):
            return base, ""
        time.sleep(0.5)
    return None, "Toxiproxy 已拉起但 10 秒内 API 未就绪，见 .toxiproxy.log"


def _measure(url: str, timeout_s: float = 20.0) -> dict:
    started = time.time()
    try:
        resp = http_requests.get(url, timeout=timeout_s)
        _ = resp.content
        return {"ms": round((time.time() - started) * 1000, 1), "status": resp.status_code, "error": ""}
    except Exception as exc:
        return {"ms": round((time.time() - started) * 1000, 1), "status": None,
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def _toxic_payload(toxic_type: str, params: dict) -> dict:
    if toxic_type == "latency":
        attrs = {"latency": int(params.get("latency_ms", 500)), "jitter": int(params.get("jitter_ms", 0))}
    elif toxic_type == "bandwidth":
        attrs = {"rate": int(params.get("rate_kbps", 64))}
    elif toxic_type == "timeout":
        attrs = {"timeout": int(params.get("timeout_ms", 0))}
    elif toxic_type == "slicer":
        attrs = {"average_size": int(params.get("average_size", 512)),
                 "size_variation": int(params.get("size_variation", 256)),
                 "delay": int(params.get("delay_ms", 50))}
    else:
        raise ValueError(f"未知 toxic 类型：{toxic_type}")
    return {"type": toxic_type, "stream": "downstream", "toxicity": 1.0, "attributes": attrs}


def run_chaos(project, *, name: str, target_url: str, toxic_type: str,
              params: dict | None = None, expectation: dict | None = None, user=None):
    from .models import ChaosRun
    params = params or {}
    expectation = expectation or {"mode": "completes"}
    run = ChaosRun.objects.create(project=project, name=name or "故障演练", target_url=target_url,
                                  toxic_type=toxic_type, params=params, expectation=expectation,
                                  status="running", created_by=user)
    if not host_allowed(project, target_url):
        run.status = "skipped"
        run.note = "目标不在授权白名单内：故障注入只允许项目 allowed_hosts 中的域名或本机/内网测试地址"
        run.save()
        return run
    base, err = ensure_server()
    if not base:
        run.status = "skipped"
        run.note = err
        run.save()
        return run
    parsed = urlparse(target_url)
    upstream_host = parsed.hostname or ""
    upstream_port = parsed.port or (443 if parsed.scheme == "https" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    proxy_name = f"chaos-{run.id}-{int(time.time()) % 100000}"
    listen_port = None
    created = False
    try:
        baseline = _measure(target_url)
        run.observed = {"baseline_ms": baseline["ms"], "baseline_status": baseline["status"],
                        "baseline_error": baseline["error"]}
        for offset in range(20):
            candidate = LISTEN_BASE_PORT + ((run.id * 7 + offset) % 20)
            resp = http_requests.post(f"{base}/proxies", json={
                "name": proxy_name, "listen": f"127.0.0.1:{candidate}",
                "upstream": f"{upstream_host}:{upstream_port}"}, timeout=5)
            if resp.status_code in (201, 200):
                listen_port = candidate
                created = True
                break
        if not created:
            run.status = "error"
            run.note = "Toxiproxy 创建代理失败（监听端口段被占用或服务异常）"
            run.save()
            return run
        tox = http_requests.post(f"{base}/proxies/{proxy_name}/toxics",
                                 json=_toxic_payload(toxic_type, params), timeout=5)
        if tox.status_code not in (200, 201):
            run.status = "error"
            run.note = f"Toxiproxy 添加 toxic 失败（{tox.status_code}）：{tox.text[:300]}"
            return run
        fault_url = f"{parsed.scheme}://127.0.0.1:{listen_port}{path}"
        fault = _measure(fault_url)
        run.observed.update({"fault_ms": fault["ms"], "fault_status": fault["status"],
                             "fault_error": fault["error"], "listen_port": listen_port})
        mode = expectation.get("mode", "completes")
        max_ms = expectation.get("max_ms")
        if mode == "fails_fast":
            ok = bool(fault["error"]) and (max_ms is None or fault["ms"] <= float(max_ms))
            run.status = "passed" if ok else "failed"
            run.note = ("故障下请求如期快速失败" if ok else
                        "故障下请求未在预期时间内失败（可能挂死或意外成功），不符合快速失败预期")
        else:  # completes
            ok = not fault["error"] and fault["status"] is not None
            if ok and max_ms is not None:
                ok = fault["ms"] <= float(max_ms)
            run.status = "passed" if ok else "failed"
            run.note = ("故障注入后请求仍完成" + (f"，耗时 {fault['ms']}ms 在上限 {max_ms}ms 内" if max_ms else "")
                        if ok else f"故障注入后请求未按预期完成：{fault['error'] or fault['status']}")
        return run
    finally:
        if created:
            try:
                http_requests.delete(f"{base}/proxies/{proxy_name}", timeout=5)
                run.observed["cleaned"] = True
            except Exception:
                run.observed["cleaned"] = False
            run.save()


def serialize(run) -> dict:
    return {
        "id": run.id, "name": run.name, "target_url": run.target_url,
        "toxic_type": run.toxic_type, "params": run.params, "expectation": run.expectation,
        "status": run.status, "observed": run.observed, "note": run.note,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
