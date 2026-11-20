"""环境自检：告诉用户“缺什么、怎么装、装完怎么复检”，不自动安装。"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys

DOC_LINKS = {
    "android": ["https://developer.android.com/tools/adb"],
    "ios": ["https://developer.apple.com/documentation/xcode/simulator"],
    "windows": ["https://github.com/microsoft/WinAppDriver"],
    "appium": ["https://appium.io/docs/en/latest/quickstart/"],
}

INSTRUCTIONS = {
    "android": {
        "darwin": ["brew install --cask android-platform-tools", "adb devices", "启动 Android 模拟器或连接真机后重新检测"],
        "linux": ["sudo apt install android-tools-adb", "adb devices"],
        "windows": ["下载 Android SDK Platform-Tools 并加入 PATH", "adb devices"],
    },
    "ios": {
        "darwin": ["xcode-select --install（如未安装 Xcode）", "open -a Simulator", "xcrun simctl list devices booted"],
        "linux": ["iOS 模拟器需要 macOS；真机测试请使用远程 Mac 或设备云"],
        "windows": ["iOS 需要 macOS 或设备云（BrowserStack/Sauce Labs）"],
    },
    "windows": {
        "darwin": ["准备一台 Windows 执行机（VM/云主机）", "在 Windows 上安装 WinAppDriver 或 Appium", "把执行地址接入平台（阶段 6 后续）"],
        "linux": ["同 macOS：需要 Windows 执行机"],
        "windows": ["安装 WinAppDriver：https://github.com/microsoft/WinAppDriver/releases", "启动 WinAppDriver.exe"],
    },
    "macos": {
        "darwin": ["系统自带 osascript/screencapture；首次自动化需在 系统设置→隐私与安全性 授权辅助功能/屏幕录制"],
        "linux": ["macOS 应用测试需要一台 Mac 执行机"],
        "windows": ["macOS 应用测试需要一台 Mac 执行机"],
    },
    "appium": {
        "darwin": ["npm i -g appium", "appium driver install uiautomator2 xcuitest", "appium（默认 http://127.0.0.1:4723）"],
        "linux": ["npm i -g appium", "appium driver install uiautomator2", "appium"],
        "windows": ["npm i -g appium", "appium driver install uiautomator2", "appium"],
    },
}


def _run(cmd: list[str], timeout: int = 8) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or proc.stderr).strip()
    except FileNotFoundError:
        return 127, "命令不存在"
    except subprocess.TimeoutExpired:
        return 124, "超时"


def _os_key() -> str:
    return "darwin" if sys.platform == "darwin" else ("windows" if sys.platform == "win32" else "linux")


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": ok, "detail": detail}


def _macos() -> dict:
    checks = []
    for tool in ("osascript", "screencapture", "open"):
        path = shutil.which(tool)
        checks.append(_check(tool, bool(path), path or "未安装/不在 PATH"))
    available = all(c["ok"] for c in checks)
    return {"platform": "macos", "label": "macOS 桌面", "available": available,
            "reason": "" if available else "缺少 osascript/screencapture（或不在 PATH）",
            "checks": checks}


def _android() -> dict:
    checks = []
    adb = shutil.which("adb")
    checks.append(_check("adb", bool(adb), adb or "未安装（Android SDK platform-tools）"))
    devices = []
    if adb:
        code, out = _run(["adb", "devices"], 10)
        devices = [line.split()[0] for line in out.splitlines()[1:] if line.strip().endswith("device")]
        checks.append(_check("已连接设备/模拟器", bool(devices), "、".join(devices) or "未发现 device 状态的设备"))
    available = bool(adb) and bool(devices)
    return {"platform": "android", "label": "Android 设备/模拟器", "available": available,
            "reason": "" if available else ("缺少 adb" if not adb else "没有已连接设备"),
            "checks": checks}


def _ios() -> dict:
    checks = []
    if sys.platform != "darwin":
        return {"platform": "ios", "label": "iOS 模拟器", "available": False,
                "reason": "iOS 模拟器需要 macOS 执行机", "checks": [_check("macOS 主机", False, "当前不是 macOS")]}
    xcrun = shutil.which("xcrun")
    checks.append(_check("xcrun", bool(xcrun), xcrun or "未安装 Xcode Command Line Tools"))
    booted = []
    if xcrun:
        code, out = _run(["xcrun", "simctl", "list", "devices", "booted"], 15)
        booted = [line.split("(")[0].strip() for line in out.splitlines() if "Booted" in line]
        checks.append(_check("已启动模拟器", bool(booted), "、".join(booted) or "没有 Booted 设备（open -a Simulator）"))
    available = bool(xcrun) and bool(booted)
    return {"platform": "ios", "label": "iOS 模拟器", "available": available,
            "reason": "" if available else ("缺少 xcrun" if not xcrun else "没有已启动模拟器"),
            "checks": checks}


def _windows() -> dict:
    is_win = sys.platform == "win32"
    checks = [_check("Windows 执行机", is_win, "当前主机不是 Windows" if not is_win else "Windows"),
              _check("WinAppDriver", False, "尚未接入（阶段 6 后续）")]
    return {"platform": "windows", "label": "Windows 桌面", "available": False,
            "reason": "当前主机不是 Windows" if not is_win else "WinAppDriver 尚未接入",
            "checks": checks}


def _appium() -> dict:
    url = os.environ.get("APPIUM_URL", "http://127.0.0.1:4723")
    host, port = "127.0.0.1", 4723
    try:
        from urllib.parse import urlparse
        u = urlparse(url)
        host, port = u.hostname or host, u.port or port
    except Exception:
        pass
    ok = False
    detail = f"未连接（{url}）"
    try:
        with socket.create_connection((host, port), timeout=1.5):
            ok, detail = True, f"可连接 {url}"
    except OSError as exc:
        detail = f"连接失败：{exc}"
    return {"platform": "appium", "label": "Appium（可选，统一移动/桌面）", "available": ok,
            "reason": "" if ok else "Appium 未运行（可选）", "checks": [_check("Appium Server", ok, detail)]}


def check_all() -> dict:
    rows = [_macos(), _android(), _ios(), _windows(), _appium()]
    os_key = _os_key()
    for row in rows:
        row["instructions"] = INSTRUCTIONS.get(row["platform"], {}).get(os_key) or \
                              INSTRUCTIONS.get(row["platform"], {}).get("darwin") or []
        row["docs"] = DOC_LINKS.get(row["platform"], [])
        row["os"] = os_key
    return {"generated_at": __import__("django.utils.timezone", fromlist=["now"]).now().isoformat(),
            "os": os_key, "platforms": rows,
            "summary": {"available": [r["platform"] for r in rows if r["available"]],
                        "unavailable": [r["platform"] for r in rows if not r["available"]]}}
