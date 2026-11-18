"""接口属性化 Fuzz（接口域 B 落地）：Schemathesis 子进程接入。
用项目最近一份契约快照（原始 OpenAPI 优先；旧快照无原文时按端点清单重构一份宽松
spec）对真实服务自动生成边界/异常输入，校验状态码与响应模式。安全边界与其它引擎
一致：目标必须命中项目白名单或本机/内网；每接口样例数有硬上限。
判定：JUnit 报告里带 failure/error 的用例即失败项；只有消息显示 5xx 的崩溃类才
自动建缺陷（标题去重），模式不符类只进报告等分诊——与安全域同一噪音治理口径。
"""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

from .security_scan import host_allowed

FIVE_XX = re.compile(r"\b5\d\d\b|Internal Server Error|服务器内部错误|ST101")


def find_schemathesis() -> str | None:
    if "SCHEMATHESIS_BIN" in os.environ:
        p = os.environ["SCHEMATHESIS_BIN"]
        return p if p and Path(p).exists() else None
    return shutil.which("schemathesis")


def _spec_document(snapshot) -> tuple[str, str]:
    """返回 (文件名, 文本)：优先快照原文；否则按端点清单重构宽松 spec。"""
    if snapshot.raw_spec:
        try:
            json.loads(snapshot.raw_spec)
            return "openapi.json", snapshot.raw_spec
        except ValueError:
            return "openapi.yaml", snapshot.raw_spec
    type_map = {"string": "string", "integer": "integer", "number": "number",
                "boolean": "boolean", "array": "array", "object": "object"}
    paths: dict = {}
    for ep in snapshot.endpoints or []:
        props = {name: {"type": type_map.get(t, "string")}
                 for name, t in (ep.get("response_fields") or {}).items()}
        paths.setdefault(ep["path"], {})[ep["method"].lower()] = {
            "responses": {"200": {"description": "ok", "content": {
                "application/json": {"schema": {"type": "object", "properties": props}}}}}}
    doc = {"openapi": "3.0.0", "info": {"title": "reconstructed", "version": "1.0"}, "paths": paths}
    return "openapi.json", json.dumps(doc)


def _parse_junit(path: Path) -> tuple[int, list[dict]]:
    """Schemathesis 4 的 JUnit 形态：每个生成的用例一个 testcase（name=「GET /path」，
    classname 为空），失败细节在 failure 元素正文里（- ST101 Server error 这类条目 +
    复现 curl），message 属性只是 ST 代码列表。按 failure 元素逐条成项。"""
    tree = ET.parse(path)
    total = 0
    failures = []
    for case in tree.getroot().iter("testcase"):
        total += 1
        endpoint = case.get("name") or case.get("classname") or ""
        for el in case:
            if el.tag not in ("failure", "error"):
                continue
            codes = (el.get("message") or "").strip()
            text = (el.text or "").strip()
            titles = re.findall(r"^- (ST\d+ [^\n]+)", text, re.M)
            check = "; ".join(titles) if titles else codes
            failures.append({"endpoint": endpoint, "check": check[:200],
                             "message": (text or codes)[:400]})
    return total, failures


def _create_fuzz_defect(project, failure, user):
    from apps.defects.models import Defect, DefectVersion
    from apps.defects.services import _next_code
    title = f"[接口Fuzz] {failure['endpoint']} · {failure['check']}"[:300]
    existing = Defect.objects.filter(project=project, title=title).exclude(
        status__in=["closed", "verified"]).first()
    if existing is not None:
        return existing, False
    defect = Defect.objects.create(project=project, code=_next_code(project), title=title,
                                   severity="major", reporter=user, current_version=1)
    DefectVersion.objects.create(
        defect=defect, version_no=1, status_snapshot="new", created_by=user,
        description=(f"Schemathesis 属性化 Fuzz 检出服务端 5xx 崩溃。\n接口：{failure['endpoint']}\n"
                     f"检查：{failure['check']}\n信息：{failure['message']}\n"
                     "说明：只有 5xx 崩溃类自动建单；模式不符类失败请在 Fuzz 报告中分诊。"),
        reproduce_steps=["在接口发现页运行接口 Fuzz", "按接口与检查项定位失败", "修复后复跑确认"])
    return defect, True


def run_fuzz(project, *, base_url: str, max_examples: int = 30, user=None):
    from .models import ApiFuzzRun
    max_examples = max(1, min(200, int(max_examples or 30)))
    run = ApiFuzzRun.objects.create(project=project, base_url=base_url,
                                    max_examples=max_examples, status="running", created_by=user)
    snapshot = project.spec_snapshots.order_by("-version_no").first()
    if snapshot is None:
        run.status = "error"
        run.note = "尚无契约快照：先在接口发现页导入一次 OpenAPI（发现即生成快照），再运行 Fuzz"
        run.save()
        return run
    run.spec_version = snapshot.version_no
    if not host_allowed(project, base_url):
        run.status = "skipped"
        run.note = "目标不在授权白名单内：Fuzz 只允许项目 allowed_hosts 中的域名或本机/内网测试地址"
        run.save()
        return run
    binary = find_schemathesis()
    if not binary:
        run.status = "skipped"
        run.note = ("未找到 Schemathesis：在后端环境 pip install schemathesis，"
                    "或设置 SCHEMATHESIS_BIN 指向可执行文件")
        run.save()
        return run
    filename, text = _spec_document(snapshot)
    with tempfile.TemporaryDirectory(prefix="platform-fuzz-") as tmp:
        spec_path = Path(tmp) / filename
        spec_path.write_text(text, encoding="utf-8")
        junit_path = Path(tmp) / "junit.xml"
        args = [binary, "run", str(spec_path), "-u", base_url,
                "-n", str(max_examples), "--request-timeout", "10",
                "--report", "junit", "--report-junit-path", str(junit_path)]
        try:
            proc = subprocess.run(args, capture_output=True, text=True, timeout=900)
        except subprocess.TimeoutExpired:
            run.status = "error"
            run.note = "Schemathesis 执行超时（900s）：接口过多或样例过大，请调小样例数后重试"
            run.save()
            return run
        if not junit_path.exists():
            run.status = "error"
            run.note = ("Schemathesis 未产出报告（退出码 " + str(proc.returncode) + "）："
                        + (proc.stderr or proc.stdout or "")[-600:])
            run.save()
            return run
        total, failures = _parse_junit(junit_path)
    run.failures = failures
    run.summary = {"tests": total, "failures": len(failures)}
    crashes = [f for f in failures if FIVE_XX.search(f["check"] + " " + f["message"])]
    for f in crashes:
        defect, created = _create_fuzz_defect(project, f, user)
        if created:
            run.defect_codes.append(defect.code)
    run.status = "failed" if failures else "passed"
    run.note = (f"基于契约快照 v{snapshot.version_no} 对 {base_url} 完成属性化 Fuzz："
                f"共生成 {total} 个属性用例，失败项 {len(failures)} 个，其中 5xx 崩溃 {len(crashes)} 个"
                + (f"，已自动建缺陷 {len(run.defect_codes)} 个" if run.defect_codes else ""))
    run.save()
    return run


def serialize(run) -> dict:
    return {
        "id": run.id, "spec_version": run.spec_version, "base_url": run.base_url,
        "max_examples": run.max_examples, "status": run.status, "failures": run.failures,
        "summary": run.summary, "note": run.note, "defect_codes": run.defect_codes,
        "created_at": run.created_at.isoformat() if run.created_at else None,
    }
