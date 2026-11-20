"""平台执行驱动：真实执行桌面/移动自动化；驱动不可用就明确报不可用，绝不伪造结果。

驱动契约：
- available() -> (bool, reason)
- run(case, config, run_id) -> {passed, output, exit_code, engine, evidence}
"""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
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


# ---------------------------------------------------------------- CLI 执行策略
# 本地命令行驱动：不经 shell（shlex 解析成 argv 直传），因此管道/重定向/命令替换
# 这类元字符一律拒绝；首命令必须命中白名单（可用 EXECUTOR_CLI_ALLOW 扩展）。
CLI_ALLOW_DEFAULT = (
    "ls", "cat", "echo", "printf", "pwd", "head", "tail", "wc", "grep", "find",
    "sleep", "python", "python3", "pytest", "npm", "node", "npx", "git", "curl",
)
CLI_META_CHARS = frozenset("|&;<>$`\\\n\r\t\x00")
CLI_TIMEOUT_DEFAULT = 60.0
CLI_TIMEOUT_MAX = 600.0
CLI_OUTPUT_LIMIT = 8000


def cli_allowlist() -> set[str]:
    """默认白名单 + EXECUTOR_CLI_ALLOW（逗号分隔）扩展，调用时读取以便按项目覆盖。"""
    extra = os.environ.get("EXECUTOR_CLI_ALLOW", "")
    return set(CLI_ALLOW_DEFAULT) | {n.strip() for n in extra.split(",") if n.strip()}


def _cli_timeout(value) -> float:
    try:
        timeout = float(value) if value not in (None, "") else CLI_TIMEOUT_DEFAULT
    except (TypeError, ValueError):
        timeout = CLI_TIMEOUT_DEFAULT
    return max(0.05, min(timeout, CLI_TIMEOUT_MAX))


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return str(value)


def _cli_workdir(project) -> tuple[str, str]:
    """工作目录只允许「项目知识库 code_path」或本次运行新建的临时目录。"""
    if project is not None:
        try:
            from apps.projects import knowledge

            snap = knowledge.latest(project)
            sources = (snap.sources or {}) if snap is not None else {}
            raw = sources.get("code_path") if isinstance(sources, dict) else ""
            if isinstance(raw, str) and raw.strip():
                candidate = os.path.abspath(os.path.expanduser(raw.strip()))
                if os.path.isdir(candidate):
                    return candidate, "knowledge.code_path"
        except Exception:  # 知识库缺失/未迁移时退化为临时目录，不阻断执行
            pass
    return tempfile.mkdtemp(prefix="cli-run-"), "tempdir"


def _cli_policy_error(command, allow: set[str]) -> tuple[int, str] | None:
    """返回 (exit_code, reason) 表示拒绝；None 表示放行。"""
    if not isinstance(command, str) or not command.strip():
        return 2, '缺少 command：platform_run 需要 {"command": "..."}'
    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        return 2, f"command 无法解析为参数列表：{exc}"
    if not argv:
        return 2, "command 解析为空"
    for token in argv:
        bad = next((c for c in token if c in CLI_META_CHARS), "")
        if bad:
            return 126, (f"检测到 shell 元字符 {bad!r}（参数 {token!r}）：驱动不经 shell 执行，"
                         "禁止管道/重定向/命令替换/变量展开")
    head = argv[0]
    if "/" in head:
        return 126, f"首命令不允许带路径：{head!r}（只接受白名单里的命令名）"
    if head not in allow:
        return 126, (f"首命令 {head!r} 不在白名单；允许：{', '.join(sorted(allow))}；"
                     "可用环境变量 EXECUTOR_CLI_ALLOW=cmd1,cmd2 扩展")
    return None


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
    """Windows 桌面：WinAppDriver（JSON Wire 协议），可本机或远程地址。

    没有 Windows 执行机时 available() 返回 False 并给出明确原因；
    有 WinAppDriver 地址（WINAPPDRIVER_URL 或 config）时探测 /status。
    """
    platform = "windows"
    label = "Windows 桌面"
    engine = "winappdriver"

    def _base(self, config: dict | None = None) -> str:
        cfg = config or {}
        return str(cfg.get("winappdriver_url") or os.environ.get("WINAPPDRIVER_URL")
                   or "http://127.0.0.1:4723").rstrip("/")

    def available(self) -> tuple[bool, str]:
        import requests
        base = self._base()
        if sys.platform != "win32" and not os.environ.get("WINAPPDRIVER_URL"):
            return False, "当前主机不是 Windows；远程执行请设置 WINAPPDRIVER_URL"
        try:
            resp = requests.get(base + "/status", timeout=2)
            if resp.status_code < 500:
                return True, ""
            return False, f"WinAppDriver /status HTTP {resp.status_code}"
        except Exception as exc:
            return False, f"WinAppDriver 不可达（{base}）：{str(exc)[:100]}"

    def run(self, case, config: dict, run_id: int) -> dict:
        import base64
        import requests
        base = self._base(config)
        caps = {"app": config.get("app") or config.get("app_path") or ""}
        caps.update(config.get("capabilities") or {})
        timeout = float(config.get("timeout") or 30)
        out_dir = _media_dir(f"run-{run_id}")
        outputs, errors, shots = [], [], []
        session = ""
        try:
            resp = requests.post(base + "/session", json={"desiredCapabilities": caps}, timeout=timeout + 30)
            data = resp.json() if resp.content else {}
            if resp.status_code >= 400 or not data.get("sessionId"):
                raise RuntimeError(f"创建会话失败 HTTP {resp.status_code}: {str(data)[:200]}")
            session = str(data["sessionId"])
            for idx, step in enumerate(config.get("steps") or [], start=1):
                kind = step.get("action")
                if kind == "sleep":
                    time.sleep(float(step.get("seconds") or 1))
                    outputs.append({"step": idx, "action": kind}); continue
                if kind == "screenshot":
                    r = requests.get(f"{base}/session/{session}/screenshot", timeout=timeout)
                    r.raise_for_status()
                    path = out_dir / f"winapp-{idx}.png"
                    path.write_bytes(base64.b64decode((r.json() or {}).get("value") or ""))
                    shots.append(str(path)); outputs.append({"step": idx, "action": kind, "path": str(path)}); continue
                if kind in ("find_click", "find_send_keys"):
                    using = step.get("using") or "id"
                    r = requests.post(f"{base}/session/{session}/element",
                                      json={"using": using, "value": step.get("value")}, timeout=timeout)
                    r.raise_for_status()
                    value = (r.json() or {}).get("value") or {}
                    elem = str(value.get("ELEMENT") or value.get("element-6066-11e4-a52e-4f735466cecf") or "")
                    if not elem:
                        errors.append(f"step{idx}: 未找到元素"); continue
                    if kind == "find_click":
                        requests.post(f"{base}/session/{session}/element/{elem}/click", json={}, timeout=timeout).raise_for_status()
                    else:
                        text = str(step.get("text") or "")
                        requests.post(f"{base}/session/{session}/element/{elem}/value",
                                      json={"value": list(text)}, timeout=timeout).raise_for_status()
                    outputs.append({"step": idx, "action": kind, "using": using, "value": step.get("value")}); continue
                errors.append(f"step{idx}: 未知动作 {kind}")
        except Exception as exc:
            errors.append(str(exc)[:400])
        finally:
            if session:
                try:
                    requests.delete(f"{base}/session/{session}", timeout=10)
                except Exception:
                    pass
        passed = not errors
        return {"passed": passed, "output": json.dumps(outputs, ensure_ascii=False)[:4000],
                "exit_code": 0 if passed else 1, "engine": self.engine,
                "evidence": {"platform": "windows", "winappdriver_url": base, "session": session,
                             "outputs": outputs, "errors": errors, "screenshots": shots}}


class CLIDriver(BaseDriver):
    """本地命令行驱动：argv 直传（无 shell）、首命令白名单、cwd 受限、超时可控。

    config：{"command": "..."}；可选 {"expect_stdout": "...", "timeout": 60}。
    cwd 不由 config 指定，只取项目知识库 sources.code_path 或临时目录（执行后清理）。
    退出码：0 成功；124 超时；126 策略拒绝（白名单/元字符/带路径）；127 命令不存在。
    """
    platform = "cli"
    label = "本地命令行"
    engine = "cli-shlex"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def run(self, case, config: dict, run_id: int) -> dict:
        config = dict(config or {})
        command = config.get("command")
        expect = config.get("expect_stdout")
        started = time.monotonic()
        cwd, cwd_source = _cli_workdir(getattr(case, "project", None))
        evidence: dict = {
            "platform": self.platform, "engine": self.engine, "command": command,
            "cwd": cwd, "cwd_source": cwd_source, "exit_code": None,
            "stdout": "", "stderr": "", "timed_out": False,
        }
        if isinstance(expect, str) and expect:
            evidence["expect_stdout"] = expect
        timeout = _cli_timeout(config.get("timeout"))
        evidence["timeout_s"] = timeout

        denied = _cli_policy_error(command, cli_allowlist())
        if denied is not None:
            code, reason = denied
            evidence.update({"denied": True, "error": reason, "exit_code": code,
                             "duration_ms": int((time.monotonic() - started) * 1000)})
            self._cleanup(cwd_source, cwd)
            evidence["cwd_removed"] = cwd_source == "tempdir"
            return {"passed": False, "output": reason, "exit_code": code,
                    "engine": self.engine, "evidence": evidence}

        argv = shlex.split(command, posix=True)
        evidence["argv"] = argv
        exit_code, out, err, timed_out = None, "", "", False
        try:
            proc = subprocess.run(argv, cwd=cwd, capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL)
            exit_code, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
        except FileNotFoundError:
            exit_code, err = 127, f"命令不存在：{argv[0]}"
        except subprocess.TimeoutExpired as exc:
            timed_out, exit_code = True, 124
            out, err = _as_text(exc.stdout), _as_text(exc.stderr)
            err = f"{err}\n命令超时（{timeout:g}s）：{' '.join(argv[:3])}".strip()
        except OSError as exc:
            exit_code, err = 125, f"命令无法启动：{exc}"
        except Exception as exc:  # 驱动不把异常抛给调用方，按执行失败收口
            exit_code, err = 125, f"命令执行异常：{exc}"
        finally:
            duration_ms = int((time.monotonic() - started) * 1000)
            self._cleanup(cwd_source, cwd)

        expect_ok = not (isinstance(expect, str) and expect) or expect in out
        passed = exit_code == 0 and expect_ok and not timed_out
        evidence.update({
            "exit_code": exit_code, "stdout": out[:CLI_OUTPUT_LIMIT],
            "stderr": err[:CLI_OUTPUT_LIMIT], "timed_out": timed_out,
            "exit_code_ok": exit_code == 0, "expect_ok": expect_ok,
            "duration_ms": duration_ms,
            "stdout_truncated": len(out) > CLI_OUTPUT_LIMIT,
            "stderr_truncated": len(err) > CLI_OUTPUT_LIMIT,
            "cwd_removed": cwd_source == "tempdir",
        })
        try:
            log_path = _media_dir(f"run-{int(run_id or 0)}") / "cli-log.json"
            log_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
            evidence["log_path"] = str(log_path)
        except OSError:
            pass

        lines = [f"$ {' '.join(argv)}", f"cwd: {cwd}（{cwd_source}）",
                 f"exit_code: {exit_code}（{duration_ms}ms）"]
        if out:
            lines.append(f"stdout:\n{out[:2000]}")
        if err:
            lines.append(f"stderr:\n{err[:2000]}")
        if isinstance(expect, str) and expect and not expect_ok:
            lines.append(f"expect_stdout 未匹配：期望输出包含 {expect!r}")
        return {"passed": passed, "output": "\n".join(lines)[:6000],
                "exit_code": exit_code, "engine": self.engine, "evidence": evidence}

    @staticmethod
    def _cleanup(cwd_source: str, cwd: str) -> None:
        if cwd_source == "tempdir":
            shutil.rmtree(cwd, ignore_errors=True)


DRIVERS = {d.platform: d for d in (MacOSDriver(), WindowsDriver(), AndroidDriver(), IOSDriver(),
                                   CLIDriver())}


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
