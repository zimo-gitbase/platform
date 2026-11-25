import json
import logging
import os
import urllib.request
from typing import Any

logger = logging.getLogger(__name__)


def _request_json(url: str, method: str = "GET", headers: dict[str, str] | None = None, payload: dict | None = None) -> dict[str, Any]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req_headers = {"Content-Type": "application/json; charset=utf-8", **(headers or {})}
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        body = resp.read().decode("utf-8", errors="replace")
        return json.loads(body) if body else {"status": resp.status}


def list_cloud_devices(provider: str, base_url: str = "", token: str = "") -> dict[str, Any]:
    """
    从设备云（OpenSTF / Sonic）拉取在线可用真机列表。
    """
    provider = (provider or "").strip().lower()
    url = (base_url or os.environ.get("DEVICE_CLOUD_URL", "")).rstrip("/")
    auth = token or os.environ.get("DEVICE_CLOUD_TOKEN", "")
    if not url or not auth:
        return {"ok": False, "provider": provider, "error": "未配置设备云地址或 Token"}

    try:
        if provider == "stf":
            data = _request_json(f"{url}/api/v1/devices", headers={"Authorization": f"Bearer {auth}"})
            devices = [
                {
                    "udid": d.get("serial"),
                    "name": d.get("model") or d.get("marketName") or d.get("serial"),
                    "platform": "android",
                    "version": d.get("version"),
                    "ready": bool(d.get("present") and d.get("ready") and not d.get("using")),
                }
                for d in data.get("devices", [])
            ]
            return {"ok": True, "provider": "stf", "devices": devices}

        if provider == "sonic":
            data = _request_json(
                f"{url}/api/controller/devices/list",
                headers={"SonicToken": auth},
            )
            raw_list = data.get("data", {}).get("content", []) if isinstance(data.get("data"), dict) else []
            devices = [
                {
                    "udid": d.get("udId"),
                    "name": d.get("name") or d.get("model"),
                    "platform": (d.get("platform") or "android").lower(),
                    "version": d.get("version"),
                    "ready": d.get("status") == "ONLINE",
                }
                for d in raw_list
            ]
            return {"ok": True, "provider": "sonic", "devices": devices}

        return {"ok": False, "provider": provider, "error": f"不支持的设备云类型: {provider}"}
    except Exception as exc:
        logger.warning("拉取设备云列表失败 (%s): %s", provider, exc)
        return {"ok": False, "provider": provider, "error": str(exc)}


def acquire_cloud_device(provider: str, udid: str, base_url: str = "", token: str = "") -> dict[str, Any]:
    """占有一台设备云真机（STF 占用设备并返回远程连接信息）。"""
    provider = (provider or "").strip().lower()
    url = (base_url or os.environ.get("DEVICE_CLOUD_URL", "")).rstrip("/")
    auth = token or os.environ.get("DEVICE_CLOUD_TOKEN", "")
    if not url or not auth:
        return {"ok": False, "provider": provider, "error": "未配置设备云地址或 Token"}

    try:
        if provider == "stf":
            _request_json(
                f"{url}/api/v1/user/devices",
                method="POST",
                headers={"Authorization": f"Bearer {auth}"},
                payload={"serial": udid},
            )
            conn = _request_json(
                f"{url}/api/v1/user/devices/{udid}/remoteConnect",
                method="POST",
                headers={"Authorization": f"Bearer {auth}"},
            )
            return {"ok": True, "provider": "stf", "udid": udid, "remote_connect_url": conn.get("remoteConnectUrl")}
        if provider == "sonic":
            return {"ok": True, "provider": "sonic", "udid": udid}
        return {"ok": False, "provider": provider, "error": f"不支持的设备云类型: {provider}"}
    except Exception as exc:
        logger.warning("占用设备云真机失败 (%s/%s): %s", provider, udid, exc)
        return {"ok": False, "provider": provider, "error": str(exc)}


def release_cloud_device(provider: str, udid: str, base_url: str = "", token: str = "") -> dict[str, Any]:
    """释放已占用的设备云真机。"""
    provider = (provider or "").strip().lower()
    url = (base_url or os.environ.get("DEVICE_CLOUD_URL", "")).rstrip("/")
    auth = token or os.environ.get("DEVICE_CLOUD_TOKEN", "")
    if not url or not auth:
        return {"ok": False, "provider": provider, "error": "未配置设备云地址或 Token"}

    try:
        if provider == "stf":
            _request_json(
                f"{url}/api/v1/user/devices/{udid}",
                method="DELETE",
                headers={"Authorization": f"Bearer {auth}"},
            )
            return {"ok": True, "provider": "stf", "udid": udid}
        if provider == "sonic":
            return {"ok": True, "provider": "sonic", "udid": udid}
        return {"ok": False, "provider": provider, "error": f"不支持的设备云类型: {provider}"}
    except Exception as exc:
        logger.warning("释放设备云真机失败 (%s/%s): %s", provider, udid, exc)
        return {"ok": False, "provider": provider, "error": str(exc)}
