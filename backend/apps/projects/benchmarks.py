"""效果度量基准：归因准确率/误报率 + 历史 BUG 复现。

两个基准都只做度量，不制造结论：
- 归因基准：用人工标签（expected_category）和平台实际归一归因（ExecutionResult.attribution["category"]）
  算混淆矩阵口径的准确率/误报率/漏报率。标签不足时明确返回“样本不足”，不给 0 或假装有数。
- 复现基准：把历史 BUG 的复现步骤固化成 HTTP 步骤序列，逐条对真实服务发请求，
  状态码/JSON 路径全部命中才算 passed。跑失败只记 failed（可能是回归，也可能环境没起），
  不自动建新 BUG —— 避免复现基准变成缺陷灌水器。

安全边界与 security_scan / fuzz 一致：目标 host 必须命中项目 allowed_hosts 或本机/内网。
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from .security_scan import host_allowed

# 归因类别：与 executions.attribution 的取值对齐（product 为正类）
CATEGORIES = ("product", "data", "environment", "contract", "flaky")
PRODUCT = "product"
OTHER = "other"           # 机器给出 unknown/device 等非约定类别，算错但不能算“判 product”
MIN_SAMPLES = 5           # 低于该样本量不落 BenchmarkRun，只回“样本不足”
MAX_STEPS = 20            # 单条复现用例步骤上限
DEFAULT_TIMEOUT = 10

ATTRIBUTION_DEFINITION = (
    "准确率 = 归因与人工标签一致的样本数 / 有标签且有归因的样本数；"
    "误报率 = 人工标签非 product 但机器判 product 的样本数 / 机器判 product 的总数；"
    "漏报率 = 人工标签 product 但机器未判 product 的样本数 / 人工标签为 product 的总数。"
    "任一指标分母为 0 时返回 null（不冒充 0）。"
)
REPRODUCTION_DEFINITION = (
    "按 steps 逐条发真实 HTTP 请求：状态码等于 expect_status、浮点 expect_json_path 命中的步骤算满足；"
    "全部满足才 passed。复现失败只记录，不自动创建缺陷（复现基准只做度量）。"
)


# ---------------------------------------------------------------- 归因基准
def _predicted_category(attribution) -> str:
    if not isinstance(attribution, dict):
        return ""
    return str(attribution.get("category") or "").strip().lower()


def record_attribution_labels(project, labels, user=None, min_samples: int = MIN_SAMPLES) -> dict:
    """导入人工标签并计算归因指标；样本不足时返回 insufficient 且不落库。

    labels: [{execution_id, expected_category}]，expected_category ∈ product/data/environment/contract/flaky
    """
    from apps.executions.models import ExecutionResult

    if not isinstance(labels, list):
        raise ValueError("labels 必须是数组：[{execution_id, expected_category}]")
    if not labels:
        raise ValueError("labels 为空：没有任何人工标签，无法计算归因准确率")

    samples, notes = [], {"invalid_labels": 0, "unknown_execution": 0,
                          "no_attribution": 0, "invalid_category": 0}
    for raw in labels:
        if not isinstance(raw, dict):
            notes["invalid_labels"] += 1
            continue
        try:
            result_id = int(raw.get("execution_id"))
        except (TypeError, ValueError):
            notes["invalid_labels"] += 1
            continue
        expected = str(raw.get("expected_category") or "").strip().lower()
        if expected not in CATEGORIES:
            notes["invalid_category"] += 1
            continue
        result = ExecutionResult.objects.filter(id=result_id, testcase__project=project).first()
        if result is None:
            notes["unknown_execution"] += 1
            continue
        predicted = _predicted_category(result.attribution)
        if not predicted:
            notes["no_attribution"] += 1
            continue
        samples.append({"execution_id": result.id, "expected": expected,
                        "predicted": predicted if predicted in CATEGORIES else OTHER})

    total = len(samples)
    if total < max(1, int(min_samples)):
        return {"status": "insufficient", "kind": "attribution", "samples": total,
                "min_samples": int(min_samples), "correct": None, "accuracy": None,
                "false_positive": None, "false_negative": None,
                "false_positive_rate": None, "false_negative_rate": None,
                "skipped": notes,
                "message": f"样本不足：有效标签 {total} 条，至少需要 {int(min_samples)} 条才计算；"
                           f"未落库，不伪造指标"}

    confusion = {e: {p: 0 for p in CATEGORIES + (OTHER,)} for e in CATEGORIES}
    confusion[OTHER] = {p: 0 for p in CATEGORIES + (OTHER,)}
    correct = 0
    for s in samples:
        confusion[s["expected"]][s["predicted"]] += 1
        if s["predicted"] == s["expected"]:
            correct += 1

    predicted_product = sum(1 for s in samples if s["predicted"] == PRODUCT)
    false_positive = sum(1 for s in samples
                         if s["predicted"] == PRODUCT and s["expected"] != PRODUCT)
    expected_product = sum(1 for s in samples if s["expected"] == PRODUCT)
    false_negative = sum(1 for s in samples
                         if s["expected"] == PRODUCT and s["predicted"] != PRODUCT)

    accuracy = round(correct / total, 4)
    # 分母为 0 -> None：没有判过 product 时“误报率 0%”是假指标
    fp_rate = round(false_positive / predicted_product, 4) if predicted_product else None
    fn_rate = round(false_negative / expected_product, 4) if expected_product else None

    metric = {
        "definition": ATTRIBUTION_DEFINITION,
        "accuracy": accuracy, "false_positive_rate": fp_rate, "false_negative_rate": fn_rate,
        "samples": total, "predicted_product": predicted_product,
        "expected_product": expected_product,
        "confusion": confusion,
        "skipped": notes,
        "samples_detail": samples[:200],     # 明细留审计用，截断避免 metric 过大
    }
    from .models import BenchmarkRun
    run = BenchmarkRun.objects.create(
        project=project, kind="attribution", total=total, correct=correct,
        false_positive=false_positive, false_negative=false_negative,
        metric=metric, created_by=user,
        notes=(f"归因基准：{total} 条有标签样本，准确率 {accuracy:.1%}，"
               f"误报 {false_positive}/{predicted_product if predicted_product else 0}，"
               f"漏报 {false_negative}/{expected_product if expected_product else 0}"))
    payload = {"status": "ok", "kind": "attribution", "benchmark_id": run.id,
               "total": total, "correct": correct,
               "false_positive": false_positive, "false_negative": false_negative,
               "accuracy": accuracy, "false_positive_rate": fp_rate,
               "false_negative_rate": fn_rate, "predicted_product": predicted_product,
               "expected_product": expected_product, "skipped": notes,
               "confusion": confusion, "definition": ATTRIBUTION_DEFINITION}
    return payload


def attribution_summary(project) -> dict:
    """历史归因基准：口径全部来自已落库的 BenchmarkRun，不重算、不补数。"""
    from .models import BenchmarkRun
    run = (BenchmarkRun.objects.filter(project=project, kind="attribution")
           .order_by("-created_at").first())
    if run is None:
        return {"status": "empty", "message": "还没有归因基准运行（先导入人工标签）",
                "samples": 0, "accuracy": None, "false_positive_rate": None,
                "false_negative_rate": None, "definition": ATTRIBUTION_DEFINITION}
    metric = run.metric or {}
    return {"status": "ok", "benchmark_id": run.id, "samples": run.total,
            "correct": run.correct, "accuracy": metric.get("accuracy"),
            "false_positive": run.false_positive, "false_negative": run.false_negative,
            "false_positive_rate": metric.get("false_positive_rate"),
            "false_negative_rate": metric.get("false_negative_rate"),
            "confusion": metric.get("confusion") or {},
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "definition": ATTRIBUTION_DEFINITION}


# ---------------------------------------------------------------- 复现基准
def validate_steps(steps) -> list:
    """校验并规范化 steps；非法步骤直接 ValueError（视图层转 400）。"""
    if not isinstance(steps, list) or not steps:
        raise ValueError("steps 必须是非空数组：[{method, path, body, expect_status, expect_json_path}]")
    if len(steps) > MAX_STEPS:
        raise ValueError(f"单条复现用例最多 {MAX_STEPS} 步")
    cleaned = []
    for i, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"第 {i} 步不是对象")
        method = str(step.get("method") or "").strip().upper()
        if not method:
            raise ValueError(f"第 {i} 步缺少 method")
        path = str(step.get("path") or "").strip()
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError(f"第 {i} 步 path 必须以单个 / 开头（只允许相对路径，禁止整站 URL）")
        try:
            expect_status = int(step.get("expect_status"))
        except (TypeError, ValueError):
            raise ValueError(f"第 {i} 步 expect_status 必须是整数状态码")
        if not 100 <= expect_status <= 599:
            raise ValueError(f"第 {i} 步 expect_status 超出 100-599")
        expect_json_path = str(step.get("expect_json_path") or "").strip()
        cleaned.append({"method": method, "path": path, "body": step.get("body"),
                        "expect_status": expect_status, "expect_json_path": expect_json_path})
    return cleaned


def _dig(data, dotted: str):
    """按 a.b[0].c 取 JSON 路径；返回 (命中, 值)。"""
    cur = data
    raw = dotted.replace("[", ".").replace("]", "")
    for part in raw.split("."):
        part = part.strip()
        if not part:
            continue
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return False, None
        elif isinstance(cur, dict):
            if part not in cur:
                return False, None
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _check_json_path(text: str, expr: str):
    """expect_json_path 支持 `a.b.c`（要求存在）与 `a.b.c==期望值`（要求相等）。"""
    if not expr:
        return True, ""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return False, "响应不是合法 JSON，无法校验 expect_json_path"
    if "==" in expr:
        path, want = expr.split("==", 1)
        hit, value = _dig(data, path.strip())
        if not hit:
            return False, f"未命中 JSON 路径 {path.strip()}"
        if str(value) != want.strip():
            return False, f"JSON 路径 {path.strip()} 期望 {want.strip()}，实际 {value}"
        return True, ""
    hit, _ = _dig(data, expr)
    return (True, "") if hit else (False, f"未命中 JSON 路径 {expr}")


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def run_reproduction(project, case, base_url: str | None = None, user=None,
                     timeout: int = DEFAULT_TIMEOUT) -> dict:
    """按 steps 发真实 HTTP，返回结果并回写 case.status / last_result。

    白名单不通过时返回 {"allowed": False, ...}，调用方（视图）转 403；此时不落 BenchmarkRun。
    """
    from .models import BenchmarkRun

    base = (base_url or case.base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("需要 base_url（被测服务地址，如 http://127.0.0.1:8840）")
    if not base.lower().startswith(("http://", "https://")):
        raise ValueError("base_url 必须是 http:// 或 https:// 开头")
    if not case.steps:
        raise ValueError("复现用例没有 steps：需人工补充复现步骤")
    if not host_allowed(project, base):
        return {"allowed": False, "case_id": case.id,
                "error": "目标不在授权白名单内：请先在项目 allowed_hosts 中加入该域名，"
                         "或使用本机/内网测试地址"}

    steps = validate_steps(case.steps)
    records, steps_ok = [], 0
    for idx, step in enumerate(steps, 1):
        url = base + step["path"]
        record = {"index": idx, "method": step["method"], "path": step["path"], "url": url,
                  "expected_status": step["expect_status"],
                  "expect_json_path": step["expect_json_path"],
                  "actual_status": None, "status_ok": False, "json_ok": False,
                  "ok": False, "error": "", "snippet": "", "duration_ms": 0}
        started = time.monotonic()
        try:
            body = step.get("body")
            kwargs = {"json": body} if isinstance(body, (dict, list)) else {}
            if isinstance(body, str) and body:
                kwargs = {"data": body.encode("utf-8")}
            resp = requests.request(step["method"], url, timeout=timeout, **kwargs)
            text = resp.text or ""
            record["actual_status"] = resp.status_code
            record["status_ok"] = resp.status_code == step["expect_status"]
            record["snippet"] = text[:300]
            json_ok, why = _check_json_path(text, step["expect_json_path"])
            record["json_ok"] = json_ok
            if why:
                record["error"] = why
            record["ok"] = bool(record["status_ok"] and record["json_ok"])
        except requests.RequestException as exc:
            record["error"] = f"请求失败：{exc}"
        record["duration_ms"] = int((time.monotonic() - started) * 1000)
        if record["ok"]:
            steps_ok += 1
        records.append(record)

    passed = steps_ok == len(records) and bool(records)
    result = {"case_id": case.id, "name": case.name, "base_url": base,
              "defect_id": case.defect_id,
              "ran_at": datetime.now(timezone.utc).isoformat(),
              "status": "passed" if passed else "failed",
              "steps_total": len(records), "steps_ok": steps_ok,
              "steps_failed": len(records) - steps_ok,
              "steps": records, "definition": REPRODUCTION_DEFINITION}

    case.status = "passed" if passed else "failed"
    case.last_result = result
    case.base_url = base
    case.save(update_fields=["status", "last_result", "base_url", "updated_at"])

    failed_steps = [r["index"] for r in records if not r["ok"]]
    metric = {"definition": REPRODUCTION_DEFINITION, "case_id": case.id,
              "case_name": case.name, "base_url": base, "defect_id": case.defect_id,
              "steps_total": len(records), "steps_ok": steps_ok,
              "failed_steps": failed_steps, "ran_at": result["ran_at"]}
    note = (f"复现用例「{case.name}」：{steps_ok}/{len(records)} 步满足预期"
            + (f"；失败步骤 {failed_steps}" if failed_steps else ""))
    run = BenchmarkRun.objects.create(
        project=project, kind="reproduction", total=len(records), correct=steps_ok,
        false_positive=0, false_negative=len(records) - steps_ok,
        metric=metric, notes=note, created_by=user)
    result["benchmark_id"] = run.id
    return result


# ---------------------------------------------------------------- 从历史缺陷派生复现用例
# 只从缺陷描述里已经写明的信息派生：curl 命令 / 用例源码片段 / 断言期望值。
CURL_RE = re.compile(r"curl\s+-X\s+([A-Za-z]+)\s+(\S+)")
FETCH_RE = re.compile(r'BASE_URL\s*\+\s*"([^"]+)"\s*,\s*\{\s*method:\s*"([A-Za-z]+)"')
DIRECT_HTTP_RE = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+(/[A-Za-z0-9_./:-]+)")
EXPECT_RE = re.compile(r"Expected:\s*(\d{3})")
EXPECT_LOWER_RE = re.compile(r"(?:expected|期望状态码|expect_status)[:\s=]+(\d{3})", re.I)
HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE"}


def derive_cases_from_defects(project, defect_codes=None) -> list:
    """从缺陷描述派生复现用例草案（不落库）。

    只采信描述里明确写出的接口路径，并且路径必须命中项目已发现接口（DiscoveredApi），
    拿不到明确路径/期望状态码的缺陷一律跳过——宁可留空让人补，也不编造步骤。
    """
    from apps.defects.models import Defect

    known_paths = {a.path.rstrip("/") or "/" for a in project.discovered_apis.all()}
    defects = Defect.objects.filter(project=project)
    if defect_codes:
        defects = defects.filter(code__in=list(defect_codes))
    derived = []
    for defect in defects.order_by("code"):
        version = defect.versions.order_by("-version_no").first()
        text = version.description if version else ""
        if not text:
            continue
        steps, base_url = [], ""
        for method, url in CURL_RE.findall(text):
            method = method.upper()
            path = urlparse(url).path or ""
            if method not in HTTP_METHODS or not path.startswith("/") or path == "/":
                continue
            if path.rstrip("/") not in known_paths:
                continue
            hit = EXPECT_LOWER_RE.search(text)
            if not hit:
                continue
            base_url = base_url or _origin(url)
            steps.append({"method": method, "path": path, "body": None,
                          "expect_status": int(hit.group(1)), "expect_json_path": ""})
        if not steps:
            for path, method in FETCH_RE.findall(text):
                method = method.upper()
                if method not in HTTP_METHODS:
                    continue
                if not path.startswith("/") or path.rstrip("/") not in known_paths:
                    continue
                hit = EXPECT_RE.search(text) or EXPECT_LOWER_RE.search(text)
                if not hit:
                    continue
                steps.append({"method": method, "path": path, "body": None,
                              "expect_status": int(hit.group(1)), "expect_json_path": ""})
        if not steps:
            combined_text = f"{defect.title}\n{text}"
            for method, raw_path in DIRECT_HTTP_RE.findall(combined_text):
                method = method.upper()
                path = raw_path.rstrip(".,;:)")
                if not path.startswith("/") or path == "/":
                    continue
                if known_paths and path.rstrip("/") not in known_paths:
                    continue
                hit = EXPECT_LOWER_RE.search(combined_text) or EXPECT_RE.search(combined_text)
                if not hit:
                    continue
                expect_code = int(hit.group(1))
                steps.append({"method": method, "path": path, "body": None,
                              "expect_status": expect_code, "expect_json_path": ""})
        if not steps:
            continue
        derived.append({"defect": defect, "name": f"{defect.code} · {defect.title}"[:200],
                        "steps": steps[:MAX_STEPS], "base_url": base_url})
    return derived


def calculate_recall_rate(project) -> dict:
    """计算历史缺陷的真实复现召回率与未覆盖缺陷清单。"""
    from apps.defects.models import Defect
    from .models import ReproductionCase

    defects = list(Defect.objects.filter(project=project).order_by("code"))
    repro_cases = list(ReproductionCase.objects.filter(project=project).select_related("defect"))
    repro_by_defect: dict[int, list] = {}
    for rc in repro_cases:
        if rc.defect_id:
            repro_by_defect.setdefault(rc.defect_id, []).append(rc)

    total_defects = len(defects)
    covered_defects = len(repro_by_defect)
    reproduced_defects = sum(
        1 for d in defects
        if any(rc.status == "passed" for rc in repro_by_defect.get(d.id, []))
    )
    executed_cases = sum(1 for rc in repro_cases if rc.status in ("passed", "failed"))
    passed_cases = sum(1 for rc in repro_cases if rc.status == "passed")

    missing = [
        {
            "id": d.id,
            "code": d.code,
            "title": d.title,
            "source": getattr(d, "source", "manual"),
        }
        for d in defects
        if d.id not in repro_by_defect
    ]
    return {
        "total_defects": total_defects,
        "covered_defects": covered_defects,
        "reproduced_defects": reproduced_defects,
        "total_reproduction_cases": len(repro_cases),
        "executed_cases": executed_cases,
        "passed_cases": passed_cases,
        "recall_rate": round(reproduced_defects / total_defects * 100, 1) if total_defects else 0.0,
        "coverage_rate": round(covered_defects / total_defects * 100, 1) if total_defects else 0.0,
        "reproduction_pass_rate": round(passed_cases / executed_cases * 100, 1) if executed_cases else None,
        "missing_cases": missing[:30],
        "missing_total": len(missing),
    }


def seed_reproduction_cases(project, user=None, defect_codes=None) -> list:
    """把派生出的复现用例落库（幂等：同缺陷同名用例不重复建）。"""
    from .models import ReproductionCase

    created = []
    for spec in derive_cases_from_defects(project, defect_codes=defect_codes):
        exists = ReproductionCase.objects.filter(
            project=project, defect=spec["defect"], name=spec["name"]).exists()
        if exists:
            continue
        case = ReproductionCase.objects.create(
            project=project, defect=spec["defect"], name=spec["name"],
            steps=spec["steps"], base_url=spec["base_url"], status="draft", created_by=user)
        created.append(case)
    return created


# ---------------------------------------------------------------- 序列化
def serialize_run(run) -> dict:
    return {"id": run.id, "kind": run.kind, "total": run.total, "correct": run.correct,
            "false_positive": run.false_positive, "false_negative": run.false_negative,
            "metric": run.metric, "notes": run.notes,
            "created_at": run.created_at.isoformat() if run.created_at else None}


def serialize_case(case, with_result: bool = True) -> dict:
    data = {"id": case.id, "name": case.name, "status": case.status,
            "base_url": case.base_url, "steps": case.steps,
            "defect_id": case.defect_id,
            "defect_code": case.defect.code if case.defect_id else "",
            "created_at": case.created_at.isoformat() if case.created_at else None}
    if with_result:
        data["last_result"] = case.last_result or {}
    return data
