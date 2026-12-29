"""Read only authorized project snapshots. Browser paths never become filesystem paths."""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePosixPath
from urllib.parse import unquote

SKIP = frozenset({
    "node_modules", "vendor", "__pycache__", "venv", "env", "coverage", "fixtures",
    "test", "tests", "__tests__", "spec", "secrets", "credentials", "uploads", "media",
})
SCRIPT = {".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue"}
SUPPORTED = SCRIPT | {".htm", ".html", ".py", ".sql", ".map", ".md"}
MAX_FILE = 8 * 1024 * 1024
MAX_TOTAL = 96 * 1024 * 1024
MAX_FILES = 12000


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Root:
    id: int
    role: str
    folder: Path
    git_root: Path | None = None


@dataclass(frozen=True)
class Document:
    source_id: int
    role: str
    path: str
    text: str
    sha256: str
    commit: str = ""

    @cached_property
    def lines(self):
        return self.text.split("\n")

    @cached_property
    def offsets(self):
        offsets = [0]
        for line in self.lines:
            offsets.append(offsets[-1] + len(line) + 1)
        return offsets

    def index(self, line: int, column: int) -> int:
        """CDP and source map columns count UTF-16 code units, not bytes."""
        if not (1 <= line <= len(self.lines) and column >= 1):
            raise ValueError("invalid position")
        data = self.lines[line - 1].encode("utf-16-le")
        end = 2 * (column - 1)
        if end > len(data):
            raise ValueError("column outside file")
        return self.offsets[line - 1] + len(data[:end].decode("utf-16-le"))

    def ref(self, line: int, symbol: str, *, column: int = 1) -> dict:
        return {"source_id": self.source_id, "role": self.role, "file": self.path,
                "sha256": self.sha256, "commit": self.commit, "line": line,
                "column": column, "symbol": symbol[:160]}


def _versions(root: Root):
    """Only credit a Git revision if the bytes match the tree, even on dirty checkouts."""
    base = root.git_root or root.folder
    if not (base / ".git").exists():
        return "", {}

    def git(*args):
        return subprocess.check_output(
            ["git", "--no-optional-locks", "--literal-pathspecs", "-C", str(base), *args], stderr=subprocess.DEVNULL,
            timeout=10, env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_TERMINAL_PROMPT": "0"})

    try:
        commit = git("rev-parse", "--verify", "HEAD").decode().strip()
        prefix = root.folder.relative_to(base).as_posix()
        prefix = "" if prefix == "." else prefix + "/"
        listing = git("ls-tree", "-rz", commit, "--", prefix or ".")
        blobs = {}
        for record in listing.split(b"\0"):
            if not record:
                continue
            meta, path = record.split(b"\t", 1)
            if meta.startswith(b"100"):
                blobs[os.fsdecode(path).removeprefix(prefix)] = meta.split()[2].decode()
        return commit, blobs
    except (OSError, subprocess.SubprocessError, ValueError):
        return "", {}


def _eligible(filename: str):
    name = filename.lower()
    if (name.startswith(".") or re.search(r"(^|[_.-])(secret|credential|password|private[-_]key|test|spec)s?([_.-]|$)", name)):
        return False
    suffix = PurePosixPath(name).suffix
    if suffix == ".map":
        return name.endswith((".js.map", ".mjs.map", ".cjs.map"))
    return suffix in SUPPORTED or name in ("openapi.json", "swagger.json", "openapi.yaml", "openapi.yml", "swagger.yaml", "swagger.yml")


def authorized_roots(project, source_ids):
    """No implicit remote sync, arbitrary paths, or credentials. Use an existing checkout."""
    from apps.elements.source_preview import local_allowed
    from apps.requirements_mgmt.models import ProjectCodeSource
    from apps.requirements_mgmt.repo_sources import _cache_dir_for_source, validate_local_path, REPO_CACHE_ROOT

    if not isinstance(source_ids, list) or not all(type(i) is int and i > 0 for i in source_ids):
        raise ValueError("请选择本项目已启用的源码")
    sources = list(ProjectCodeSource.objects.filter(
        project=project, enabled=True, pk__in=source_ids
    ).only("id", "project_id", "role", "source_type", "local_path", "subpath"))
    if len(sources) != len(set(source_ids)):
        raise ValueError("存在未授权或未启用的源码")
    roots, gaps = [], []
    for source in sources:
        local = source.source_type == "local"
        if local and not source.local_path.strip():
            gaps.append({"source_id": source.id, "reason": "local_not_authorized"})
            continue
        base = Path(source.local_path).expanduser() if local else _cache_dir_for_source(source)
        folder, error = validate_local_path(str(base), source.subpath)
        if (error or not folder or (local and not local_allowed(folder))
                or (not local and (not folder.is_relative_to(REPO_CACHE_ROOT.resolve())
                                   or base.is_symlink() or base.parent.is_symlink()))):
            gaps.append({"source_id": source.id, "reason": "local_not_authorized" if local else "cache_missing"})
            continue
        # Do not inspect a parent that lies outside an authorized subdirectory.
        git_root = base.resolve() if not local or local_allowed(base.resolve()) else folder
        roots.append(Root(source.id, source.role, folder, git_root))
    return roots, gaps


class SourceIndex:
    def __init__(self, roots: list[Root]):
        self.files: dict[tuple[int, str], Document] = {}
        self.by_hash = defaultdict(list)
        self.html = []
        self.gaps = []
        self.snapshots = []
        self._maps = {}
        self._positions = {}
        self.total_bytes = 0
        for root in roots:
            self._read(root)

    @classmethod
    def for_project(cls, project, source_ids):
        roots, gaps = authorized_roots(project, source_ids)
        index = cls(roots)
        index.gaps.extend(gaps)
        return index

    def _read(self, root: Root):
        commit, blobs = _versions(root)
        skipped = Counter()
        count = tracked = 0
        version = hashlib.sha256()
        for folder, dirs, files in os.walk(root.folder, onerror=lambda _: skipped.update(["unreadable"])):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d.lower() not in SKIP
                             and not (Path(folder) / d).is_symlink())
            for name in sorted(files):
                if not _eligible(name):
                    continue
                path = Path(folder) / name
                rel = path.relative_to(root.folder).as_posix()
                try:
                    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(root.folder):
                        skipped["unsafe_file"] += 1
                        continue
                    size = path.stat().st_size
                    if size > MAX_FILE or self.total_bytes + size > MAX_TOTAL or len(self.files) >= MAX_FILES:
                        skipped["source_budget"] += 1
                        continue
                    with path.open("rb") as stream:
                        data = stream.read(size + 1)
                    if len(data) != size or b"\x00" in data:
                        skipped["source_changed_or_binary"] += 1
                        continue
                    text = data.decode("utf-8")
                except (OSError, UnicodeError):
                    skipped["unreadable"] += 1
                    continue
                sha = digest(data)
                match = ""
                if rel in blobs:
                    # Standard Git blob id, not a substitute for the SHA-256 file fingerprint.
                    algo = "sha256" if len(blobs[rel]) == 64 else "sha1"
                    if hashlib.new(algo, f"blob {size}\0".encode() + data).hexdigest() == blobs[rel]:
                        match = commit
                        tracked += 1
                doc = Document(root.id, root.role, rel, text, sha, match)
                self.files[(root.id, rel)] = doc
                self.by_hash[sha].append(doc)
                if rel.lower().endswith((".html", ".htm")):
                    self.html.append(doc)
                self.total_bytes += size
                count += 1
                version.update(os.fsencode(rel) + b"\0" + sha.encode())
        self.snapshots.append({"source_id": root.id, "role": root.role, "head": commit,
                               "version": version.hexdigest(), "files": count, "matched_git_files": tracked})
        self.gaps.extend({"source_id": root.id, "reason": k, "count": n} for k, n in skipped.items())

    def locate(self, frame, source_id=None):
        """Return (runtime point, gap). A basename or line number alone never matches."""
        try:
            key = (source_id, frame["sha256"], frame["path"], frame["line"], frame["column"],
                   frame["start_line"], frame["start_column"], frame["end_line"], frame["end_column"])
            if key not in self._positions:
                self._positions[key] = self._locate(*key)
            return self._positions[key]
        except (TypeError, KeyError, UnicodeError, ValueError, OverflowError):
            return None, "invalid_coordinates"

    def _locate(self, source_id, sha, path, line, col, sl, sc, el, ec):
        if (not re.fullmatch(r"[0-9a-f]{64}", sha)
                or any(type(n) is not int or n < 1 for n in (line, col, sl, sc, el, ec))
                or not (sl, sc) <= (line, col) < (el, ec)):
            return None, "invalid_coordinates"
        path = unquote(path).lstrip("/") or "index.html"
        eligible = lambda d: not source_id or d.source_id == source_id
        matches = []
        if (sl, sc) == (1, 1):
            for doc in self.by_hash.get(sha, ()):
                if eligible(doc) and PurePosixPath(doc.path).suffix in SCRIPT:
                    doc.index(line, col)
                    matches.append((doc, 0, len(doc.text)))
        if not matches:
            for doc in self.html:
                if not eligible(doc):
                    continue
                try:
                    begin, end = doc.index(sl, sc), doc.index(el, ec)
                except (ValueError, UnicodeError):
                    continue
                if (re.search(r"<script\b[^>]*>$", doc.text[max(0, begin-4096):begin], re.I)
                        and doc.text[end:end+8].lower() == "</script"
                        and digest(doc.text[begin:end].encode()) == sha):
                    matches.append((doc, begin, end))
        if len(matches) > 1:
            # Only disambiguate identical scripts by a unique matching path.
            exact = [m for m in matches if m[0].path == path or m[0].path.endswith("/" + path)]
            if len(exact) == 1:
                matches = exact
        if not matches:
            return None, "script_digest_unmatched"
        if len(matches) > 1:
            return None, "ambiguous_script"
        doc, begin, end = matches[0]
        executed = Point(doc, line, col, begin, end)
        directive = re.search(r"(?m)^//[#@]\s*sourceMappingURL=([^\s]+)\s*$", doc.text[-2000:])
        if not directive:
            return executed, ""
        name = directive.group(1)
        if not re.fullmatch(r"[\w.-]+\.map", name):
            return executed, "nonlocal_source_map"
        map_path = posixpath.join(posixpath.dirname(doc.path), name)
        mapper = self.files.get((doc.source_id, map_path))
        if mapper is None:
            return executed, "source_map_missing"
        try:
            if mapper.sha256 not in self._maps:
                self._maps[mapper.sha256] = json.loads(mapper.text)
            data = self._maps[mapper.sha256]
            if data.get("version") != 3 or data.get("file", posixpath.basename(doc.path)) != posixpath.basename(doc.path):
                return executed, "source_map_mismatch"
            pos = original_position(data["mappings"], line-1, col-1)
            if not pos:
                return executed, "unmapped_segment"
            i, original_line, original_column = pos
            source = data["sources"][i]
            path = posixpath.normpath(posixpath.join(posixpath.dirname(doc.path), data.get("sourceRoot", ""), source))
            # Lookup in the existing authorized snapshot only. Never open paths from the map.
            original = self.files.get((doc.source_id, path))
            if not original or PurePosixPath(path).suffix not in SCRIPT:
                return executed, "mapped_source_missing"
            if original.text != data.get("sourcesContent", [])[i]:
                return executed, "mapped_source_changed"
            original.index(original_line + 1, original_column + 1)
            return Point(original, original_line + 1, original_column + 1, 0, len(original.text),
                         generated=executed, mapper=mapper), ""
        except (ValueError, IndexError, KeyError, TypeError, AttributeError, RecursionError, OverflowError):
            return executed, "invalid_source_map"


@dataclass(frozen=True)
class Point:
    doc: Document
    line: int
    column: int
    begin: int
    end: int
    generated: Point | None = None
    mapper: Document | None = None

    def ref(self, symbol: str):
        result = self.doc.ref(self.line, symbol, column=self.column)
        if self.generated:
            result["generated"] = self.generated.ref(symbol)
            result["map_sha256"] = self.mapper.sha256
            result["map_file"] = self.mapper.path
        return result


_DIGITS = {c: i for i, c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")}


def _values(chunk):
    # Source Map v3 variable-length signed integers.
    values = []
    shift = value = 0
    for c in chunk:
        digit = _DIGITS[c]
        value |= (digit & 31) << shift
        if digit & 32:
            shift += 5
            if shift > 30:
                raise ValueError("oversized segment")
        else:
            values.append(-(value >> 1) if value & 1 else value >> 1)
            shift = value = 0
    if shift or len(values) not in (1, 4, 5):
        raise ValueError("invalid segment")
    return values


def original_position(mappings, target_line, target_column):
    """Pick the closest preceding segment on the same generated line only."""
    source = line = column = 0
    for n, row in enumerate(mappings.split(";", target_line + 1)):
        if n > target_line:
            break
        point, generated = None, 0
        for chunk in row.split(",") if row else ():
            fields = _values(chunk)
            if fields[0] < 0:
                raise ValueError("unordered mapping")
            generated += fields[0]
            if n == target_line and generated > target_column:
                break
            if len(fields) == 1:
                point = None
            else:
                source += fields[1]
                line += fields[2]
                column += fields[3]
                if min(source, line, column) < 0:
                    raise ValueError("negative location")
                point = source, line, column
        if n == target_line:
            return point
    return None
