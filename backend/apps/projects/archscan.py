"""通用架构静态分析：不依赖 OpenAPI，直接从源码目录/片段识别接口。

支持（按框架识别，不要求工程能跑起来）：
  Python  : Flask / FastAPI / Django / DRF / aiohttp
  Node/TS : Express / Koa / Fastify / NestJS / Hapi
  Java/Kt : Spring MVC / JAX-RS
  Go      : Gin / Echo / Chi / net/http / gorilla/mux
  PHP     : Laravel / Symfony(Route attribute)
  Ruby    : Rails / Sinatra
  C#      : ASP.NET Core（[HttpGet]/[Route]）
  Rust    : Actix / Axum

设计原则：
- 只做静态、只读、可解释：每条结果都带 file:line 与置信度，猜不准就不猜。
- 解析是「框架模板 + 正则」，不是编译前端；宁可少报，不臆造业务语义。
- 路径参数统一归一为 {name}，供生成用例时替换。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, asdict

MAX_FILES = 1200
MAX_FILE_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 24 * 1024 * 1024

IGNORE_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "vendor", "dist", "build", ".next", ".nuxt",
    "coverage", "__pycache__", ".venv", "venv", ".idea", ".vscode", "target", "out",
    ".rivet", ".web-dist", ".wrangler", "test-results", "playwright-report", ".audio-cache",
}

LANG_BY_EXT = {
    ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".jsx": "javascript",
    ".java": "java", ".kt": "kotlin", ".go": "go", ".php": "php", ".rb": "ruby",
    ".cs": "csharp", ".rs": "rust", ".vue": "vue", ".svelte": "svelte",
}

# 每个框架：语言、特征正则、路由正则（方法, 路径 两个捕获组；只捕获一个时默认 GET）
FRAMEWORKS = [
    # ---- Python ----
    dict(name="Flask", language="python", detect=[r"from\s+flask\s+import", r"Flask\("],
         routes=[r"@\w+\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]",
                 r"@\w+\.route\(\s*['\"]([^'\"]+)['\"](?:[^)]*methods\s*=\s*\[([^\]]+)\])?"],
         conf=0.9),
    dict(name="FastAPI", language="python", detect=[r"from\s+fastapi\s+import", r"FastAPI\("],
         routes=[r"@\w+\.(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]"], conf=0.92),
    dict(name="Django", language="python", detect=[r"from\s+django", r"urlpatterns"],
         routes=[r"path\(\s*['\"]([^'\"]+)['\"]", r"re_path\(\s*r?['\"]([^'\"]+)['\"]",
                 r"url\(\s*r?['\"]([^'\"]+)['\"]"],
         conf=0.8),
    dict(name="DRF", language="python", detect=[r"rest_framework", r"APIView"],
         routes=[r"@api_view\(\s*\[([^\]]*)\][^)]*\)[\s\S]{0,200}?def\s+\w+"], conf=0.7),
    dict(name="aiohttp", language="python", detect=[r"aiohttp"],
         routes=[r"\.add_(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]"], conf=0.85),
    # ---- Node / TS ----
    dict(name="Express", language="javascript", detect=[r"require\(['\"]express['\"]\)", r"from\s+['\"]express['\"]"],
         routes=[r"\b(?:app|router|server)\.(get|post|put|patch|delete|options|head)\(\s*['\"`]([^'\"`]+)['\"`]"],
         conf=0.92),
    dict(name="Koa", language="javascript", detect=[r"@koa/router", r"koa-router", r"new\s+Koa\("],
         routes=[r"\b(?:router|r)\.(get|post|put|patch|delete)\(\s*['\"`]([^'\"`]+)['\"`]"], conf=0.85),
    dict(name="Fastify", language="javascript", detect=[r"require\(['\"]fastify['\"]\)", r"from\s+['\"]fastify['\"]"],
         routes=[r"\b(?:fastify|app|server)\.(get|post|put|patch|delete|route)\(\s*['\"`]([^'\"`]+)['\"`]",
                 r"\.route\(\s*\{\s*method:\s*['\"](\w+)['\"]\s*,\s*(?:url|path):\s*['\"]([^'\"]+)['\"]"],
         conf=0.85),
    dict(name="NestJS", language="typescript", detect=[r"@nestjs/common", r"@Controller\("],
         routes=[r"@(Get|Post|Put|Patch|Delete)\(\s*(?:['\"]([^'\"]*)['\"])?\s*\)"], conf=0.9,
         class_prefix=r"@Controller\(\s*['\"]([^'\"]*)['\"]\s*\)"),
    dict(name="Hapi", language="javascript", detect=[r"@hapi/hapi", r"require\(['\"]@hapi"],
         routes=[r"server\.route\(\s*\{[^}]*?method:\s*['\"](\w+)['\"][^}]*?(?:path|url):\s*['\"]([^'\"]+)['\"]"],
         conf=0.8),
    # ---- Java / Kotlin ----
    dict(name="Spring", language="java", detect=[r"org\.springframework", r"@RestController", r"@Controller"],
         routes=[r"@(Get|Post|Put|Patch|Delete)Mapping\(\s*(?:value\s*=\s*|path\s*=\s*)?\{?\s*['\"]([^'\"]+)['\"]"],
         conf=0.92, class_prefix=r"@RequestMapping\(\s*(?:value\s*=\s*|path\s*=\s*)?['\"]([^'\"]+)['\"]"),
    dict(name="JAX-RS", language="java", detect=[r"javax\.ws\.rs", r"jakarta\.ws\.rs"],
         routes=[r"@(GET|POST|PUT|PATCH|DELETE)\b", r"@Path\(\s*['\"]([^'\"]+)['\"]"], conf=0.75),
    # ---- Go ----
    dict(name="Gin", language="go", detect=[r"github\.com/gin-gonic/gin"],
         routes=[r"\b(?:r|router|g|api|v1|e|group)\.(GET|POST|PUT|PATCH|DELETE)\(\s*\"([^\"]+)\""], conf=0.92),
    dict(name="Echo", language="go", detect=[r"labstack/echo"],
         routes=[r"\b(?:e|g|router)\.(GET|POST|PUT|PATCH|DELETE)\(\s*\"([^\"]+)\""], conf=0.85),
    dict(name="Chi", language="go", detect=[r"go-chi/chi"],
         routes=[r"\b(?:r|router)\.(Get|Post|Put|Patch|Delete)\(\s*\"([^\"]+)\""], conf=0.85),
    dict(name="net/http", language="go", detect=[r"\"net/http\"", r"http\.HandleFunc"],
         routes=[r"http\.HandleFunc\(\s*\"([^\"]+)\"", r"mux\.HandleFunc\(\s*\"([^\"]+)\""], conf=0.7),
    # ---- PHP ----
    dict(name="Laravel", language="php", detect=[r"Illuminate", r"Route::"],
         routes=[r"Route::(get|post|put|patch|delete)\(\s*['\"]([^'\"]+)['\"]"], conf=0.9),
    dict(name="Symfony", language="php", detect=[r"Symfony"],
         routes=[r"#\[Route\(\s*['\"]([^'\"]+)['\"]"], conf=0.75),
    # ---- Ruby ----
    dict(name="Rails", language="ruby", detect=[r"Rails\.application", r"ActionController"],
         routes=[r"^\s*(get|post|put|patch|delete)\s+['\"]([^'\"]+)['\"]"], conf=0.85),
    dict(name="Sinatra", language="ruby", detect=[r"require\s+['\"]sinatra"],
         routes=[r"^\s*(get|post|put|patch|delete)\s+['\"]([^'\"]+)['\"]\s+do"], conf=0.85),
    # ---- C# ----
    dict(name="ASP.NET", language="csharp", detect=[r"Microsoft\.AspNetCore", r"\[ApiController\]"],
         routes=[r"\[Http(Get|Post|Put|Patch|Delete)(?:\(\s*['\"]([^'\"]*)['\"]\s*\))?\]"],
         conf=0.9, class_prefix=r"\[Route\(\s*['\"]([^'\"]+)['\"]\)\]"),
    # ---- Rust ----
    dict(name="Actix", language="rust", detect=[r"actix_web"],
         routes=[r"#\[(get|post|put|patch|delete)\(\s*\"([^\"]+)\""], conf=0.85),
    dict(name="Axum", language="rust", detect=[r"axum::"],
         routes=[r"\.route\(\s*\"([^\"]+)\"\s*,\s*(get|post|put|patch|delete)\("], conf=0.8),
]

_METHOD_WORDS = ("GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD")


@dataclass
class Endpoint:
    method: str
    path: str
    framework: str = ""
    language: str = ""
    location: str = ""
    summary: str = ""
    confidence: float = 0.6
    path_params: list = field(default_factory=list)
    source: str = "archscan"

    def to_dict(self) -> dict:
        return asdict(self)


def normalize_path(raw: str) -> str:
    """把各框架的路径参数写法统一成 {name}。"""
    p = (raw or "").strip()
    if not p:
        return "/"
    p = p.split("?")[0]
    p = re.sub(r"\[(controller|action)\]", r"{\1}", p)      # ASP.NET 占位符
    p = re.sub(r"<(?:\w+:)?(\w+)>", r"{\1}", p)          # Django <int:pk>
    p = re.sub(r"\$\{([^}]+)\}", r"{\1}", p)              # 模板字符串
    p = re.sub(r"(?<=/):(\w+)(\?)?", r"{\1}", p)          # Express :id / :id?
    p = re.sub(r"\{([^}]+)\}", lambda m: "{" + m.group(1).split(":")[0].strip() + "}", p)
    if not p.startswith("/"):
        p = "/" + p
    p = p.replace("^", "").replace("$", "")            # Django 正则路由
    p = re.sub(r"/{2,}", "/", p)
    return p


def _path_params(path: str) -> list[str]:
    return re.findall(r"\{([^}]+)\}", path)


def _class_prefixes(text: str, pattern: str | None) -> list[tuple[int, str]]:
    """返回 [(行号, 前缀)]，供类级 @Controller/@RequestMapping 合并。"""
    out = []
    if not pattern:
        return out
    for m in re.finditer(pattern, text):
        out.append((text.count("\n", 0, m.start()) + 1, m.group(1).strip()))
    return out


def _join(prefix: str, path: str) -> str:
    if not prefix:
        return normalize_path(path)
    if not path:
        return normalize_path(prefix)
    return normalize_path("/" + prefix.strip("/") + "/" + path.strip("/"))


GENERIC_ROUTE_PATTERNS = [
    # 原生 Node http / 手写路由分发
    (r"pathname\s*===\s*['\"]([^'\"]+)['\"]", "Node http"),
    (r"pathname\s*\.startsWith\(\s*['\"]([^'\"]+)['\"]", "Node http"),
    (r"req\.url\s*===\s*['\"]([^'\"]+)['\"]", "Node http"),
    (r"req\.url\s*\.startsWith\(\s*['\"]([^'\"]+)['\"]", "Node http"),
    # 前端路由（页面级，可用于 UI 用例）
    (r"<Route[^>]*?path=['\"]([^'\"]+)['\"]", "前端路由"),
    (r"\bpath:\s*['\"](/[^'\"]*)['\"]", "前端路由"),
    # 其它语言的通用分发
    (r"HandleFunc\(\s*['\"]([^'\"]+)['\"]", "Go mux"),
]


GENERIC_METHOD_ROUTES = [
    # 无 import 的片段也能认：形如 r.GET("/x", h) / Router.Post("/x")
    (r"\.(GET|POST|PUT|PATCH|DELETE)\(\s*[\"']([^\"']+)[\"']", "通用方法路由"),
    (r'#\[(get|post|put|patch|delete)\(\s*"([^"]+)"', "通用属性路由"),
]


def _generic_scan(text: str, filename: str) -> list[Endpoint]:
    """兜底扫描：不依赖框架特征，从路由分发表里抠路径；方法从邻近代码推断，推断不出按 GET。"""
    out: list[Endpoint] = []
    seen = set()
    for pattern, label in GENERIC_ROUTE_PATTERNS:
        for m in re.finditer(pattern, text):
            raw = m.group(1)
            if ":" in raw and not raw.startswith("/"):
                continue
            path = normalize_path(raw)
            if not path.startswith("/") or len(path) > 200:
                continue
            line = text.count("\n", 0, m.start()) + 1
            # 原生路由只在「路径判断前 400 字符」里找方法判断，找不到就标 ANY（不猜）
            before = text[max(0, m.start() - 400): m.start()]
            mm = re.search(r"(?:req\.)?method\s*(?:===?|==)\s*['\"](GET|POST|PUT|PATCH|DELETE|OPTIONS|HEAD)['\"]", before, re.I)
            method = mm.group(1).upper() if mm else "ANY"
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            summary = "方法未声明（原生路由，按 GET 生成用例）" if method == "ANY" else ""
            out.append(Endpoint(method=method, path=path, framework=label,
                                language=LANG_BY_EXT.get(os.path.splitext(filename)[1].lower(), ""),
                                location=f"{filename}:{line}", summary=summary,
                                confidence=0.55, path_params=_path_params(path)))
    return out


NEXT_API_DIRS = ("pages/api", "src/pages/api", "app/api")


def _file_based_routes(root: str) -> list[Endpoint]:
    """Next.js / Nuxt 文件路由：pages/api/users/[id].js -> /api/users/{id}。"""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        rel = os.path.relpath(dirpath, root).replace(os.sep, "/")
        prefix = next((d for d in NEXT_API_DIRS if rel == d or rel.startswith(d + "/")), None)
        if not prefix:
            continue
        for name in filenames:
            base, ext = os.path.splitext(name)
            if ext.lower() not in (".js", ".ts", ".mjs"):
                continue
            if base.startswith("_") or base in ("index", "route"):
                sub = rel[len(prefix):].strip("/")
            else:
                sub = (rel[len(prefix):].strip("/") + "/" + base).strip("/")
            path = "/api/" + re.sub(r"\[+([^\]]+)\+?\]+", r"{\1}", sub)
            path = path.rstrip("/") or "/api"
            out.append(Endpoint(method="GET", path=normalize_path(path), framework="Next/Nuxt 文件路由",
                                language="javascript", location=os.path.relpath(os.path.join(dirpath, name), root),
                                summary="", confidence=0.7, path_params=_path_params(path)))
    return out


def _detect_frameworks(text: str, filename: str) -> list[dict]:
    lang = LANG_BY_EXT.get(os.path.splitext(filename)[1].lower(), "")
    hits = []
    for fw in FRAMEWORKS:
        if lang and fw["language"] not in (lang, "javascript" if lang == "typescript" else lang):
            # Nest 是 typescript；JS 文件也可能写 Nest 装饰器，放宽 ts/js
            if not ({fw["language"], lang} <= {"javascript", "typescript"}):
                continue
        if any(re.search(p, text, re.M) for p in fw["detect"]):
            hits.append(fw)
    return hits


def scan_text(text: str, filename: str = "snippet.txt") -> list[Endpoint]:
    """扫描一段源码，返回识别到的接口。"""
    text = text or ""
    if not text.strip():
        return []
    results: list[Endpoint] = []
    seen = set()
    detected = _detect_frameworks(text, filename)
    for fw in detected:
        prefixes = _class_prefixes(text, fw.get("class_prefix"))
        for pattern in fw["routes"]:
            for m in re.finditer(pattern, text, re.M):
                groups = [g for g in m.groups() if g]
                if not groups:
                    continue
                method, path = _split_method_path(fw["name"], groups, m.group(0))
                line = text.count("\n", 0, m.start()) + 1
                prefix = _prefix_for(line, prefixes)
                if not path:
                    if not prefix:
                        continue
                    full = normalize_path(prefix)
                else:
                    full = _join(prefix, path)
                key = (method, full)
                if key in seen:
                    continue
                seen.add(key)
                results.append(Endpoint(
                    method=method, path=full, framework=fw["name"], language=fw["language"],
                    location=f"{filename}:{line}", summary=_handler_hint(text, m.end()),
                    confidence=fw.get("conf", 0.7), path_params=_path_params(full),
                ))
    for pattern, label in GENERIC_METHOD_ROUTES:
        for m in re.finditer(pattern, text):
            method, path = m.group(1).upper(), normalize_path(m.group(2))
            key = (method, path)
            if key in seen:
                continue
            seen.add(key)
            line = text.count("\n", 0, m.start()) + 1
            results.append(Endpoint(method=method, path=path, framework=label,
                                    language=LANG_BY_EXT.get(os.path.splitext(filename)[1].lower(), ""),
                                    location=f"{filename}:{line}", summary="", confidence=0.5,
                                    path_params=_path_params(path)))

    # 兜底：框架没认出，或认出了但还有手写分发（常见于 Node 原生 http）
    generic = _generic_scan(text, filename)
    known = {(e.method, e.path) for e in results}
    results.extend(e for e in generic if (e.method, e.path) not in known)
    return results


def _split_method_path(framework: str, groups: list[str], whole: str) -> tuple[str, str]:
    """把不同框架的捕获组拆成 (method, path)。"""
    # 捕获组顺序为 (method, path) 的框架
    if len(groups) >= 2:
        a, b = groups[0], groups[1]
        if a.upper() in _METHOD_WORDS:
            return a.upper(), b
        if b.upper() in _METHOD_WORDS:
            return b.upper(), a
        return "GET", b if a.upper() not in _METHOD_WORDS else b
    # 只有一个捕获组：可能是路径，也可能是方法（JAX-RS 的 @GET 单独出现）
    g = groups[0]
    if g.upper() in _METHOD_WORDS:
        return g.upper(), ""
    if framework == "Django":
        return "GET", g
    return "GET", g


def _prefix_for(line: int, prefixes: list[tuple[int, str]]) -> str:
    best = ""
    for pline, prefix in prefixes:
        if pline <= line:
            best = prefix
    return best


def _handler_hint(text: str, after: int) -> str:
    """取路由后面一小段里的函数/方法名，作为摘要（不臆造业务含义）。"""
    tail = text[after:after + 400]
    m = re.search(r"(?:def|function|async\s+function|public|private|func|fn)\s+(\w+)", tail)
    if m:
        return m.group(1)[:80]
    m = re.search(r"[\"']([^\"']{2,60})[\"']", tail)
    return m.group(1)[:80] if m else ""


def scan_file(path: str) -> list[Endpoint]:
    ext = os.path.splitext(path)[1].lower()
    if ext not in LANG_BY_EXT:
        return []
    try:
        if os.path.getsize(path) > MAX_FILE_BYTES:
            return []
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            text = fh.read()
    except OSError:
        return []
    return scan_text(text, filename=path)


def scan_path(root: str, *, max_files: int = MAX_FILES) -> dict:
    """扫描目录。返回 {endpoints, files_scanned, files_skipped, frameworks, duration_ms, errors}。"""
    import time
    t0 = time.time()
    if not os.path.isdir(root):
        raise ValueError(f"目录不存在或不是目录：{root}")
    files_scanned = 0
    skipped = 0
    total = 0
    endpoints: list[Endpoint] = []
    frameworks: dict[str, int] = {}
    errors: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS and not d.startswith(".")]
        for name in filenames:
            if files_scanned >= max_files or total >= MAX_TOTAL_BYTES:
                break
            path = os.path.join(dirpath, name)
            if os.path.splitext(name)[1].lower() not in LANG_BY_EXT:
                continue
            try:
                size = os.path.getsize(path)
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                skipped += 1
                continue
            total += size
            try:
                found = scan_file(path)
            except Exception as exc:  # 单文件失败不影响整体
                errors.append(f"{path}: {exc}")
                continue
            files_scanned += 1
            for ep in found:
                ep.location = f"{os.path.relpath(path, root)}:{ep.location.rsplit(':', 1)[-1]}"
                endpoints.append(ep)
                frameworks[ep.framework] = frameworks.get(ep.framework, 0) + 1
    endpoints.extend(_file_based_routes(root))
    # 去重（同 method+path 保留置信度最高的）
    best: dict[tuple[str, str], Endpoint] = {}
    for ep in endpoints:
        key = (ep.method, ep.path)
        if key not in best or ep.confidence > best[key].confidence:
            best[key] = ep
    return {
        "endpoints": [ep.to_dict() for ep in best.values()],
        "files_scanned": files_scanned,
        "files_skipped": skipped,
        "frameworks": frameworks,
        "duration_ms": int((time.time() - t0) * 1000),
        "errors": errors[:20],
        "root": root,
    }
