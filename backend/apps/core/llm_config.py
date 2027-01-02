import json
import pathlib
from typing import Any

import requests
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

_CONFIG_PATH = pathlib.Path(__file__).resolve().parents[2] / ".llm_config.json"


def get_global_llm_config() -> dict[str, str]:
    if _CONFIG_PATH.exists():
        try:
            data = json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
            return {
                "api_base": str(data.get("api_base") or "http://127.0.0.1:3425/v1"),
                "api_key": str(data.get("api_key") or ""),
                "model": str(data.get("model") or "deepseek-v4.1-flash"),
                "strong_model": str(data.get("strong_model") or ""),
                "vision_model": str(data.get("vision_model") or ""),
            }
        except Exception:
            pass
    return {
        "api_base": "http://127.0.0.1:3425/v1",
        "api_key": "",
        "model": "deepseek-v4.1-flash",
        "strong_model": "",
        "vision_model": "",
    }


def save_global_llm_config(cfg: dict[str, Any]) -> dict[str, str]:
    cur = get_global_llm_config()
    updated = {
        "api_base": str(cfg.get("api_base") or cur["api_base"]).strip(),
        "api_key": str(cfg.get("api_key") if cfg.get("api_key") is not None else cur["api_key"]).strip(),
        "model": str(cfg.get("model") or cur["model"]).strip(),
        "strong_model": str(cfg.get("strong_model") if cfg.get("strong_model") is not None else cur.get("strong_model", "")).strip(),
        "vision_model": str(cfg.get("vision_model") if cfg.get("vision_model") is not None else cur.get("vision_model", "")).strip(),
    }
    _CONFIG_PATH.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
    return updated


@csrf_exempt
@require_http_methods(["GET", "POST"])
def global_llm_settings_view(request):
    if request.method == "GET":
        cfg = get_global_llm_config()
        masked = {**cfg, "api_key": ("***" + cfg["api_key"][-4:]) if len(cfg["api_key"]) > 4 else ("***" if cfg["api_key"] else "")}
        return JsonResponse({"ok": True, "config": masked})
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    saved = save_global_llm_config(body)
    return JsonResponse({"ok": True, "model": saved["model"], "api_base": saved["api_base"]})


@csrf_exempt
@require_http_methods(["POST"])
def list_llm_models_view(request):
    """根据用户填写的 api_base 和 api_key 代理请求 OpenAI 兼容 /models 接口，返回可用模型列表。"""
    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        body = {}
    api_base = str(body.get("api_base") or "").strip().rstrip("/")
    api_key = str(body.get("api_key") or "").strip()
    if not api_base or not api_key:
        return JsonResponse({"ok": False, "error": "请先填写 API Base 和 API Key"}, status=400)
    if not api_base.startswith(("http://", "https://")):
        return JsonResponse({"ok": False, "error": "API Base 必须以 http:// 或 https:// 开头"}, status=400)

    url = api_base if api_base.endswith("/models") else f"{api_base}/models"
    try:
        resp = requests.get(
            url,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
        )
        if resp.status_code >= 400:
            return JsonResponse(
                {"ok": False, "error": f"获取模型失败（HTTP {resp.status_code}）：{resp.text[:200]}"},
                status=400,
            )
        payload = resp.json()
        raw_list = payload.get("data") if isinstance(payload, dict) else payload
        if raw_list is None and isinstance(payload, dict):
            raw_list = payload.get("models") or []
        models: list[str] = []
        for item in raw_list or []:
            mid = item.get("id") if isinstance(item, dict) else (str(item) if item else "")
            if mid and mid not in models:
                models.append(str(mid))
        models.sort()
        return JsonResponse({"ok": True, "models": models})
    except requests.RequestException as exc:
        return JsonResponse({"ok": False, "error": f"无法连接模型服务：{str(exc)[:200]}"}, status=502)
    except Exception as exc:  # noqa: BLE001
        return JsonResponse({"ok": False, "error": f"解析模型列表失败：{str(exc)[:200]}"}, status=500)
