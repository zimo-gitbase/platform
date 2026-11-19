"""引擎二进制统一查找：环境变量（设置即权威）→ platform/tools/<子目录>/ →
后端 venv/bin（含 sys.executable 所在目录）→ 系统 PATH。

背景（2026-11-19 验收 R62/改进 4）：原来各域各自用 shutil.which 找引擎，
which 不含后端 venv/bin，按文档 pip 装进 venv 仍提示“未找到”。
此后新增引擎查找一律走 find_engine，不再各写一套。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def _project_root() -> Path:
    """平台根目录：本文件在 backend/apps/core/ 下，向上三级。"""
    return Path(__file__).resolve().parents[3]


def venv_bin_dir() -> str:
    """后端 venv 的 bin 目录（Linux/Mac 约定），供他处复用。"""
    return str(_project_root() / "backend" / ".venv" / "bin")


def _is_executable_file(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def _candidate(path: Path) -> str | None:
    """候选路径：本身可执行则返回，否则试同名 .exe（Windows 约定）。"""
    if _is_executable_file(path):
        return str(path)
    exe = path.with_name(path.name + ".exe")
    if _is_executable_file(exe):
        return str(exe)
    return None


def find_engine(env_name: str | None, name: str, tools_subdir: str) -> str | None:
    """按统一顺序找一个引擎二进制，返回绝对路径字符串或 None。

    env_name：环境变量名（如 "K6_BIN"）；设置了就以它为准——值须为存在且
    可执行的文件，否则视为未找到（不再继续往下找）。未设置时依次查
    platform/tools/<tools_subdir>/<name>、后端 venv/bin/<name>、
    sys.executable 所在目录的 <name>，最后回退 shutil.which(name)。
    """
    if env_name and env_name in os.environ:
        # 环境变量一旦设置即权威：值须为存在且可执行的文件，否则视为未找到，
        # 不再继续往下找（与各域旧版 find_* 的行为一致）。
        value = os.environ[env_name]
        return _candidate(Path(value).expanduser()) if value else None
    root = _project_root()
    found = _candidate(root / "tools" / tools_subdir / name)
    if found:
        return found
    found = _candidate(root / "backend" / ".venv" / "bin" / name)
    if found:
        return found
    # sys.executable 所在目录：venv 下的 python 是指向系统解释器的符号链接，
    # 必须用未 resolve 的父目录才是 venv/bin；resolve 后的父目录也顺带一试。
    exe_path = Path(sys.executable)
    for parent in (exe_path.parent, exe_path.resolve().parent):
        found = _candidate(parent / name)
        if found:
            return found
    which = shutil.which(name)
    return which
