"""Appium 驱动（WebDriver HTTP 协议）：Android / iOS / Windows / macOS。

只需一个 Appium Server 地址 + capabilities；连不上就明确报错，不伪造结果。
"""
from __future__ import annotations

import base64
import os
import time
from pathlib import Path

import requests


def _base_url(config: dict | None = None) -> str:
    cfg = config or {}
    return str(cfg.get("appium_url") or os.environ.get("APPIUM_URL") or "http://127.0.0.1:4723").rstrip("/")


def _media_dir(sub: str) -> Path:
    from django.conf import settings
    root = Path(getattr(settings, "MEDIA_ROOT", "") or "media")
    path = root / "evidence" / sub
    path.mkdir(parents=True, exist_ok=True)
    return path


STANDARD_CAPS = {"platformName", "browserName", "platformVersion", "acceptInsecureCerts",
                 "pageLoadStrategy", "proxy", "setWindowRect", "timeouts", "unhandledPromptBehavior"}


def normalize_caps(caps: dict) -> dict:
    """W3C：非标准能力必须带 vendor 前缀，自动补 appium:，避免真实设备 400。"""
    out = {}
    for key, value in caps.items():
        if key in STANDARD_CAPS or key.startswith("appium:") or ":" in key:
            out[key] = value
        else:
            out[f"appium:{key}"] = value
    return out


DEFAULT_CAPS = {
    "android": {"platformName": "Android", "automationName": "UiAutomator2", "deviceName": "Android"},
    "ios": {"platformName": "iOS", "automationName": "XCUITest", "deviceName": "iPhone"},
    "windows": {"platformName": "Windows", "automationName": "Windows"},
    "macos": {"platformName": "Mac", "automationName": "Mac2"},
}

# UiAutomator2 接受的正向定位策略；element 库产出的 text/class name 等需要转换。
APPIUM_LOCATORS = {
    "accessibility id", "id", "class name", "xpath", "-android uiautomator",
    "-ios predicate string", "-ios class chain", "name",
}


def _java_string(value: str) -> str:
    """转义成 Java/Android UiSelector 双引号字符串。"""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _ios_predicate(value: str) -> str:
    """iOS predicate 字符串：label/name/value 任一等于目标文本。"""
    quoted = _java_string(value)
    return f"label == {quoted} OR name == {quoted} OR value == {quoted}"


def adapt_locator(platform: str, using: str, value: str) -> tuple[str, str]:
    """把元素库/用例里的通用策略转换成 Appium 驱动认识的策略。

    平台生成移动端元素时常用 ``text``（Android 原生 XML 的 text 属性），
    但 UiAutomator2/XCUITest 没有名为 text 的 locator strategy，直接透传会得到
    ``invalid selector``。这里统一适配，避免元素库里的候选 locator 不可用。
    """
    platform = (platform or "").lower()
    key = (using or "accessibility id").strip()
    lowered = key.lower()
    text = str(value or "")
    if lowered in ("text", "link text"):
        if platform == "android":
            return "-android uiautomator", f"new UiSelector().text({_java_string(text)})"
        if platform == "ios":
            return "-ios predicate string", _ios_predicate(text)
        return "xpath", f'//*[@text={_java_string(text)} or @name={_java_string(text)}]'
    if lowered in ("text contains", "partial link text", "partial text"):
        if platform == "android":
            return "-android uiautomator", f"new UiSelector().textContains({_java_string(text)})"
        if platform == "ios":
            quoted = _java_string(text)
            return "-ios predicate string", (
                f"label CONTAINS {quoted} OR name CONTAINS {quoted} OR value CONTAINS {quoted}")
        return "xpath", f"//*[contains(@text, {_java_string(text)}) or contains(@name, {_java_string(text)})]"
    if platform == "android" and lowered == "class name" and not text.startswith("android."):
        return key, f"android.widget.{text}"
    return key, text


def _wants_capture(config: dict | None) -> bool:
    """只有显式 capture_elements=true 才采集元素（默认不采集，避免每次执行多一次 /source）。"""
    value = (config or {}).get("capture_elements")
    if value is True:
        return True
    return str(value).strip().lower() in ("true", "1", "yes", "on") if value is not None else False


class AppiumDriver:
    platform = "appium"
    engine = "appium-webdriver"

    def available(self, config: dict | None = None) -> tuple[bool, str]:
        url = _base_url(config) + "/status"
        try:
            resp = requests.get(url, timeout=2)
            data = resp.json() if resp.content else {}
            value = data.get("value") or {}
            if isinstance(value, dict) and value.get("ready") is False:
                return False, "Appium 已启动但未就绪"
            return resp.status_code < 500, "" if resp.status_code < 500 else f"Appium /status HTTP {resp.status_code}"
        except Exception as exc:
            return False, f"Appium 不可达（{_base_url(config)}）：{str(exc)[:120]}"

    def _element_id(self, payload: dict) -> str:
        value = payload.get("value") or {}
        if isinstance(value, dict):
            for key in ("element-6066-11e4-a52e-4f735466cecf", "ELEMENT"):
                if value.get(key):
                    return str(value[key])
        return ""

    def run(self, case, config: dict, run_id: int) -> dict:
        base = _base_url(config)
        platform = str(config.get("platform") or config.get("platformName") or "").lower()
        caps = dict(DEFAULT_CAPS.get(platform, {}))
        raw_caps = config.get("capabilities") or {}
        if not isinstance(raw_caps, dict):
            return {"passed": False, "output": "capabilities 必须是对象（dict）", "exit_code": 2,
                    "engine": self.engine, "evidence": {"error": "invalid capabilities"}}
        caps.update(raw_caps)
        caps = normalize_caps(caps)
        steps = config.get("steps") or []
        if not isinstance(steps, list):
            return {"passed": False, "output": "steps 必须是数组", "exit_code": 2,
                    "engine": self.engine, "evidence": {"error": "invalid steps"}}
        if not caps:
            return {"passed": False, "output": "缺少 capabilities（platformName 等）", "exit_code": 2,
                    "engine": self.engine, "evidence": {"error": "missing capabilities"}}
        out_dir = _media_dir(f"run-{run_id}")
        outputs, errors, screenshots = [], [], []
        session_id = ""
        capture_requested = _wants_capture(config)
        captured, capture_error = None, ""
        timeout = float(config.get("timeout") or 30)
        try:
            resp = requests.post(base + "/session", json={
                "capabilities": {"alwaysMatch": caps, "firstMatch": [{}]}}, timeout=timeout + 30)
            if resp.status_code >= 400:
                raise RuntimeError(f"创建会话失败 HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json().get("value") or {}
            session_id = str(data.get("sessionId") or "")
            if not session_id:
                raise RuntimeError(f"创建会话未返回 sessionId：{str(data)[:200]}")
            outputs.append({"step": 0, "action": "session", "sessionId": session_id, "caps": caps})

            def do(method: str, path: str, body=None, t=None):
                r = requests.request(method, f"{base}/session/{session_id}{path}", json=body,
                                     timeout=t or timeout)
                if r.status_code >= 400:
                    raise RuntimeError(f"{method} {path} HTTP {r.status_code}: {r.text[:300]}")
                return r.json().get("value") if r.content else None

            for idx, step in enumerate(config.get("steps") or [], start=1):
                if not isinstance(step, dict):
                    continue
                kind = step.get("action")
                if kind == "sleep":
                    time.sleep(float(step.get("seconds") or 1))
                    outputs.append({"step": idx, "action": kind})
                    continue
                if kind == "screenshot":
                    value = do("GET", "/screenshot")
                    raw = base64.b64decode(value or "")
                    path = out_dir / f"appium-{idx}.png"
                    path.write_bytes(raw)
                    screenshots.append(str(path))
                    outputs.append({"step": idx, "action": kind, "path": str(path)})
                    continue
                if kind in ("find_click", "find_send_keys", "find_text_contains", "find", "find_click_optional"):
                    using = step.get("using") or "accessibility id"
                    selector = step.get("value")
                    if not selector:
                        errors.append(f"step{idx}: 缺少 value（选择器）")
                        continue
                    raw_using, raw_value = using, selector
                    using, selector = adapt_locator(platform, using, str(selector))
                    try:
                        elem = self._element_id({"value": do("POST", "/element",
                                                           {"using": using, "value": selector})})
                    except Exception as exc:
                        if kind != "find_click_optional":
                            raise
                        outputs.append({"step": idx, "action": kind, "using": using,
                                        "value": selector, "found": False,
                                        "note": str(exc)[:160]})
                        continue
                    if not elem:
                        if kind == "find_click_optional":
                            outputs.append({"step": idx, "action": kind, "using": using,
                                            "value": selector, "found": False})
                            continue
                        errors.append(f"step{idx}: 未找到元素 {raw_using}={raw_value}")
                        continue
                    if kind in ("find_click", "find_click_optional"):
                        do("POST", f"/element/{elem}/click", {})
                    elif kind == "find_send_keys":
                        text = str(step.get("text") or "")
                        do("POST", f"/element/{elem}/value", {"text": text, "value": list(text)})
                    elif kind == "find_text_contains":
                        actual = str(do("GET", f"/element/{elem}/text") or "")
                        expect = str(step.get("expect") or "")
                        outputs.append({"step": idx, "action": kind, "text": actual, "expect": expect})
                        if expect and expect not in actual:
                            errors.append(f"step{idx}: 文本不含 {expect!r}（实际 {actual!r}）")
                        continue
                    outputs.append({"step": idx, "action": kind, "using": using, "value": selector,
                                    "source_using": raw_using, "source_value": raw_value})
                    continue
                if kind == "press_key":
                    key = step.get("keycode", step.get("key"))
                    keycodes = {"home": 3, "back": 4, "enter": 66, "menu": 82, "power": 26,
                                "app_switch": 187, "recents": 187}
                    code = keycodes.get(str(key).strip().lower(), key)
                    try:
                        code = int(code)
                    except (TypeError, ValueError):
                        errors.append(f"step{idx}: press_key 需要 keycode 或 home/back 等名称")
                        continue
                    do("POST", "/appium/device/press_keycode", {"keycode": code})
                    outputs.append({"step": idx, "action": kind, "keycode": code})
                    continue
                if kind in ("assert_foreground", "assert_current_package", "assert_background"):
                    actual = str(do("GET", "/appium/device/current_package") or "")
                    expect = str(step.get("package") or step.get("expect")
                                 or caps.get("appium:appPackage") or "")
                    outputs.append({"step": idx, "action": kind, "package": actual, "expect": expect})
                    if expect:
                        if kind == "assert_background":
                            if actual == expect:
                                errors.append(f"step{idx}: 应用 {expect!r} 仍在前台，期望已退到后台")
                        elif actual != expect:
                            errors.append(f"step{idx}: 前台应用是 {actual!r}，期望 {expect!r}")
                    continue
                if kind == "activate_app":
                    app_id = str(step.get("app") or step.get("package") or caps.get("appium:appPackage") or "")
                    if not app_id:
                        errors.append(f"step{idx}: activate_app 缺少 app/package")
                        continue
                    do("POST", "/appium/device/activate_app", {"appId": app_id, "options": {}})
                    outputs.append({"step": idx, "action": kind, "app": app_id})
                    continue
                if kind in ("clear_app_data", "clear_app"):
                    if platform != "android":
                        errors.append(f"step{idx}: clear_app_data 仅支持 Android")
                        continue
                    app_id = str(step.get("app") or step.get("package") or caps.get("appium:appPackage") or "")
                    if not app_id:
                        errors.append(f"step{idx}: clear_app_data 缺少 app/package")
                        continue
                    do("POST", "/execute/sync", {"script": "mobile: clearApp",
                                                 "args": [{"appId": app_id}]})
                    outputs.append({"step": idx, "action": kind, "app": app_id})
                    continue
                if kind in ("tap", "swipe", "long_press"):
                    if kind == "tap":
                        x, y = int(step.get("x") or 0), int(step.get("y") or 0)
                        actions = [{"type": "pointerMove", "duration": 0, "x": x, "y": y},
                                   {"type": "pointerDown", "button": 0},
                                   {"type": "pause", "duration": int(step.get("duration") or 60)},
                                   {"type": "pointerUp", "button": 0}]
                    elif kind == "long_press":
                        x, y = int(step.get("x") or 0), int(step.get("y") or 0)
                        actions = [{"type": "pointerMove", "duration": 0, "x": x, "y": y},
                                   {"type": "pointerDown", "button": 0},
                                   {"type": "pause", "duration": int(step.get("duration") or 800)},
                                   {"type": "pointerUp", "button": 0}]
                    else:
                        x1, y1 = int(step.get("x1") or 0), int(step.get("y1") or 0)
                        x2, y2 = int(step.get("x2") or 0), int(step.get("y2") or 0)
                        actions = [{"type": "pointerMove", "duration": 0, "x": x1, "y": y1},
                                   {"type": "pointerDown", "button": 0},
                                   {"type": "pointerMove", "duration": int(step.get("duration") or 300),
                                    "x": x2, "y": y2},
                                   {"type": "pointerUp", "button": 0}]
                    do("POST", "/actions", {"actions": [{"type": "pointer", "id": "finger",
                                                        "parameters": {"pointerType": "touch"},
                                                        "actions": actions}]})
                    outputs.append({"step": idx, "action": kind,
                                    "coords": {k: v for k, v in step.items() if k in ("x", "y", "x1", "y1", "x2", "y2")}})
                    continue
                if kind == "page_source":
                    source = str(do("GET", "/source") or "")[:2000]
                    outputs.append({"step": idx, "action": kind, "source": source[:400], "length": len(source)})
                    continue
                errors.append(f"step{idx}: 未知动作 {kind}")
            # 执行成功（无步骤错误）且显式开启时采集 page_source 进移动端元素库；
            # best-effort：失败只记 evidence.elements_error，不影响执行结论。
            if capture_requested and not errors:
                try:
                    from apps.elements.mobile import capture_mobile_source
                    project = getattr(case, "project", None)
                    if project is None:
                        raise RuntimeError("用例未关联项目，无法写入元素库")
                    source_xml = str(do("GET", "/source") or "")
                    captured = capture_mobile_source(
                        project, source_xml,
                        platform or str(caps.get("platformName") or ""),
                        page_name=str(config.get("page_name") or ""))
                except Exception as exc:
                    capture_error = str(exc)[:300]
        except Exception as exc:
            errors.append(str(exc)[:500])
        finally:
            if session_id:
                try:
                    requests.delete(f"{base}/session/{session_id}", timeout=10)
                except Exception:
                    pass
        passed = not errors
        evidence = {"platform": platform, "appium_url": base, "capabilities": caps,
                    "session": session_id, "screenshots": screenshots,
                    "outputs": outputs, "errors": errors}
        if capture_requested:
            evidence["elements"] = captured
            evidence["elements_error"] = capture_error
        return {"passed": passed,
                "output": "\n".join(
                    [f"step {o.get('step')} {o.get('action')}: {str(o)[:300]}" for o in outputs]
                    + [f"ERROR: {e}" for e in errors]),
                "exit_code": 0 if passed else 1, "engine": self.engine,
                "evidence": evidence}


# 设备类失败特征（连接错误 / 会话创建失败 / 超时）：这类失败换设备或等设备恢复后重试才有意义。
# 断言类、元素找不到、未知动作不在其中——不能把产品缺陷重试掉。
DEVICE_ERROR_HINTS = (
    "创建会话失败",
    "appium 不可达",
    "appium 未就绪",
    "/status http",
    "session not created",
    "session could not be created",
    "connection refused",
    "connectionrefused",
    "connection reset",
    "connection aborted",
    "connectionerror",
    "newconnectionerror",
    "remote end closed",
    "remote disconnected",
    "max retries exceeded",
    "name or service not known",
    "timed out",
    "timeout",
    "errno 61",
    "errno 111",
    "device offline",
    "no such device",
    "instrumentation process is not running",
)


def classify_failure(outcome: dict | None) -> str | None:
    """失败分类（只读结论，不改 run() 的协议与返回结构）。

    - 返回 "device"：设备/Appium 侧问题（连接错误、会话创建失败、超时），可换设备重试；
    - 返回 None：非设备类（断言失败、元素找不到、未知动作等），重试没有意义。
    """
    if not outcome or outcome.get("passed"):
        return None
    evidence = outcome.get("evidence")
    parts = [str(outcome.get("output") or "")]
    if isinstance(evidence, dict):
        parts.append(str(evidence.get("errors") if evidence.get("errors") is not None else ""))
        parts.append(str(evidence.get("error") or ""))
    text = " ".join(parts).strip().lower()
    if not text:
        return None
    for hint in DEVICE_ERROR_HINTS:
        if hint in text:
            return "device"
    return None
