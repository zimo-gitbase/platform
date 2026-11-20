"""平台执行驱动：真实执行桌面/移动自动化；驱动不可用就明确报不可用，绝不伪造结果。

驱动契约：
- available() -> (bool, reason)
- run(case, config, run_id) -> {passed, output, exit_code, engine, evidence}
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from django.conf import settings


def _media_dir(sub: str) -> Path:
    root = Path(getattr(settings, "MEDIA_ROOT", "") or "media")
    path = root / "evidence" / sub
    path.mkdir(parents=True, exist_ok=True)
    return path


def _exec_bytes(cmd: list[str], timeout: int = 60) -> tuple[int, bytes, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr.decode(errors="replace").strip()
    except FileNotFoundError:
        return 127, b"", f"命令不存在：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, b"", f"命令超时（{timeout}s）"


def _exec(cmd: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except FileNotFoundError:
        return 127, "", f"命令不存在：{cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"命令超时（{timeout}s）：{' '.join(cmd[:2])}"


class BaseDriver:
    platform = ""
    label = ""
    engine = ""

    def available(self) -> tuple[bool, str]:
        raise NotImplementedError

    def run(self, case, config: dict, run_id: int) -> dict:
        raise NotImplementedError


class MacOSDriver(BaseDriver):
    """macOS 桌面驱动：AppleScript 真实控制应用/系统 + 截屏取证。"""
    platform = "macos"
    label = "macOS 桌面"
    engine = "macos-applescript"

    def available(self) -> tuple[bool, str]:
        if sys.platform != "darwin":
            return False, "当前主机不是 macOS"
        if not shutil.which("osascript"):
            return False, "缺少 osascript"
        return True, ""

    def run(self, case, config: dict, run_id: int) -> dict:
        steps = config.get("steps") or []
        if not isinstance(steps, list) or not steps:
            return {"passed": False, "output": "缺少 platform_run.steps", "exit_code": 2,
                    "engine": self.engine, "evidence": {"error": "missing steps"}}
        out_dir = _media_dir(f"run-{run_id}")
        outputs, errors, screenshots = [], [], []
        for idx, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                continue
            kind = step.get("action") or step.get("type")
            timeout = int(step.get("timeout") or 60)
            if kind == "applescript":
                script = str(step.get("script") or "")
                if not script:
                    errors.append(f"step{idx}: applescript 为空"); continue
                code, out, err = _exec(["osascript", "-e", script], timeout=timeout)
                outputs.append({"step": idx, "kind": kind, "code": code, "out": out, "err": err})
                if code != 0:
                    errors.append(f"step{idx}: {err or out}")
                expect = step.get("expect_contains")
                if expect and expect not in out:
                    errors.append(f"step{idx}: 输出不含预期 {expect!r}（实际 {out!r}）")
            elif kind == "launch":
                app = str(step.get("app") or "")
                if not app:
                    errors.append(f"step{idx}: launch 缺少 app"); continue
                code, out, err = _exec(["open", "-a", app], timeout=timeout)
                outputs.append({"step": idx, "kind": kind, "code": code, "out": out, "err": err})
                if code != 0:
                    errors.append(f"step{idx}: 无法启动 {app}（{err}）")
                time.sleep(float(step.get("wait") or 1.0))
            elif kind == "screenshot":
                path = out_dir / f"shot-{idx}.png"
                code, out, err = _exec(["screencapture", "-x", str(path)], timeout=timeout)
                outputs.append({"step": idx, "kind": kind, "code": code, "out": str(path), "err": err})
                if code == 0 and path.exists() and path.stat().st_size > 0:
                    screenshots.append(str(path))
                elif step.get("required"):
                    errors.append(f"step{idx}: 截屏失败（{err or '空文件'}）")
            elif kind == "sleep":
                time.sleep(float(step.get("seconds") or 1))
            elif kind == "assert_frontmost":
                app = str(step.get("app") or "")
                script = 'tell application "System Events" to get name of first application process whose frontmost is true'
                code, out, err = _exec(["osascript", "-e", script], timeout=timeout)
                outputs.append({"step": idx, "kind": kind, "code": code, "out": out, "err": err})
                if code != 0 or app.lower() not in out.lower():
                    errors.append(f"step{idx}: 前台应用不是 {app}（实际 {out or err}）")
            else:
                errors.append(f"step{idx}: 未知动作 {kind}")

        passed = not errors
        return {"passed": passed, "output": "\n".join(
                    [f"step {o['step']} {o['kind']} -> {o['code']}: {o['out'] or o['err']}" for o in outputs]
                    + ([f"ERROR: {e}" for e in errors])),
                "exit_code": 0 if passed else 1, "engine": self.engine,
                "evidence": {"platform": self.platform, "screenshots": screenshots,
                             "outputs": outputs, "errors": errors, "config": config}}


class AndroidDriver(BaseDriver):
    platform = "android"
    label = "Android 设备/模拟器"
    engine = "android-adb"

    def available(self) -> tuple[bool, str]:
        if not shutil.which("adb"):
            return False, "缺少 adb（Android SDK platform-tools）"
        code, out, _ = _exec(["adb", "devices"], timeout=10)
        if code != 0 or not any(line.strip().endswith("device") for line in out.splitlines()[1:]):
            return False, "adb 未发现已连接设备/模拟器"
        return True, ""

    def run(self, case, config: dict, run_id: int) -> dict:
        # 最小可用实现：按步骤执行 adb 命令并截屏
        serial = config.get("serial")
        prefix = ["adb"] + (["-s", serial] if serial else [])
        out_dir = _media_dir(f"run-{run_id}")
        outputs, errors = [], []
        for idx, step in enumerate(config.get("steps") or [], start=1):
            if not isinstance(step, dict):
                continue
            kind = step.get("action")
            if kind == "shell":
                args = step.get("args") or []
                code, out, err = _exec(prefix + ["shell"] + [str(a) for a in args], timeout=int(step.get("timeout") or 60))
                outputs.append({"step": idx, "code": code, "out": out, "err": err})
                if code != 0:
                    errors.append(f"step{idx}: {err or out}")
            elif kind == "screenshot":
                path = out_dir / f"android-{idx}.png"
                code, raw, err = _exec_bytes(prefix + ["exec-out", "screencap", "-p"], timeout=30)
                if code == 0 and raw:
                    path.write_bytes(raw)
                    outputs.append({"step": idx, "code": code, "out": str(path)})
                else:
                    errors.append(f"step{idx}: 截屏失败 {err or '空数据'}")
            elif kind == "sleep":
                time.sleep(float(step.get("seconds") or 1))
        passed = not errors
        return {"passed": passed,
                "output": json.dumps(outputs, ensure_ascii=False)[:4000],
                "exit_code": 0 if passed else 1, "engine": self.engine,
                "evidence": {"platform": "android", "outputs": outputs, "errors": errors,
                             "screenshots": [o["out"] for o in outputs if str(o.get("out", "")).endswith(".png")]}}


class IOSDriver(BaseDriver):
    platform = "ios"
    label = "iOS 模拟器"
    engine = "ios-simctl"

    def available(self) -> tuple[bool, str]:
        if sys.platform != "darwin":
            return False, "iOS 模拟器需要 macOS"
        if not shutil.which("xcrun"):
            return False, "缺少 xcrun"
        code, out, _ = _exec(["xcrun", "simctl", "list", "devices", "booted"], timeout=15)
        if code != 0:
            return False, f"simctl 不可用：{out[:80]}"
        if "Booted" not in out:
            return False, "没有已启动的 iOS 模拟器（xcrun simctl boot <device>）"
        return True, ""

    def run(self, case, config: dict, run_id: int) -> dict:
        out_dir = _media_dir(f"run-{run_id}")
        outputs, errors = [], []
        for idx, step in enumerate(config.get("steps") or [], start=1):
            if not isinstance(step, dict):
                continue
            kind = step.get("action")
            if kind == "launch":
                bundle = str(step.get("bundle_id") or "")
                if not bundle:
                    errors.append(f"step{idx}: launch 缺少 bundle_id"); continue
                code, out, err = _exec(["xcrun", "simctl", "launch", "booted", bundle], timeout=60)
                outputs.append({"step": idx, "code": code, "out": out, "err": err})
                if code != 0:
                    errors.append(f"step{idx}: {err or out}")
            elif kind == "screenshot":
                path = out_dir / f"ios-{idx}.png"
                code, out, err = _exec(["xcrun", "simctl", "io", "booted", "screenshot", str(path)], timeout=30)
                outputs.append({"step": idx, "code": code, "out": str(path), "err": err})
                if code != 0:
                    errors.append(f"step{idx}: 截屏失败 {err}")
            elif kind == "sleep":
                time.sleep(float(step.get("seconds") or 1))
        passed = not errors
        return {"passed": passed,
                "output": json.dumps(outputs, ensure_ascii=False)[:4000],
                "exit_code": 0 if passed else 1, "engine": self.engine,
                "evidence": {"platform": "ios", "outputs": outputs, "errors": errors,
                             "screenshots": [o["out"] for o in outputs if str(o.get("out", "")).endswith(".png")]}}


class WindowsDriver(BaseDriver):
    platform = "windows"
    label = "Windows 桌面"
    engine = "winappdriver"

    def available(self) -> tuple[bool, str]:
        if sys.platform != "win32":
            return False, "当前主机不是 Windows"
        return False, "WinAppDriver 尚未接入（阶段 6 后续）"

    def run(self, case, config: dict, run_id: int) -> dict:
        return {"passed": False, "output": "Windows 驱动未实现", "exit_code": 2,
                "engine": self.engine, "evidence": {"error": "unsupported"}}


DRIVERS = {d.platform: d for d in (MacOSDriver(), WindowsDriver(), AndroidDriver(), IOSDriver())}


def driver_for(platform: str):
    return DRIVERS.get(platform)


def status() -> list[dict]:
    rows = []
    for platform, driver in DRIVERS.items():
        ok, reason = driver.available()
        rows.append({"platform": platform, "label": driver.label, "engine": driver.engine,
                     "available": ok, "reason": "" if ok else reason})
    return rows


def available_platforms() -> set[str]:
    return {row["platform"] for row in status() if row["available"]}
