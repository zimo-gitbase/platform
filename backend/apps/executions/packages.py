"""安装/升级检查：安装包存在性、大小、sha256 与（仅 macOS）代码签名/公证。

设计原则：**不伪造结果**。
- 文件缺失、读不动、参数非法 → ``error``（环境/输入问题，不是断言不通过）；
- 文件存在但大小/sha256/签名校验不通过 → ``fail``；
- 非 darwin 平台不跑 codesign/spctl，明确回 ``codesign_supported=False``，
  不把"没校验"当成"签名正常"。
- macOS 上 ``codesign`` / ``spctl`` 本身不存在或执行异常 → ``error``。

返回结构::

    {"passed": bool,
     "error": str,            # 非空表示无法完成校验（error），passed=False
     "message": str,          # fail 时的人话原因
     "detail": {"path", "size", "sha256", "expected",
                "codesign": {"supported", "checked", "passed", "commander",
                             "commands": [{"cmd", "returncode", "output"}],
                             "error", "message"}}}
"""
from __future__ import annotations

import hashlib
import platform
import shutil
import subprocess
from pathlib import Path

_HEX = set("0123456789abcdef")
_CHUNK = 1024 * 1024


def file_sha256(path: str | Path) -> str:
    """分块计算 sha256，避免大安装包一次性读进内存。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_expected(expected: str | None) -> str:
    if expected is None:
        return ""
    value = str(expected).strip().lower()
    if not value:
        return ""
    if len(value) != 64 or not set(value) <= _HEX:
        raise ValueError(f"expected_sha256 不是合法 sha256（需 64 位十六进制）：{expected!r}")
    return value


def _run(cmd: list[str], timeout: float = 120.0) -> dict:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return {"cmd": " ".join(cmd), "returncode": proc.returncode, "output": output[:2000]}


def _codesign_base() -> dict:
    return {"supported": False, "checked": False, "passed": None, "commander": "",
            "commands": [], "error": "", "message": ""}


def _check_codesign(path: Path) -> dict:
    """仅在 macOS 上执行；返回 detail.codesign。"""
    info = _codesign_base()
    info["commander"] = platform.system()
    if platform.system() != "Darwin":
        info["message"] = f"非 macOS（{platform.system() or 'unknown'}），未校验签名"
        return info
    info["supported"] = True
    missing = [tool for tool in ("codesign", "spctl") if shutil.which(tool) is None]
    if missing:
        info["error"] = f"缺少签名校验工具：{', '.join(missing)}（需安装 Xcode Command Line Tools）"
        return info

    info["checked"] = True
    steps = [
        ["codesign", "--verify", "--deep", "--strict", str(path)],
        ["spctl", "--assess", "--type", "execute", str(path)],
    ]
    failures = []
    for cmd in steps:
        try:
            out = _run(cmd)
        except (OSError, subprocess.SubprocessError) as exc:
            info["error"] = f"{cmd[0]} 执行失败：{exc}"
            info["passed"] = False
            return info
        info["commands"].append(out)
        if out["returncode"] != 0:
            failures.append(out)
    info["passed"] = not failures
    if failures:
        info["message"] = "；".join(f"{f['cmd']} 退出码 {f['returncode']}" for f in failures)
    return info


def verify_package(path, expected_sha256=None, check_codesign=False) -> dict:
    """校验安装包。见模块注释：error=没法验，fail=验了不通过。"""
    detail = {"path": str(path or ""), "size": 0, "sha256": "", "expected": "",
              "codesign": _codesign_base()}
    result = {"passed": False, "error": "", "message": "", "detail": detail}

    try:
        expected = _normalize_expected(expected_sha256)
    except ValueError as exc:
        result["error"] = str(exc)
        detail["codesign"]["message"] = "未校验签名（参数错误）"
        return result
    detail["expected"] = expected

    if not str(path or "").strip():
        result["error"] = "未提供安装包路径（config.path）"
        detail["codesign"]["message"] = "未校验签名（路径缺失）"
        return result

    target = Path(path)
    if not target.exists():
        result["error"] = f"安装包不存在：{target}"
        detail["codesign"]["message"] = "未校验签名（文件缺失）"
        return result
    if not target.is_file():
        result["error"] = f"路径不是文件：{target}"
        detail["codesign"]["message"] = "未校验签名（不是文件）"
        return result

    try:
        detail["size"] = target.stat().st_size
        detail["sha256"] = file_sha256(target)
    except OSError as exc:
        result["error"] = f"读取安装包失败：{exc}"
        detail["codesign"]["message"] = "未校验签名（读取失败）"
        return result

    problems = []
    if detail["size"] <= 0:
        problems.append("安装包为空（0 字节）")
    if expected and detail["sha256"] != expected:
        problems.append(f"sha256 不匹配：实际 {detail['sha256']}，期望 {expected}")

    if check_codesign:
        detail["codesign"] = _check_codesign(target)
        if detail["codesign"]["error"]:
            result["error"] = detail["codesign"]["error"]
            result["message"] = "；".join(problems)
            return result
        if detail["codesign"]["checked"] and not detail["codesign"]["passed"]:
            problems.append(f"代码签名/公证校验未通过：{detail['codesign'].get('message', '')}".rstrip("："))

    if problems:
        result["message"] = "；".join(problems)
        return result

    result["passed"] = True
    return result
