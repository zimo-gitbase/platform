"""日志断言：在被测服务日志里找证据（错误、异常、关键字），只读尾部。"""
from __future__ import annotations

import os
import re


def allowed_log_path(project, path: str) -> bool:
    """限制日志读取范围：项目代码目录或 PLATFORM_LOG_DIRS（os.pathsep 分隔）。

    防止成员通过 /log-check 读取服务器任意文件（如 /etc/passwd）。
    """
    import os
    from pathlib import Path
    target = Path(path or "").expanduser().resolve()
    if not target.exists() or not target.is_file():
        return False
    roots = []
    try:
        from apps.projects.models import ProjectKnowledge
        snap = ProjectKnowledge.objects.filter(project=project).first()
        code_path = ((snap.sources or {}).get("code_path") if snap else "") or ""
        if code_path:
            roots.append(Path(code_path).expanduser())
    except Exception:
        pass
    for extra in os.environ.get("PLATFORM_LOG_DIRS", "").split(os.pathsep):
        if extra.strip():
            roots.append(Path(extra.strip()).expanduser())
    for root in roots:
        try:
            target.relative_to(root.resolve())
            return True
        except (ValueError, OSError):
            continue
    return False


def check_log(path: str, patterns: list[str], *, tail_bytes: int = 2 * 1024 * 1024,
              max_hits: int = 200) -> dict:
    path = (path or "").strip()
    if not path or not os.path.isfile(path):
        raise ValueError(f"日志文件不存在：{path}")
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > tail_bytes:
            fh.seek(size - tail_bytes)
        text = fh.read().decode("utf-8", errors="replace")
    results = []
    for pat in patterns or []:
        try:
            regex = re.compile(str(pat))
        except re.error as exc:
            results.append({"pattern": pat, "error": f"正则非法：{exc}", "hits": []})
            continue
        hits = []
        for i, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                hits.append({"line": i, "text": line.strip()[:300]})
                if len(hits) >= max_hits:
                    break
        results.append({"pattern": pat, "count": len(hits), "hits": hits[:20]})
    return {"path": path, "size": size, "tail_bytes": min(size, tail_bytes), "results": results}
