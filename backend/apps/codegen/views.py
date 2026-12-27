from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from apps.core.api import ok, fail, parse_body, current_operator
from apps.testcases.models import TestCase
from .models import TestCodeArtifact
from . import services

@csrf_exempt
def generate_code_view(request, case_id: int):
    case = get_object_or_404(TestCase, id=case_id)
    data = parse_body(request)
    if data.get("language") == "ts" and case.versions.filter(
            version_no=case.current_version, test_data__reviewed_check__mode__in=["flow","journey"]).exists():
        return fail("隔离流程使用 Python + Chromium 执行", status=409)
    artifact = services.generate_for_testcase(
        case, user=current_operator(request), method=data.get("method", "GET"),
        path=data.get("path", "/"), expected_status=int(data.get("expected_status", 200)),
        elements=data.get("elements", []), page_name=data.get("page_name", "Main"),
        language=data.get("language") or "py",
        response_fields=data.get("response_fields") or {},
        expect_values=data.get("expect_values") or {})
    return ok({"artifact_id": artifact.id, "version": artifact.current_version,
               "file_path": artifact.file_path, "language": artifact.language}, status=201)

def code_detail(request, artifact_id: int):
    artifact = get_object_or_404(TestCodeArtifact, id=artifact_id)
    current = artifact.versions.get(version_no=artifact.current_version)
    versions = [{"version_no": v.version_no, "source": v.source,
                 "restored_from": v.restored_from, "change_note": v.change_note,
                 "based_on_testcase_version": v.based_on_testcase_version}
                for v in artifact.versions.all()]
    return ok({"id": artifact.id, "testcase_id": artifact.testcase_id, "kind": artifact.kind,
               "language": getattr(artifact, "language", "py"),
               "file_path": artifact.file_path, "status": artifact.status,
               "current_version": artifact.current_version,
               "content": current.content, "versions": versions})

@csrf_exempt
def save_code_view(request, artifact_id: int):
    artifact = get_object_or_404(TestCodeArtifact, id=artifact_id)
    data = parse_body(request)
    if not data.get("content"):
        return fail("content 必填")
    version = services.save_code(artifact, data["content"], user=current_operator(request),
                                 change_note=data.get("change_note", ""))
    return ok({"version": version.version_no})

@csrf_exempt
def restore_code_view(request, artifact_id: int):
    artifact = get_object_or_404(TestCodeArtifact, id=artifact_id)
    data = parse_body(request)
    if not data.get("version_no"):
        return fail("version_no 必填")
    version = services.restore_code(artifact, int(data["version_no"]), user=current_operator(request))
    return ok({"version": version.version_no, "restored_from": version.restored_from})

@csrf_exempt
def debug_code_view(request, artifact_id: int):
    """语法检查独立于执行报告。TS 需要执行服务返回实际诊断。"""
    if request.method != "POST":
        return fail("仅支持 POST", status=405)
    artifact = get_object_or_404(TestCodeArtifact, id=artifact_id)
    current = artifact.versions.get(version_no=artifact.current_version)
    run = artifact.debug_runs.create(code_version=artifact.current_version, status="running")
    if getattr(artifact, "language", "py") == "ts":
        from apps.executions.ts_client import check_spec
        diagnostics = check_spec(current.content)
        if diagnostics is None:
            run.status, run.exit_code = "skipped", None
            output = "未取得 TypeScript 编译结果，请检查 TS 执行服务配置和连接。"
        elif diagnostics:
            run.status, run.exit_code = "failed", 1
            output = "\n".join(str(d.get("message", d))[:500] for d in diagnostics[:10])
        else:
            run.status, run.exit_code = "passed", 0
            output = "TypeScript 编译检查通过，尚未运行测试。"
        run.stdout = output
        run.save(update_fields=["stdout", "exit_code", "status"])
        return ok({"debug_run_id": run.id, "status": run.status, "output": output})
    try:
        compile(current.content, artifact.file_path, "exec")
        compile_ok, output = True, "compile ok"
    except SyntaxError as exc:
        compile_ok, output = False, f"SyntaxError: {exc}"
    run.stdout = output
    run.exit_code = 0 if compile_ok else 1
    run.status = "passed" if compile_ok else "failed"
    run.save(update_fields=["stdout", "exit_code", "status"])
    return ok({"debug_run_id": run.id, "status": run.status, "output": output})
