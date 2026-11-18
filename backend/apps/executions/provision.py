"""环境自动补齐：缺什么补什么（Steven 决策 2026-11-13）。

范围：执行侧 Python 依赖（pytest/requests/playwright）与 Playwright Chromium 浏览器。
只往当前后端 Python 环境里装，不动系统、不动被测项目。所有步骤留日志返回前端展示。
"""
from __future__ import annotations
import glob, importlib.util, os, subprocess, sys

PIP_PACKAGES = {"pytest": "pytest", "requests": "requests", "playwright": "playwright"}

def _browser_installed() -> bool:
    roots = [os.path.expanduser("~/.cache/ms-playwright"),            # Linux 默认路径
             os.path.expanduser("~/Library/Caches/ms-playwright"),   # macOS 默认路径
             os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")]
    return any(glob.glob(os.path.join(r, "chromium*")) for r in roots if r)

def status() -> dict:
    return {
        "python": sys.version.split()[0],
        "pytest": importlib.util.find_spec("pytest") is not None,
        "requests": importlib.util.find_spec("requests") is not None,
        "playwright": importlib.util.find_spec("playwright") is not None,
        "chromium": _browser_installed(),
    }

def _run(cmd: list[str], timeout: int = 600) -> tuple[bool, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        tail = (proc.stdout or "")[-400:] + (proc.stderr or "")[-400:]
        return proc.returncode == 0, tail.strip()
    except subprocess.TimeoutExpired:
        return False, f"超时 {timeout}s"
    except OSError as exc:
        return False, str(exc)

def provision(dry_run: bool = False) -> dict:
    """补齐缺失项，返回每一步的结果。dry_run 只报计划不执行。"""
    steps = []
    st = status()
    missing = [pkg for mod, pkg in PIP_PACKAGES.items() if not st[mod]]
    if missing:
        if dry_run:
            steps.append({"name": f"安装 Python 依赖 {missing}", "ok": True, "detail": "计划安装（dry_run 未执行）"})
        else:
            ok, out = _run([sys.executable, "-m", "pip", "install", *missing])
            steps.append({"name": f"安装 Python 依赖 {missing}", "ok": ok, "detail": out[-300:]})
            st = status()
    else:
        steps.append({"name": "Python 依赖（pytest/requests/playwright）", "ok": True, "detail": "已齐全"})
    if st["playwright"] and not st["chromium"]:
        if dry_run:
            steps.append({"name": "安装 Chromium 浏览器（Playwright）", "ok": True, "detail": "计划安装（dry_run 未执行）"})
        else:
            ok, out = _run([sys.executable, "-m", "playwright", "install", "chromium"])
            steps.append({"name": "安装 Chromium 浏览器（Playwright）", "ok": ok, "detail": out[-300:]})
    elif st["chromium"]:
        steps.append({"name": "Chromium 浏览器", "ok": True, "detail": "已安装"})
    else:
        steps.append({"name": "Chromium 浏览器", "ok": False, "detail": "playwright 未就绪，无法安装浏览器"})
    return {"steps": steps, "status": status(), "all_ok": all(s["ok"] for s in steps)}

def autofix_enabled() -> bool:
    return os.environ.get("PLATFORM_AUTOFIX", "") == "1"
