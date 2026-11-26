import json
import pathlib
from typing import Any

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
                "model": str(data.get("model") or "gpt-4o-mini"),
            }
        except Exception:
            pass
    return {"api_base": "http://127.0.0.1:3425/v1", "api_key": "", "model": "gpt-4o-mini"}


def save_global_llm_config(cfg: dict[str, Any]) -> dict[str, str]:
    cur = get_global_llm_config()
    updated = {
        "api_base": str(cfg.get("api_base") or cur["api_base"]).strip(),
        "api_key": str(cfg.get("api_key") if cfg.get("api_key") is not None else cur["api_key"]).strip(),
        "model": str(cfg.get("model") or cur["model"]).strip(),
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
