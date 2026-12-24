"""项目代码仓库源管理：本地目录安全校验、GitHub（含私有仓库）加密凭据浅克隆、Git 历史/共变/热点挖掘。

安全不变量：
- 私人仓库 Token 仅以 EncryptedTextField 加密落库，绝不出现在 URL、argv、日志或接口返回值中；
- 克隆/探测通过临时目录内 0700 的 GIT_ASKPASS 脚本读取环境变量传参，执行完立即销毁；
- 全程禁用 shell=True、强制 GIT_TERMINAL_PROMPT=0、拒绝 file:// / ext:: / 参数注入；
- 对本地项目严格只读，绝不向被测仓库写入任何文件。
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

from django.conf import settings
from django.utils import timezone

REPO_CACHE_ROOT = Path(settings.BASE_DIR) / ".repo_cache"
SAFE_BRANCH_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,120}$")
FIX_COMMIT_RE = re.compile(r"\b(fix|bug|hotfix|revert|crash|error|regression|patch)\b|修复|修正|回滚|崩|异常|漏", re.IGNORECASE)


def mask_token(token: str) -> str:
    """返回值脱敏：不暴露真实 Token，仅告知是否已配置。"""
    raw = str(token or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••"
    return f"{raw[:4]}••••{raw[-4:]}"


def scrub_secret(text: str, secret: str) -> str:
    """从错误输出中抹除敏感凭据。"""
    out = str(text or "")
    if secret:
        out = out.replace(secret, "***")
    # 同时抹除任何嵌入 https://user:token@host 的凭据段
    return re.sub(r"(https?://)([^/@\s]+@)", r"\1***@", out)


def validate_and_sanitize_github_url(raw_url: str) -> tuple[str, str]:
    """校验并规范化 GitHub/HTTPS Git 仓库地址。返回 (sanitized_url, error)。"""
    url = str(raw_url or "").strip()
    if not url:
        return "", "仓库地址不能为空"
    if "\x00" in url or url.startswith("-"):
        return "", "仓库地址包含非法字符"
    # 兼容 git@github.com:owner/repo.git -> https://github.com/owner/repo.git（统一走可控 HTTPS + PAT）
    ssh_match = re.match(r"^git@([^:\s]+):([^/\s]+/[^\s]+?)(?:\.git)?$", url)
    if ssh_match:
        host, slug = ssh_match.group(1).lower(), ssh_match.group(2).rstrip("/")
        if host != "github.com":
            return "", "SSH 格式目前仅支持自动转换为 GitHub HTTPS 地址，请直接填写 https:// 地址"
        url = f"https://github.com/{slug}.git"

    parsed = urlparse(url)
    if parsed.scheme != "https":
        return "", "远程仓库仅支持 HTTPS 地址（如 https://github.com/owner/repo.git），禁止 file:// / ext:: / http://"
    host = (parsed.hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "169.254.169.254"):
        return "", "远程 Git 地址不能指向本机或元数据地址，本地项目请选择「本地目录」"
    if ".." in parsed.path or not parsed.path.strip("/"):
        return "", "仓库路径无效，格式应为 https://github.com/<owner>/<repo>"
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return "", "仓库地址缺少 owner/repo 路径段"
    # 剥离用户误粘进 URL 的 user:token@
    clean_netloc = host + (f":{parsed.port}" if parsed.port else "")
    clean_path = "/" + "/".join(parts)
    if not clean_path.endswith(".git"):
        clean_path = clean_path.rstrip("/") + ".git"
    sanitized = urlunparse(("https", clean_netloc, clean_path, "", "", ""))
    return sanitized, ""


def validate_branch(branch: str) -> tuple[str, str]:
    b = str(branch or "").strip()
    if not b:
        return "", ""
    if b.startswith("-") or ".." in b or not SAFE_BRANCH_RE.match(b):
        return "", "分支名称包含非法字符"
    return b, ""


def validate_subpath(subpath: str) -> tuple[str, str]:
    raw = str(subpath or "").strip().replace("\\", "/").strip("/")
    if not raw:
        return "", ""
    if "\x00" in raw or any(seg in ("..", ".") for seg in raw.split("/")):
        return "", "子目录不能包含 .. 或非法路径段"
    return raw, ""


def validate_local_path(raw_path: str, subpath: str = "") -> tuple[Path | None, str]:
    """校验本地项目目录可读且未越界。"""
    text = str(raw_path or "").strip()
    if not text:
        return None, "本地项目路径不能为空"
    if "\x00" in text:
        return None, "本地路径包含非法字符"
    try:
        base = Path(text).expanduser().resolve()
    except OSError as exc:
        return None, f"无法解析本地路径：{exc}"
    if not base.exists():
        return None, f"本地路径不存在：{base}"
    if not base.is_dir():
        return None, f"本地路径不是目录：{base}"
    clean_sub, sub_err = validate_subpath(subpath)
    if sub_err:
        return None, sub_err
    if clean_sub:
        target = (base / clean_sub).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            return None, "子目录越界，必须位于本地项目目录内"
        if not target.exists() or not target.is_dir():
            return None, f"子目录不存在：{clean_sub}"
        return target, ""
    return base, ""


def _run_git_with_token(args: list[str], token: str = "", cwd: Path | None = None, timeout: int = 90) -> subprocess.CompletedProcess:
    """安全调用 git：Token 走临时 0700 GIT_ASKPASS + env，绝不进 argv 或 .git/config。"""
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["LC_ALL"] = "C"

    tmp_dir: tempfile.TemporaryDirectory | None = None
    try:
        if token:
            tmp_dir = tempfile.TemporaryDirectory(prefix="pf-askpass-")
            script = Path(tmp_dir.name) / "askpass.sh"
            script.write_text(
                "#!/bin/sh\n"
                'case "$1" in\n'
                '  *Username*|*username*) echo "x-access-token" ;;\n'
                '  *) printf "%s\\n" "$PLATFORM_GIT_TOKEN" ;;\n'
                "esac\n",
                encoding="utf-8",
            )
            os.chmod(script, stat.S_IRWXU)
            env["GIT_ASKPASS"] = str(script)
            env["PLATFORM_GIT_TOKEN"] = token
        return subprocess.run(
            ["git", *args],
            cwd=str(cwd) if cwd else None,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


def _cache_dir_for_source(source) -> Path:
    return REPO_CACHE_ROOT / f"proj_{source.project_id}" / f"src_{source.id}"


def test_source_connectivity(source) -> dict[str, Any]:
    """探测仓库源是否可用：本地目录校验可读性；GitHub 仓库使用 ls-remote 探测（含私有仓库鉴权）。"""
    if source.source_type == "local":
        root, err = validate_local_path(source.local_path, source.subpath)
        if err or root is None:
            return {"ok": False, "error": err}
        git_sha = ""
        branch = ""
        if (root / ".git").exists() or (Path(source.local_path).expanduser().resolve() / ".git").exists():
            r_sha = _run_git_with_token(["-C", str(root), "rev-parse", "--short", "HEAD"], timeout=10)
            if r_sha.returncode == 0:
                git_sha = r_sha.stdout.strip()
            r_br = _run_git_with_token(["-C", str(root), "rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
            if r_br.returncode == 0:
                branch = r_br.stdout.strip()
        sample_count = 0
        for p in root.rglob("*"):
            if any(seg in ("node_modules", ".git", ".venv", "__pycache__", "dist", "build") for seg in p.parts):
                continue
            if p.is_file():
                sample_count += 1
                if sample_count >= 500:
                    break
        return {
            "ok": True,
            "source_type": "local",
            "resolved_path": str(root),
            "sample_files": sample_count,
            "commit_sha": git_sha,
            "branch": branch,
        }

    # GitHub 远程
    url, err = validate_and_sanitize_github_url(source.repo_url)
    if err:
        return {"ok": False, "error": err}
    branch, b_err = validate_branch(source.branch)
    if b_err:
        return {"ok": False, "error": b_err}
    token = str(source.access_token or "").strip()
    args = ["ls-remote", "--heads", "--", url]
    if branch:
        args.append(branch)
    try:
        proc = _run_git_with_token(args, token=token, timeout=25)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "连接 GitHub 仓库超时（25s），请检查网络或代理"}
    if proc.returncode != 0:
        msg = scrub_secret((proc.stderr or proc.stdout or "鉴权或网络失败").strip(), token)[:300]
        if "Authentication failed" in msg or "could not read Username" in msg or "403" in msg or "Repository not found" in msg:
            msg = f"无法访问仓库（若为私有仓库，请填写有效的 GitHub PAT / read repo Token）：{msg}"
        return {"ok": False, "error": msg}
    lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
    branches = [ln.split("refs/heads/", 1)[1] for ln in lines if "refs/heads/" in ln]
    if branch and branch not in branches:
        return {"ok": False, "error": f"仓库可访问，但未找到分支「{branch}」", "branches": branches[:30]}
    sha = lines[0].split()[0][:12] if lines else ""
    return {
        "ok": True,
        "source_type": "github",
        "repo_url": url,
        "branches": branches[:30],
        "commit_sha": sha,
    }


def materialize_source(source, *, force_refresh: bool = False) -> tuple[Path | None, dict[str, Any]]:
    """将仓库源物化为本地只读目录：local 直接返回校验路径；github 浅克隆/拉取到受管缓存目录。"""
    meta: dict[str, Any] = {
        "source_id": source.id,
        "name": source.name or source.role,
        "role": source.role,
        "source_type": source.source_type,
        "display_ref": source.repo_url if source.source_type == "github" else source.local_path,
        "branch": source.branch or "",
        "subpath": source.subpath or "",
        "commit_sha": "",
    }
    if source.source_type == "local":
        root, err = validate_local_path(source.local_path, source.subpath)
        if err or root is None:
            source.last_error = err
            source.save(update_fields=["last_error", "updated_at"])
            return None, {**meta, "error": err}
        git_root = Path(source.local_path).expanduser().resolve()
        if (git_root / ".git").exists():
            r_sha = _run_git_with_token(["-C", str(git_root), "rev-parse", "--short", "HEAD"], timeout=10)
            if r_sha.returncode == 0:
                meta["commit_sha"] = r_sha.stdout.strip()
        source.last_commit_sha = meta["commit_sha"]
        source.last_synced_at = timezone.now()
        source.last_error = ""
        source.save(update_fields=["last_commit_sha", "last_synced_at", "last_error", "updated_at"])
        meta["git_root"] = str(git_root)
        meta["resolved_path"] = str(root)
        return root, meta

    url, err = validate_and_sanitize_github_url(source.repo_url)
    if err:
        source.last_error = err
        source.save(update_fields=["last_error", "updated_at"])
        return None, {**meta, "error": err}
    branch, b_err = validate_branch(source.branch)
    if b_err:
        source.last_error = b_err
        source.save(update_fields=["last_error", "updated_at"])
        return None, {**meta, "error": b_err}
    clean_sub, sub_err = validate_subpath(source.subpath)
    if sub_err:
        source.last_error = sub_err
        source.save(update_fields=["last_error", "updated_at"])
        return None, {**meta, "error": sub_err}

    token = str(source.access_token or "").strip()
    cache_dir = _cache_dir_for_source(source)
    cache_dir.parent.mkdir(parents=True, exist_ok=True)
    if force_refresh and cache_dir.exists():
        shutil.rmtree(cache_dir, ignore_errors=True)

    try:
        if (cache_dir / ".git").exists():
            fetch_args = ["-C", str(cache_dir), "fetch", "--depth", "60", "origin"]
            if branch:
                fetch_args.append(branch)
            proc = _run_git_with_token(fetch_args, token=token, timeout=120)
            if proc.returncode == 0:
                _run_git_with_token(["-C", str(cache_dir), "reset", "--hard", "FETCH_HEAD"], timeout=30)
            else:
                shutil.rmtree(cache_dir, ignore_errors=True)
        if not (cache_dir / ".git").exists():
            clone_args = ["clone", "--depth", "60", "--single-branch"]
            if branch:
                clone_args.extend(["--branch", branch])
            clone_args.extend(["--", url, str(cache_dir)])
            proc = _run_git_with_token(clone_args, token=token, timeout=180)
            if proc.returncode != 0:
                msg = scrub_secret((proc.stderr or proc.stdout or "克隆失败").strip(), token)[:350]
                source.last_error = msg
                source.save(update_fields=["last_error", "updated_at"])
                return None, {**meta, "error": msg}
    except subprocess.TimeoutExpired:
        msg = "拉取 GitHub 仓库超时"
        source.last_error = msg
        source.save(update_fields=["last_error", "updated_at"])
        return None, {**meta, "error": msg}

    r_sha = _run_git_with_token(["-C", str(cache_dir), "rev-parse", "--short", "HEAD"], timeout=10)
    if r_sha.returncode == 0:
        meta["commit_sha"] = r_sha.stdout.strip()
    source.last_commit_sha = meta["commit_sha"]
    source.last_synced_at = timezone.now()
    source.last_error = ""
    source.save(update_fields=["last_commit_sha", "last_synced_at", "last_error", "updated_at"])

    target = cache_dir
    if clean_sub:
        target = (cache_dir / clean_sub).resolve()
        try:
            target.relative_to(cache_dir.resolve())
        except ValueError:
            return None, {**meta, "error": "子目录越界"}
        if not target.exists() or not target.is_dir():
            return None, {**meta, "error": f"仓库中未找到子目录：{clean_sub}"}
    meta["git_root"] = str(cache_dir)
    meta["resolved_path"] = str(target)
    return target, meta


def extract_git_insights(root: Path, git_root: Path | None = None, max_commits: int = 160) -> dict[str, Any]:
    """挖掘 Git 历史：高频改动热点文件、fix/revert 隐式边界线索、共变矩阵（co-change edges）。"""
    groot = git_root or root
    if not (groot / ".git").exists():
        return {"is_git": False, "commit_sha": "", "commit_count": 0, "hotspots": [], "fix_commits": [], "co_changes": []}

    sha_proc = _run_git_with_token(["-C", str(groot), "rev-parse", "--short", "HEAD"], timeout=10)
    commit_sha = sha_proc.stdout.strip() if sha_proc.returncode == 0 else ""

    log_proc = _run_git_with_token(
        [
            "-C", str(groot), "log", "--no-merges", f"-n{max(10, min(max_commits, 300))}",
            "--name-only", "--pretty=format:__COMMIT__%h|%s",
        ],
        timeout=25,
    )
    if log_proc.returncode != 0:
        return {"is_git": True, "commit_sha": commit_sha, "commit_count": 0, "hotspots": [], "fix_commits": [], "co_changes": []}

    file_hits: Counter[str] = Counter()
    fix_commits: list[dict[str, Any]] = []
    pair_hits: Counter[tuple[str, str]] = Counter()
    commit_count = 0
    cur_sha = ""
    cur_msg = ""
    cur_files: list[str] = []

    def _flush() -> None:
        nonlocal commit_count
        if not cur_sha:
            return
        commit_count += 1
        uniq = sorted({f for f in cur_files if f and not f.startswith(".")})
        for f in uniq:
            file_hits[f] += 1
        if FIX_COMMIT_RE.search(cur_msg) and len(fix_commits) < 30:
            fix_commits.append({"sha": cur_sha, "message": cur_msg[:180], "files": uniq[:8]})
        # 跳过超大全仓格式化 commit，避免共变边 O(N^2) 噪声
        if 2 <= len(uniq) <= 20:
            for a, b in combinations(uniq, 2):
                pair_hits[(a, b)] += 1

    for raw in log_proc.stdout.splitlines():
        line = raw.strip()
        if line.startswith("__COMMIT__"):
            _flush()
            payload = line[len("__COMMIT__"):]
            parts = payload.split("|", 1)
            cur_sha = parts[0].strip()
            cur_msg = parts[1].strip() if len(parts) > 1 else ""
            cur_files = []
        elif line:
            cur_files.append(line.replace("\\", "/"))
    _flush()

    hotspots = [{"file": f, "changes": c} for f, c in file_hits.most_common(25)]
    co_changes = [
        {"a": a, "b": b, "weight": w}
        for (a, b), w in pair_hits.most_common(120)
        if w >= 2
    ]
    return {
        "is_git": True,
        "commit_sha": commit_sha,
        "commit_count": commit_count,
        "hotspots": hotspots,
        "fix_commits": fix_commits,
        "co_changes": co_changes,
    }


def resolve_evidence_file(project, file_path: str, repo_role: str = "") -> Path | None:
    """按项目配置的代码源解析证据相对路径（找不到则返回 None，绝不误拼接到平台自身目录）。"""
    rel = str(file_path or "").strip()
    if not rel or rel.startswith(("blackbox:", "runtime:", "openapi:", "http://", "https://")):
        return None
    if "\x00" in rel:
        return None
    from apps.requirements_mgmt.models import ProjectCodeSource
    qs = ProjectCodeSource.objects.filter(project=project, enabled=True)
    if repo_role:
        preferred = list(qs.filter(role=repo_role))
        others = list(qs.exclude(role=repo_role))
        sources = preferred + others
    else:
        sources = list(qs)
    for src in sources:
        base: Path | None = None
        if src.source_type == "local" and src.local_path:
            base, _ = validate_local_path(src.local_path, src.subpath)
        elif src.source_type == "github":
            cand = _cache_dir_for_source(src)
            if src.subpath:
                cand = cand / src.subpath
            if cand.exists() and cand.is_dir():
                base = cand.resolve()
        if not base:
            continue
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
        except ValueError:
            continue
        if target.exists() and target.is_file():
            return target
    # 仓库源里没有时，再查项目自己的被测源码目录（如「从被测对象生成需求」填写的目录）；绝不回退平台自身目录
    from apps.aimaster.platform_tools import _project_base_dir
    base_dir = _project_base_dir(project)
    if base_dir:
        base = Path(base_dir).resolve()
        target = (base / rel).resolve()
        try:
            target.relative_to(base)
            if target.exists() and target.is_file():
                return target
        except ValueError:
            return None
    return None
