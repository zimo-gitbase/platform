"""探索式/生成式测试：参数变异 + 边界/非法值 + pairwise 组合，自动跑真实接口。

目标：不靠人写用例，也能主动撞出校验缺失、5xx、超时与异常响应。
- 规划：从接口契约（request_params/response_fields）派生变异场景；
- 执行：requests 并发跑场景，记录状态码/耗时/响应片段；
- 判定：5xx/连接错误 = 崩溃（建 BUG 候选）；非法输入返回 2xx = 校验缺口（可疑）；
  其余只记录，不自动判产品缺陷。
- 安全：只允许项目白名单/本机/内网目标；场景数硬上限；无 base_url 不执行。
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin

import requests

from apps.projects.combos import pairwise

MAX_SCENARIOS = 120
MAX_WORKERS = 4
DEFAULT_TIMEOUT = 10

SPECIAL_STRINGS = ["", " ", "中文🎉", "' OR 1=1 --", "<script>alert(1)</script>", "A" * 300, "\x00"]


def _family(kind: str) -> str:
    kind = str(kind or "").lower()
    if any(k in kind for k in ("int", "number", "float", "double", "decimal", "long")):
        return "number"
    if "bool" in kind:
        return "bool"
    if any(k in kind for k in ("array", "list")):
        return "array"
    if any(k in kind for k in ("object", "map", "dict")):
        return "object"
    return "text"


def mutations(field_type: str, *, name: str = "") -> list[tuple[str, object]]:
    fam = _family(field_type)
    low = str(name).lower()
    if fam == "number":
        vals = [("边界0", 0), ("负数", -1), ("超大", 2147483648), ("小数", 1.5),
                ("错类型", "abc"), ("空值", None)]
    elif fam == "bool":
        vals = [("错类型", "yes"), ("数字", 2), ("空值", None)]
    elif fam == "array":
        vals = [("空数组", []), ("错类型", "notarray"), ("空值", None)]
    elif fam == "object":
        vals = [("空对象", {}), ("错类型", "notobject"), ("空值", None)]
    else:
        vals = [("空串", ""), ("超长", "A" * 300), ("特殊字符", "' OR 1=1 --"),
                ("脚本", "<script>alert(1)</script>"), ("空白", " "), ("空值", None)]
        if any(k in low for k in ("email", "mail")):
            vals.append(("非法邮箱", "not-an-email"))
        if any(k in low for k in ("phone", "mobile", "tel")):
            vals.append(("非法手机号", "12345"))
        if any(k in low for k in ("url", "link")):
            vals.append(("非法URL", "javascript:alert(1)"))
    return vals


def _params(api) -> tuple[list[dict], dict, list[str], bool]:
    spec = api.request_params or {}
    params = [p for p in (spec.get("parameters") or []) if isinstance(p, dict) and p.get("name")]
    body = spec.get("body") or {}
    props = body.get("properties") or {}
    if not isinstance(props, dict):
        props = {}
    required = [str(x) for x in (body.get("required") or []) if x]
    return params, props, required, bool(body.get("body_required") or body.get("required"))


def _param_value(param: dict):
    example = param.get("example")
    if example not in (None, ""):
        return example
    return {"integer": 1, "number": 1.0, "boolean": True, "array": [], "object": {}}.get(
        str(param.get("type") or "").lower(), "test")


def _fill_path(path: str, params: list[dict]) -> tuple[str, list[str]]:
    import re
    names = re.findall(r"\{([^}]+)\}", path or "")
    values = {str(p.get("name")): _param_value(p) for p in params if str(p.get("in")) == "path"}
    filled = []
    for name in names:
        if name in values:
            path = path.replace("{" + name + "}", str(values[name]))
            filled.append(name)
        else:
            path = path.replace("{" + name + "}", "1")
            filled.append(name + "(默认1)")
    return path, filled


def _base_payload(params: list[dict], props: dict) -> tuple[dict, dict]:
    query = {str(p.get("name")): _param_value(p) for p in params
             if str(p.get("in") or "query").lower() in ("query", "path")}
    body = {k: v for k, v in props.items()}
    return query, body


def plan_for_api(api, *, strategy: str = "mixed", max_cases: int = 40) -> dict:
    max_cases = max(1, min(int(max_cases or 40), MAX_SCENARIOS))
    params, props, required, body_required = _params(api)
    query, body = _base_payload(params, props)
    path, filled = _fill_path(api.path or "/", params)
    scenarios: list[dict] = []
    seen = set()

    def add(scn: dict):
        key = json.dumps({k: scn.get(k) for k in ("query", "body")}, sort_keys=True, default=str)
        if key in seen:
            return
        seen.add(key)
        scenarios.append(scn)

    add({"name": "基线（合法请求）", "method": api.method, "path": path,
         "query": dict(query), "body": dict(body), "kind": "valid", "invalid": False})

    for p in params:
        pname = str(p.get("name"))
        where = "query" if str(p.get("in") or "query") in ("query", "path") else "body"
        if strategy in ("mixed", "boundary"):
            for label, value in mutations(p.get("type"), name=pname):
                q, b = dict(query), dict(body)
                if where == "query":
                    q[pname] = value
                else:
                    b[pname] = value
                add({"name": f"{pname} {label}", "method": api.method, "path": path,
                     "query": q, "body": b, "kind": "mutate", "invalid": True,
                     "field": pname, "mutation": label})
        if p.get("required") and strategy in ("mixed", "missing"):
            q, b = dict(query), dict(body)
            q.pop(pname, None)
            b.pop(pname, None)
            add({"name": f"{pname} 缺失（必填）", "method": api.method, "path": path,
                 "query": q, "body": b, "kind": "missing", "invalid": True, "field": pname})

    for fname in list(props.keys()):
        ftype = str(props.get(fname) or "")
        if strategy in ("mixed", "boundary"):
            for label, value in mutations(ftype, name=fname)[:4]:
                q, b = dict(query), dict(body)
                b[fname] = value
                add({"name": f"body.{fname} {label}", "method": api.method, "path": path,
                     "query": q, "body": b, "kind": "mutate", "invalid": True,
                     "field": fname, "mutation": label})
        if fname in required and strategy in ("mixed", "missing"):
            q, b = dict(query), dict(body)
            b.pop(fname, None)
            add({"name": f"body.{fname} 缺失（必填）", "method": api.method, "path": path,
                 "query": q, "body": b, "kind": "missing", "invalid": True, "field": fname})

    # pairwise：只挑前 4 个字段，避免爆炸
    if strategy in ("mixed", "pairwise"):
        factors = []
        for p in params[:2]:
            pname = str(p.get("name"))
            factors.append({"name": "q:" + pname,
                            "values": [_param_value(p)] + [v for _, v in mutations(p.get("type"))[:2]]})
        for fname in list(props.keys())[:2]:
            factors.append({"name": "b:" + fname,
                            "values": [props[fname]] + [v for _, v in mutations(props[fname])[:2]]})
        if len(factors) >= 2:
            for idx, row in enumerate(pairwise(factors, limit=20)):
                q, b = dict(query), dict(body)
                for key, value in row.items():
                    if key.startswith("q:"):
                        q[key[2:]] = value
                    else:
                        b[key[2:]] = value
                add({"name": f"pairwise#{idx + 1}", "method": api.method, "path": path,
                     "query": q, "body": b, "kind": "pairwise", "invalid": True})

    scenarios = scenarios[:max_cases]
    return {"api": f"{api.method} {api.path}", "api_id": api.id, "path": path,
            "path_filled": filled, "strategy": strategy, "scenarios": scenarios,
            "count": len(scenarios),
            "note": ("路径参数已用契约示例/默认值填充；真实环境请确认资源存在"
                     if filled else "")}


def plan_for_case(case, *, strategy: str = "mixed", max_cases: int = 40) -> dict:
    version = case.versions.filter(version_no=case.current_version).first()
    data = (version.test_data or {}) if version else {}
    request = data.get("request") or {}
    method = str(request.get("method") or "GET").upper()
    path = str(request.get("path") or "")
    if not path:
        raise ValueError("该用例没有 request 配置（method/path），无法做探索式测试；"
                         "可改用接口发现里的接口作为目标")
    props = request.get("body") or {}
    query = request.get("query") or {}
    base = {"name": "基线（用例请求）", "method": method, "path": path, "query": dict(query),
            "body": dict(props) if isinstance(props, dict) else {}, "kind": "valid", "invalid": False}
    scenarios = [base]
    if isinstance(props, dict):
        for fname, ftype in list(props.items())[:6]:
            for label, value in mutations(ftype, name=fname)[:3]:
                body = dict(props)
                body[fname] = value
                scenarios.append({"name": f"body.{fname} {label}", "method": method, "path": path,
                                  "query": dict(query), "body": body, "kind": "mutate",
                                  "invalid": True, "field": fname, "mutation": label})
    return {"api": f"用例 {case.code}", "api_id": 0, "path": path, "path_filled": [],
            "strategy": strategy, "scenarios": scenarios[:max_cases], "count": min(len(scenarios), max_cases),
            "note": ""}


def _one(base_url: str, scn: dict, timeout: float) -> dict:
    url = base_url.rstrip("/") + "/" + str(scn.get("path") or "").lstrip("/")
    started = time.time()
    result = {"name": scn.get("name"), "kind": scn.get("kind"), "invalid": scn.get("invalid"),
              "method": scn.get("method"), "path": scn.get("path"),
              "url": url, "field": scn.get("field", ""), "mutation": scn.get("mutation", "")}
    try:
        resp = requests.request(str(scn.get("method") or "GET").upper(), url,
                                params=scn.get("query") or None,
                                json=scn.get("body") if scn.get("body") not in (None, {}) else None,
                                timeout=timeout)
        elapsed = int((time.time() - started) * 1000)
        body = (resp.text or "")[:400]
        result.update({"status": resp.status_code, "elapsed_ms": elapsed, "sample": body})
        if resp.status_code >= 500:
            result["class"] = "crash"
        elif scn.get("invalid") and 200 <= resp.status_code < 300:
            result["class"] = "accepted"
        elif resp.status_code in (401, 403):
            result["class"] = "unauthorized"
        elif 400 <= resp.status_code < 500:
            result["class"] = "rejected"
        else:
            result["class"] = "ok"
    except requests.Timeout:
        result.update({"status": 0, "elapsed_ms": int((time.time() - started) * 1000),
                       "class": "timeout", "sample": f"超时 {timeout}s"})
    except requests.RequestException as exc:
        result.update({"status": 0, "elapsed_ms": int((time.time() - started) * 1000),
                       "class": "error", "sample": str(exc)[:300]})
    return result


def execute_plan(project, base_url: str, scenarios: list[dict], *, user=None,
                 timeout: float = DEFAULT_TIMEOUT) -> dict:
    from apps.projects.security_scan import host_allowed
    if not host_allowed(project, base_url):
        return {"allowed": False, "error": "目标不在授权白名单内：请先在项目 allowed_hosts 中加入该域名，"
                                           "或使用本机/内网测试地址"}
    if not scenarios:
        return {"allowed": True, "error": "没有可执行场景"}
    started = time.time()
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(lambda s: _one(base_url, s, timeout), scenarios))
    counts: dict[str, int] = {}
    for r in results:
        counts[r.get("class", "unknown")] = counts.get(r.get("class", "unknown"), 0) + 1
    findings = []
    for r in results:
        if r.get("class") == "crash":
            findings.append({"type": "crash", "name": r["name"], "status": r["status"],
                             "url": r["url"], "sample": r.get("sample", "")[:200]})
        elif r.get("class") == "accepted":
            findings.append({"type": "accepted_invalid", "name": r["name"], "status": r["status"],
                             "url": r["url"], "sample": r.get("sample", "")[:200]})
        elif r.get("class") in ("timeout", "error"):
            findings.append({"type": r["class"], "name": r["name"], "status": r["status"],
                             "url": r["url"], "sample": r.get("sample", "")[:200]})
    return {"allowed": True, "total": len(results),
            "counts": counts, "findings": findings,
            "results": results,
            "duration_ms": int((time.time() - started) * 1000)}


def create_crash_defects(project, findings: list[dict], user=None) -> list[dict]:
    from apps.defects.models import Defect, DefectVersion
    from apps.defects.services import _next_code
    created = []
    for f in findings:
        if f.get("type") not in ("crash", "timeout", "error"):
            continue
        title = f"[探索式] {f.get('name')} · {f.get('status')} {f.get('url', '')[:120]}"[:300]
        existing = Defect.objects.filter(project=project, title=title).exclude(
            status__in=["closed", "verified"]).first()
        if existing is not None:
            created.append({"code": existing.code, "created": False})
            continue
        defect = Defect.objects.create(project=project, code=_next_code(project), title=title,
                                       severity="major", reporter=user, current_version=1)
        DefectVersion.objects.create(defect=defect, version_no=1, status_snapshot="new",
                                     description=(f.get("sample") or "")[:1500],
                                     reproduce_steps=[f"发起请求：{f.get('url')}",
                                                      "观察响应：5xx/超时/连接错误"],
                                     created_by=user)
        created.append({"code": defect.code, "created": True})
    return created
