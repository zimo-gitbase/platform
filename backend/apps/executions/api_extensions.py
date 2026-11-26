import json
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from apps.chaos.steady_state import SteadyStateHypothesis, run_steady_state_experiment
from apps.executions.cdp import run_cdp_probe
from apps.executions.device_cloud import acquire_cloud_device, list_cloud_devices, release_cloud_device
from apps.executions.tia import select_impacted_testcases
from apps.executions.traffic_replay import parse_har_traffic, replay_traffic


def _json_body(request) -> dict:
    try:
        return json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        return {}


@csrf_exempt
@require_http_methods(["POST"])
def traffic_replay_view(request, project_id: int):
    body = _json_body(request)
    target_url = body.get("target_base_url", "")
    if not target_url:
        return JsonResponse({"ok": False, "error": "缺少 target_base_url"}, status=400)
    records = body.get("records")
    if records is None and body.get("har"):
        records = parse_har_traffic(body["har"])
    res = replay_traffic(
        records or [],
        target_url,
        override_headers=body.get("override_headers"),
        concurrency=int(body.get("concurrency") or 10),
    )
    return JsonResponse({"ok": True, "project_id": project_id, **res})


@csrf_exempt
@require_http_methods(["POST"])
def tia_select_view(request, project_id: int):
    body = _json_body(request)
    res = select_impacted_testcases(
        changed_files=body.get("changed_files") or [],
        all_testcases=body.get("all_testcases") or [],
        file_to_keywords=body.get("file_to_keywords"),
    )
    return JsonResponse({"ok": True, "project_id": project_id, **res})


@csrf_exempt
@require_http_methods(["POST"])
def steady_state_chaos_view(request, project_id: int):
    body = _json_body(request)
    probe_url = body.get("probe_url", "")
    if not probe_url:
        return JsonResponse({"ok": False, "error": "缺少 probe_url"}, status=400)
    hyp = SteadyStateHypothesis(
        max_error_rate=float(body.get("max_error_rate", 0.01)),
        max_p99_ms=float(body.get("max_p99_ms", 500.0)),
    )
    res = run_steady_state_experiment(
        probe_url=probe_url,
        inject_fn=lambda: None,
        cleanup_fn=lambda: None,
        hypothesis=hyp,
        probe_count=int(body.get("probe_count") or 10),
    )
    return JsonResponse({"ok": True, "project_id": project_id, **res})


@require_http_methods(["GET"])
def device_cloud_list_view(request):
    provider = request.GET.get("provider", "stf")
    res = list_cloud_devices(provider, base_url=request.GET.get("base_url", ""), token=request.GET.get("token", ""))
    return JsonResponse(res, status=200 if res.get("ok") else 400)


@csrf_exempt
@require_http_methods(["POST"])
def device_cloud_acquire_view(request):
    body = _json_body(request)
    res = acquire_cloud_device(
        body.get("provider", "stf"),
        body.get("udid", ""),
        base_url=body.get("base_url", ""),
        token=body.get("token", ""),
    )
    return JsonResponse(res, status=200 if res.get("ok") else 400)


@csrf_exempt
@require_http_methods(["POST"])
def device_cloud_release_view(request):
    body = _json_body(request)
    res = release_cloud_device(
        body.get("provider", "stf"),
        body.get("udid", ""),
        base_url=body.get("base_url", ""),
        token=body.get("token", ""),
    )
    return JsonResponse(res, status=200 if res.get("ok") else 400)


@csrf_exempt
@require_http_methods(["POST"])
def cdp_probe_view(request, project_id: int):
    body = _json_body(request)
    url = body.get("url", "")
    if not url:
        return JsonResponse({"ok": False, "error": "缺少 url"}, status=400)
    res = run_cdp_probe(url, throttle_preset=body.get("throttle_preset", "none"))
    return JsonResponse({"project_id": project_id, **res})
