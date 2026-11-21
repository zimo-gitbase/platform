"""平台直接执行被测项目（SUT）自己的单元/集成测试，与 JUnit 报告导入并存。

两条证据路径都必须说明「数字从哪来」：
- 平台执行（本模块）：在被测项目的知识库 ``sources.code_path`` 里用 subprocess 跑 SUT 自带
  测试命令，落 ``TestLevelRun(source="sut-run")``，report 里保留命令、退出码、输出尾部；
- 外部导入（apps.executions.testlevels）：只消费开发侧产出的 JUnit XML，落 source="junit"。

安全边界（不依赖外部沙箱，靠白名单 + 参数化调用 + 超时）：
- 命令用 ``shlex.split`` 拆成 argv 列表，``shell=False`` 执行，管道/重定向/命令串接无从生效；
- 原始字符串先做 shell 元字符黑名单拦截（; | & > < ` $ 换行），入口即拒绝，
  避免「看起来能跑、语义却不同」的命令串被当成一条命令执行；
- 首命令必须在白名单内（pytest/python/npm/npx/pnpm/yarn/go/mvn/gradle/jest/vitest），
  shell 解释器（sh/bash/zsh）、rm/curl 等不在白名单；
- 超时默认 600s，硬上限 900s；超时杀进程并把「超时」写进证据，不静默重试；
- 环境变量整体继承（PYTHONPATH 等保持原样，不清洗用户环境），只改工作目录，不改 PATH；
- ``junit_path`` 相对路径按 code_path 解析；文件不存在时退化为「只记录原始输出」，不臆造用例数。
"""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import time

DEFAULT_TIMEOUT = 600
MAX_TIMEOUT = 900
MAX_OUTPUT = 8000               # 输出尾部保留字数（避免 JSONField 无界膨胀）
LEVELS = ("unit", "integration", "maintainability", "portability")

_PYTEST_COV_RE = re.compile(r"(?m)^TOTAL\s+\d+\s+\d+(?:\s+\d+\s+\d+)?\s+(\d+(?:\.\d+)?)%")
_JEST_COV_RE = re.compile(r"(?m)^All files\s*\|\s*(\d+(?:\.\d+)?)\s*\|")
_GO_COV_RE = re.compile(r"coverage:\s*(\d+(?:\.\d+)?)%\s+of\s+statements", re.I)
_GENERIC_COV_RE = re.compile(r"(?:line|total|code)\s+coverage[:\s]+(\d+(?:\.\d+)?)%", re.I)
_JACOCO_LINE_RE = re.compile(r'<counter\s+type="LINE"\s+missed="(\d+)"\s+covered="(\d+)"')
_COBERTURA_RE = re.compile(r'<coverage[^>]+line-rate="([0-9.]+)"')


def parse_coverage_percentage(text: str | None) -> float | None:
    """从测试输出或 XML 报告中提取代码级覆盖率百分比（0.0 ~ 100.0）。未识别时返回 None。"""
    if not text or not isinstance(text, str):
        return None
    for regex in (_PYTEST_COV_RE, _JEST_COV_RE, _GO_COV_RE, _GENERIC_COV_RE):
        matches = regex.findall(text)
        if matches:
            try:
                val = float(matches[-1])
                if 0.0 <= val <= 100.0:
                    return round(val, 2)
            except (TypeError, ValueError):
                pass
    m_jacoco = _JACOCO_LINE_RE.findall(text)
    if m_jacoco:
        missed, covered = int(m_jacoco[-1][0]), int(m_jacoco[-1][1])
        if missed + covered > 0:
            return round(covered / (missed + covered) * 100.0, 2)
    m_cob = _COBERTURA_RE.search(text)
    if m_cob:
        try:
            rate = float(m_cob.group(1))
            return round(rate * 100.0 if rate <= 1.0 else rate, 2)
        except (TypeError, ValueError):
            pass
    return None
ALLOWED_HEAD = frozenset({
    "pytest", "python", "python3", "npm", "npx", "pnpm", "yarn",
    "go", "mvn", "gradle", "jest", "vitest",
})
# shell 元字符：命中即拒绝（这些字符在没有 shell 时是字面量，静默当参数会误导用户）
META_CHARS = (";", "|", "&", ">", "<", "`", "$", "\n", "\r")
# PATH 找不到时可用 ``python -m <module>`` 兜底的首命令
MODULE_FALLBACK = {"pytest": "pytest", "jest": "jest", "vitest": "vitest"}


# ------------------------------------------------------------------ 输入校验
def _knowledge_sources(project) -> dict:
    from apps.projects import knowledge

    snap = knowledge.latest(project)
    sources = (snap.sources or {}) if snap is not None else {}
    return sources if isinstance(sources, dict) else {}


def resolve_code_path(project) -> str:
    """取知识库 sources.code_path；缺失或不是目录一律 ValueError（消息可直接给 400）。"""
    sources = _knowledge_sources(project)
    raw = sources.get("code_path")
    path = raw.strip() if isinstance(raw, str) else ""
    if not path:
        raise ValueError("未配置代码路径：项目知识库 sources.code_path 为空，"
                         "请先构建知识库并指定被测代码目录")
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise ValueError(f"代码路径不存在或不是目录：{path}")
    return path


def normalize_timeout(timeout) -> int:
    """默认 600s，硬上限 900s；非法值 ValueError。"""
    if timeout is None:
        return DEFAULT_TIMEOUT
    try:
        value = int(timeout)
    except (TypeError, ValueError):
        raise ValueError(f"timeout 必须是整数秒：{timeout!r}") from None
    if value <= 0:
        raise ValueError(f"timeout 必须为正整数秒：{value}")
    return min(value, MAX_TIMEOUT)


def split_command(command) -> list[str]:
    """校验并拆分命令：拒绝元字符、拒绝非白名单首命令。返回 argv 列表。"""
    if not isinstance(command, str) or not command.strip():
        raise ValueError("command 必填，且必须是非空字符串")
    for ch in META_CHARS:
        if ch in command:
            shown = "换行" if ch in ("\n", "\r") else ch
            raise ValueError(f"command 含不允许的 shell 元字符（{shown}）；"
                             "只接受单个可执行命令及其参数，不接受管道/串接/重定向")
    try:
        argv = shlex.split(command, posix=True)
    except ValueError as exc:
        raise ValueError(f"command 无法解析：{exc}") from exc
    if not argv:
        raise ValueError("command 解析后为空")
    name = os.path.basename(argv[0])
    if name not in ALLOWED_HEAD:
        raise ValueError(f"命令 {name!r} 不在允许列表内：{'/'.join(sorted(ALLOWED_HEAD))}")
    return argv


def _script_usable(path: str) -> bool:
    """脚本入口是否真的能跑：shebang 解释器必须存在（venv 重建后常有指向旧版本的死入口）。"""
    try:
        with open(path, "rb") as fh:
            first = fh.readline(512)
    except OSError:
        return False
    if not first.startswith(b"#!"):
        return True
    try:
        line = first[2:].strip().decode("utf-8", "replace").split()
    except Exception:
        return False
    if not line:
        return False
    interp = line[0]
    return os.path.isfile(interp) and os.access(interp, os.X_OK)


def _resolve_executable(argv: list[str]) -> list[str]:
    """定位真正的可执行文件：项目 venv 同目录优先 → PATH → ``python -m <module>`` 兜底。"""
    head, name = argv[0], os.path.basename(argv[0])
    if os.path.isabs(head) or os.sep in head:
        if os.path.isfile(head) and os.access(head, os.X_OK) and _script_usable(head):
            return list(argv)
        raise ValueError(f"命令不可执行：{head}（文件不存在或入口脚本已失效）")
    candidates = [os.path.join(os.path.dirname(os.path.abspath(sys.executable)), name)]
    found = shutil.which(name)
    if found:
        candidates.append(found)
    for cand in candidates:
        if os.path.isfile(cand) and os.access(cand, os.X_OK) and _script_usable(cand):
            return [cand] + list(argv[1:])
    module = MODULE_FALLBACK.get(name)
    if module:
        return [sys.executable, "-m", module] + list(argv[1:])
    if name in ("python", "python3"):
        return [sys.executable] + list(argv[1:])
    raise ValueError(f"命令 {name!r} 在当前运行环境中不可用（PATH 未找到，且无模块兜底）")


def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _join_output(stdout: str, stderr: str) -> str:
    parts = [p for p in (stdout, stderr) if p]
    return "\n".join(parts)


# ------------------------------------------------------------------ 主流程
def run_sut_tests(project, level, command, user=None, timeout=None, junit_path=None) -> dict:
    """在 SUT 代码目录执行其自带测试，落 TestLevelRun(source="sut-run")，返回执行摘要。

    返回 {passed, exit_code, output, duration_ms, command}，另附 run_id/level/total 等辅助字段。
    参数非法或环境缺失一律 ValueError（接口层直接 400）。
    """
    from apps.executions import testlevels
    from .models import TestLevelRun

    if project is None:
        raise ValueError("缺少项目，无法执行 SUT 测试")
    code = level.strip() if isinstance(level, str) else ""
    if code not in LEVELS:
        raise ValueError(f"未知测试级别：{level!r}；可选 {'/'.join(LEVELS)}（单元/集成）")

    root = resolve_code_path(project)
    argv = split_command(command)
    limit = normalize_timeout(timeout)
    exec_argv = _resolve_executable(argv)

    env = os.environ.copy()      # 继承用户环境：PYTHONPATH / 虚拟环境变量原样保留
    started = time.monotonic()
    timed_out = False
    try:
        proc = subprocess.run(exec_argv, cwd=root, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=limit, env=env)
        exit_code = proc.returncode
        stdout, stderr = _as_text(proc.stdout), _as_text(proc.stderr)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        exit_code = -1
        stdout, stderr = _as_text(exc.stdout), _as_text(exc.stderr)
        stderr += f"\n[平台] 命令超过 {limit}s 未结束，已终止（超时上限 {MAX_TIMEOUT}s）"
    except OSError as exc:
        raise ValueError(f"命令无法执行：{exc}") from exc
    duration_ms = int((time.monotonic() - started) * 1000)
    output = _join_output(stdout, stderr)[-MAX_OUTPUT:]

    junit, jpath = None, ""
    if isinstance(junit_path, str) and junit_path.strip():
        jpath = junit_path.strip()
        if not os.path.isabs(jpath):
            jpath = os.path.join(root, jpath)
        if os.path.isfile(jpath):
            try:
                with open(jpath, "r", encoding="utf-8", errors="replace") as fh:
                    junit = testlevels.parse_junit(fh.read())
            except ValueError:
                raise
            except OSError as exc:
                raise ValueError(f"junit_path 读取失败：{exc}") from exc
        else:
            jpath = ""           # 不存在：不自动查找其它产物，退化为只记录原始输出

    created_by = user if getattr(user, "pk", None) else None
    coverage_pct = parse_coverage_percentage(output)
    if junit:
        report = dict(junit["report"])
        if coverage_pct is None:
            coverage_pct = report.get("coverage_pct")
        report.update({"source": "sut-run", "command": command, "exit_code": exit_code,
                       "output": output, "duration_ms": duration_ms,
                       "junit_path": jpath, "timed_out": timed_out,
                       "coverage_pct": coverage_pct})
        run = TestLevelRun.objects.create(
            project=project, level=code, source="sut-run",
            total=junit["total"], passed=junit["passed"], failed=junit["failed"],
            skipped=junit["skipped"], duration_ms=junit["duration_ms"],
            report=report, created_by=created_by,
        )
        passed = junit["failed"] == 0 and exit_code == 0 and not timed_out
    else:
        run = TestLevelRun.objects.create(
            project=project, level=code, source="sut-run",
            total=0, passed=0, failed=0, skipped=0, duration_ms=0,
            report={"output": output, "exit_code": exit_code, "command": command,
                    "duration_ms": duration_ms, "timed_out": timed_out,
                    "coverage_pct": coverage_pct},
            created_by=created_by,
        )
        passed = exit_code == 0 and not timed_out

    return {
        "run_id": run.id, "level": code, "passed": passed,
        "exit_code": exit_code, "output": output,
        "duration_ms": duration_ms, "command": command,
        "total": run.total, "passed_cases": run.passed, "failed_cases": run.failed,
        "skipped": run.skipped, "junit_parsed": bool(junit), "junit_path": jpath,
        "timed_out": timed_out, "coverage_pct": coverage_pct,
    }
