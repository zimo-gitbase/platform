"""通用多栈白盒静态知识图谱扫描器（Tree-sitter + HTML 内联脚本 + SQL/Schema + 测试/配置）。

设计原则：
- 不限定技术栈：支持 JS/TS/JSX/TSX/HTML/Python/Java/Go/Rust/Kotlin/Swift/C#/PHP/Ruby/SQL/YAML/TOML/JSON；
- 严格区分产物与源码：跳过 node_modules/dist/build/缓存/备份/锁文件与既有自然语言 PRD 文档，
  保证需求完全从真实代码、Schema、配置与测试证据中逆向提取；
- 保留精确 file_path:line_number 与代码片段，供证据校验、前后端交叉映证与漂移检测使用。
"""
from __future__ import annotations

import ast
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".pytest_cache",
    "dist", "build", ".next", ".nuxt", ".output", ".web-dist", ".wrangler", ".vercel",
    ".rivet", ".audio-cache", ".run", ".cache", ".idea", ".vscode", ".gradle",
    "Pods", "DerivedData", "target", "coverage", ".turbo", "vendor", "theme_imag",
    "android-update", "update-source", "apk-source", "sidestore-source", "_qa_shots",
    "__MACOSX", "icons", "cover", "media", "static", "fonts", "assets",
    "www", "androidTest", "unitTest",
}
SKIP_EXTS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".bmp", ".mp3", ".mp4",
    ".wav", ".m4a", ".flac", ".ogg", ".webm", ".woff", ".woff2", ".ttf", ".eot",
    ".pdf", ".zip", ".tar", ".gz", ".7z", ".apk", ".ipa", ".dmg", ".exe", ".dll",
    ".so", ".dylib", ".jar", ".class", ".pyc", ".pyo", ".db", ".sqlite", ".sqlite3",
    ".map", ".lock", ".wasm", ".bin", ".plist", ".pbxproj", ".storyboard", ".xib",
}
SKIP_FILE_PATTERNS = (
    re.compile(r"\.min\.(js|css)$", re.I),
    re.compile(r"\.bak(\.|$)", re.I),
    re.compile(r"\.d\.ts$", re.I),
    re.compile(r"^(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|Cargo\.lock|poetry\.lock|go\.sum)$", re.I),
    re.compile(r"^(cordova|cordova_plugins)\.js$", re.I),
    re.compile(r"^(ExampleInstrumentedTest|ExampleUnitTest)\.(java|kt)$", re.I),
    re.compile(r"^mock[-_].*\.(m?js|ts|py)$", re.I),
    re.compile(r"^(需求说明文档|产品BUG记录|CHANGES|BATCH\d*|MULTIPLATFORM).*\.md$", re.I),
)
DEV_INTERNAL_PATHS = (
    "/__hmr", "/__vite", "/__webpack", "/@vite", "/@react-refresh", "/sockjs-node", "/__health",
)
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2MB，兼容大型单文件 HTML 应用（如 index.html）
MAX_FILES_PER_REPO = 1800

EXT_TO_LANG = {
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript", ".tsx": "tsx",
    ".py": "python", ".java": "java", ".go": "go", ".rs": "rust",
    ".kt": "kotlin", ".kts": "kotlin", ".swift": "swift", ".cs": "csharp",
    ".php": "php", ".rb": "ruby", ".sql": "sql", ".html": "html", ".htm": "html",
    ".vue": "html", ".svelte": "html", ".css": "css", ".scss": "css",
    ".json": "json", ".toml": "toml", ".yaml": "yaml", ".yml": "yaml",
    ".prisma": "prisma", ".graphql": "graphql", ".gql": "graphql",
}

TEXT_CODE_EXTS = set(EXT_TO_LANG.keys())

_TS_LANG_CACHE: dict[str, Any] = {}


def _get_ts_parser(lang: str):
    try:
        from tree_sitter import Language, Parser
        if lang not in _TS_LANG_CACHE:
            if lang == "javascript":
                import tree_sitter_javascript
                language = Language(tree_sitter_javascript.language())
            elif lang in {"typescript", "tsx"}:
                import tree_sitter_typescript
                grammar = tree_sitter_typescript.language_tsx if lang == "tsx" else tree_sitter_typescript.language_typescript
                language = Language(grammar())
            else:
                import tree_sitter_language_pack as tslp
                language = tslp.get_language(lang)
            _TS_LANG_CACHE[lang] = language
        # Language is immutable. Parser is stateful; do not share it between jobs.
        language = _TS_LANG_CACHE[lang]
        return Parser(language) if language is not None else None
    except Exception:
        _TS_LANG_CACHE[lang] = None
        return None


def _should_skip_file(rel: str, p: Path) -> bool:
    parts = rel.split("/")
    if any(seg in SKIP_DIRS for seg in parts[:-1]):
        return True
    if "ios/App/App/public/" in rel or "android/app/src/main/assets/public/" in rel:
        return True
    if parts[0] in ("tools", "scripts") and re.match(r"^(build|deploy|release|pack|package|make|sync)[-_.]", p.name, re.I):
        return True
    name = p.name
    if p.suffix.lower() in SKIP_EXTS:
        return True
    for pat in SKIP_FILE_PATTERNS:
        if pat.search(name):
            return True
    try:
        sz = p.stat().st_size
        if sz == 0 or sz > MAX_FILE_BYTES:
            return True
    except OSError:
        return True
    return False


def _line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _snippet_at(lines: list[str], lineno: int, radius: int = 1) -> str:
    if not lines or lineno < 1:
        return ""
    lo = max(0, lineno - 1 - radius)
    hi = min(len(lines), lineno + radius)
    return "\n".join(lines[lo:hi]).strip()[:400]


def _extract_inline_scripts_from_html(text: str) -> list[tuple[int, str, str]]:
    """提取 HTML/Vue/Svelte 中的 <script> 块，保留起始行号偏移。"""
    blocks: list[tuple[int, str, str]] = []
    for m in re.finditer(r"<!--.*?-->|<script\b([^>]*)>(.*?)</script\s*>", text, re.IGNORECASE | re.DOTALL):
        if m.group(2) is None:
            continue
        attrs = m.group(1) or ""
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        if re.search(r'type\s*=\s*["\']application/(ld\+)?json["\']', attrs, re.I):
            continue
        body = m.group(2)
        if body.strip():
            start_line = _line_of(text, m.start(2))
            lang = re.search(r"""\blang\s*=\s*["']?(tsx|typescript|ts)\b""", attrs, re.I)
            js_type = re.search(r"""\btype\s*=\s*["']?([^"'>\s]+)""", attrs, re.I)
            if js_type and js_type.group(1).lower() not in {
                "module", "text/javascript", "application/javascript", "text/ecmascript", "application/ecmascript"
            }:
                continue
            blocks.append((start_line, body, ("tsx" if lang.group(1).lower() == "tsx" else "typescript") if lang else "javascript"))
    return blocks


def _extract_ts_functions_and_imports(lang: str, code: str, base_line: int = 1) -> tuple[list[dict[str, Any]], list[str]]:
    """使用 Tree-sitter AST 提取函数/类定义与 import/require 依赖边（失败时返回空并走正则补充）。"""
    funcs: list[dict[str, Any]] = []
    imports: list[str] = []
    parser = _get_ts_parser(lang)
    if parser is None or not code:
        return funcs, imports
    try:
        raw = code.encode("utf-8", errors="replace")
        tree = parser.parse(raw)
        root = tree.root_node
    except Exception:
        return funcs, imports

    fn_types = {
        "function_declaration", "function_definition", "method_definition",
        "method_declaration", "function_item", "arrow_function",
        "class_declaration", "class_definition", "struct_item",
    }
    import_types = {
        "import_statement", "import_from_statement", "import_declaration",
        "use_declaration", "using_directive",
    }
    stack = [root]
    visited = 0
    while stack and visited < 25000:
        node = stack.pop()
        visited += 1
        ntype = node.type
        if ntype in import_types:
            txt = raw[node.start_byte:min(node.end_byte, node.start_byte + 240)].decode("utf-8", errors="replace")
            for m in re.finditer(r'["\']([^"\']+)["\']', txt):
                imports.append(m.group(1))
            if not re.search(r'["\']', txt):
                # Python / Rust import path
                m_py = re.search(r"(?:from|import|use)\s+([A-Za-z0-9_.:/]+)", txt)
                if m_py:
                    imports.append(m_py.group(1))
        elif ntype in fn_types:
            name_node = node.child_by_field_name("name")
            name = ""
            if name_node is not None:
                name = raw[name_node.start_byte:name_node.end_byte].decode("utf-8", errors="replace").strip()
            elif ntype == "arrow_function" and node.parent is not None and node.parent.type in ("variable_declarator", "assignment_expression"):
                pn = node.parent.child_by_field_name("name") or node.parent.child_by_field_name("left")
                if pn is not None:
                    name = raw[pn.start_byte:pn.end_byte].decode("utf-8", errors="replace").strip()
            if name and len(name) <= 80 and not name.startswith("_"):
                lineno = base_line + node.start_point[0]
                if len(funcs) < 250:
                    funcs.append({"name": name, "line": lineno, "kind": ntype})
        # 对超深子节点控制遍历宽度
        if node.child_count and visited < 25000:
            for ch in reversed(node.children):
                stack.append(ch)
    return funcs, imports


def _is_test_file(rel: str) -> bool:
    low = rel.lower()
    name = low.split("/")[-1]
    if any(seg in ("tests", "test", "__tests__", "e2e", "spec") for seg in low.split("/")[:-1]):
        return True
    if name.startswith("test_") or re.search(r"\.(test|spec)\.[a-z]+$", name):
        return True
    if re.search(r"^(verify|e2e|check)[-_].*\.(m?js|ts|py)$", name):
        return True
    return False


def _is_backend_hint(rel: str, text: str) -> bool:
    low = rel.lower()
    parts = low.split("/")
    if any(seg in ("api", "functions", "server", "backend", "controllers", "routes", "services", "models", "supabase", "migrations", "prisma", "cmd", "internal", "handlers", "src-tauri") for seg in parts):
        return True
    if parts[-1] in ("server.mjs", "server.js", "server.ts", "app.py", "main.py", "urls.py", "views.py", "routes.go", "main.go", "main.rs", "lib.rs"):
        return True
    if re.search(r"\b(onRequest|createServer|FastAPI|APIRouter|urlpatterns|@GetMapping|@PostMapping|http\.HandleFunc|CREATE\s+TABLE)\b", text):
        return True
    return False


def _is_frontend_hint(rel: str, text: str) -> bool:
    low = rel.lower()
    parts = low.split("/")
    ext = Path(low).suffix
    if ext in (".html", ".htm", ".vue", ".svelte", ".jsx", ".tsx"):
        return True
    if any(seg in ("frontend", "web", "client", "pages", "views", "components", "native-ui", "app-android", "app-ios", "app-car", "ui", "public", "www") for seg in parts):
        return True
    if parts[-1] in ("sw.js", "manifest.webmanifest"):
        return True
    if re.search(r"\b(document\.querySelector|document\.getElementById|addEventListener|localStorage|fetch\(|axios\.|useState|defineComponent)\b", text):
        return True
    return False


def _extract_url_constants(text: str) -> dict[str, str]:
    """轻量常量传播：收集 API_BASE / BASE_URL 等路径前缀常量，提升前端 API 识别率。"""
    consts: dict[str, str] = {}
    for m in re.finditer(r"""(?:const|let|var)\s+([A-Z_][A-Z0-9_]{1,32})\s*=\s*(?:[^;\n]*?\|\|\s*)?["'`](/(?:api|rest|v\d+)[a-zA-Z0-9_/\-]*)["'`]""", text):
        consts[m.group(1)] = m.group(2).rstrip("/")
    for m in re.finditer(r"""([A-Z_]*(?:API|BASE|URL|ENDPOINT)[A-Z0-9_]*)\s*=\s*["'`](/(?:api|v\d+)[a-zA-Z0-9_/\-]*)["'`]""", text):
        consts.setdefault(m.group(1), m.group(2).rstrip("/"))
    # 默认常见语义别名
    consts.setdefault("API_BASE", "/api")
    return consts


def _extract_helper_api_map(text: str, consts: dict[str, str]) -> dict[str, str]:
    """识别封装 API URL 的小函数，如 streamUrlFor / mediaUrlFor。"""
    helpers: dict[str, str] = {}
    for m in re.finditer(r"(?:function\s+(\w+)|(?:const|let)\s+(\w+)\s*=\s*(?:\([^)]*\)|\w+)\s*=>)\s*\{([^}]{1,1200})\}", text):
        fname = m.group(1) or m.group(2)
        body = m.group(3)
        if not fname or not re.search(r"url|api|endpoint|stream|media|fetch", fname, re.I):
            continue
        pm = re.search(r"""\b([A-Z_][A-Z0-9_]*)(?:\.replace\([^)]*\))?\s*\+\s*["'`](/[a-zA-Z0-9_/\-]+)""", body)
        if pm:
            seg = pm.group(2).rstrip("/")
            if seg == "/media":
                helpers[fname] = "/api/media"
            else:
                base = consts.get(pm.group(1), "/api")
                helpers[fname] = f"{base}{seg}"
            continue
        pm2 = re.search(r"""["'`](/(?:api|v\d+)/[a-zA-Z0-9_/\-]+)""", body)
        if pm2:
            helpers[fname] = pm2.group(1)
    return helpers


def _infer_serverless_route(rel: str, text: str) -> list[dict[str, Any]]:
    """识别文件即路由的 Serverless / Pages Functions / Next App Router 接口（跳过 _ 开头内部模块）。"""
    routes: list[dict[str, Any]] = []
    if Path(rel).name.startswith("_"):
        return routes
    # Cloudflare Pages Functions: functions/api/foo.js -> /api/foo
    m_cf = re.match(r"^functions/(api/.+)\.(m?js|ts|tsx|jsx)$", rel, re.I)
    if m_cf:
        slug = re.sub(r"/index$", "", m_cf.group(1))
        slug = re.sub(r"\[\[?([^\]]+)\]?\]", r"{\1}", slug)
        path = "/" + slug.strip("/")
        methods = _detect_exported_http_methods(text)
        for meth in methods:
            routes.append({"method": meth, "path": path, "platform": "cloudflare_functions", "line": 1})
        return routes

    # Vercel / generic api/: api/foo.js -> /api/foo
    m_vc = re.match(r"^api/(.+)\.(m?js|ts|py|go)$", rel, re.I)
    if m_vc and not rel.startswith("api/_"):
        slug = re.sub(r"/index$", "", m_vc.group(1))
        slug = re.sub(r"\[([^\]]+)\]", r"{\1}", slug)
        path = "/api/" + slug.strip("/")
        methods = _detect_exported_http_methods(text)
        for meth in methods:
            routes.append({"method": meth, "path": path, "platform": "serverless_api", "line": 1})
        return routes

    # Next.js App Router: app/api/.../route.ts
    m_next = re.match(r"^(?:src/)?app/(api/.+)/route\.(m?js|ts|tsx)$", rel, re.I)
    if m_next:
        slug = re.sub(r"\[([^\]]+)\]", r"{\1}", m_next.group(1))
        methods = _detect_exported_http_methods(text)
        for meth in methods:
            routes.append({"method": meth, "path": "/" + slug.strip("/"), "platform": "nextjs_app_router", "line": 1})
        return routes

    # Next.js / Nuxt pages/api/...
    m_pages = re.match(r"^(?:src/)?(?:pages|server)/(api/.+)\.(m?js|ts)$", rel, re.I)
    if m_pages:
        slug = re.sub(r"/index$", "", m_pages.group(1))
        slug = re.sub(r"\[([^\]]+)\]", r"{\1}", slug)
        methods = _detect_exported_http_methods(text)
        for meth in methods:
            routes.append({"method": meth, "path": "/" + slug.strip("/"), "platform": "pages_api", "line": 1})
        return routes

    return routes


def _detect_exported_http_methods(text: str) -> list[str]:
    found: list[str] = []
    for m in re.finditer(r"\bexport\s+(?:async\s+)?function\s+onRequest(Get|Post|Put|Delete|Patch|Head|Options)?\b", text):
        suffix = m.group(1)
        if suffix:
            found.append(suffix.upper())
        else:
            # 通用 onRequest：检查内部是否按 request.method 分支
            inner_methods = re.findall(r"""(?:method\s*===?\s*|case\s+)["'](GET|POST|PUT|DELETE|PATCH|HEAD)["']""", text, re.I)
            if inner_methods:
                found.extend(x.upper() for x in inner_methods)
            else:
                found.append("ANY")
    for m in re.finditer(r"\bexport\s+(?:async\s+)?(?:function|const)\s+(GET|POST|PUT|DELETE|PATCH|HEAD)\b", text):
        found.append(m.group(1).upper())
    if not found:
        inner_methods = re.findall(r"""req\.method\s*===?\s*["'](GET|POST|PUT|DELETE|PATCH|HEAD)["']""", text, re.I)
        if inner_methods:
            found.extend(x.upper() for x in inner_methods)
        else:
            found.append("ANY")
    # 去重保序
    uniq: list[str] = []
    for x in found:
        if x not in uniq:
            uniq.append(x)
    return uniq


def _extract_request_response_contract(text: str) -> dict[str, Any]:
    """从接口处理器源码提取请求参数键、响应字段键、状态码、校验/权限线索。"""
    q_keys = set(re.findall(r"""searchParams\.get\(\s*["']([a-zA-Z0-9_]{1,40})["']""", text))
    q_keys.update(re.findall(r"""req\.query(?:\.|\[\s*["'])([a-zA-Z0-9_]{1,40})""", text))
    q_keys.update(re.findall(r"""request\.(?:GET|query_params)\.get\(\s*["']([a-zA-Z0-9_]{1,40})["']""", text))
    q_keys.update(re.findall(r"""url\.searchParams\.has\(\s*["']([a-zA-Z0-9_]{1,40})["']""", text))

    b_keys = set(re.findall(r"""\bbody\??\.([a-zA-Z_][a-zA-Z0-9_]{0,36})""", text))
    b_keys.update(re.findall(r"""\bdata\.get\(\s*["']([a-zA-Z0-9_]{1,40})["']""", text))
    b_keys.update(re.findall(r"""req\.body\??\.([a-zA-Z_][a-zA-Z0-9_]{0,36})""", text))

    statuses = sorted({int(s) for s in re.findall(r"""(?:status\s*[:=]\s*|status_code\s*[:=]\s*|writeHead\(\s*)([2-5]\d{2})\b""", text) if 200 <= int(s) <= 599})
    has_auth = bool(re.search(r"""\b(authorization|bearer|jwt|session|cookie|x-api-key|role|permission|is_authenticated|can_write|owner|admin|401|403|unauthorized|forbidden|service_role)\b""", text, re.I))
    has_validation = bool(re.search(r"""\b(validate|required|invalid|missing|zod|joi|pydantic|serializer|400|422|bad\s*request)\b|必填|不能为空|格式错误|无效|非法|超长""", text, re.I))
    has_cache = bool(re.search(r"""\b(cache|caches\.|lru|redis|etag|if-none-match|304|stale-while-revalidate|warm)\b|缓存""", text, re.I))
    has_range = bool(re.search(r"""\b(range|accept-ranges|content-range|206)\b""", text, re.I))
    has_fallback = bool(re.search(r"""\b(fallback|retry|retries|backoff|timeout|abortcontroller|catch)\b|兜底|重试|降级|换源|超时""", text, re.I))

    env_keys = sorted(set(re.findall(r"""(?:process\.env\.|os\.environ(?:\.get\(\s*["']|\[["'])|env\.)([A-Z][A-Z0-9_]{2,40})""", text)))
    return {
        "query_keys": sorted(q_keys)[:20],
        "body_keys": sorted(b_keys)[:20],
        "status_codes": statuses[:15],
        "has_auth": has_auth,
        "has_validation": has_validation,
        "has_cache": has_cache,
        "has_range": has_range,
        "has_fallback": has_fallback,
        "env_keys": env_keys[:15],
    }


def _python_route_declarations(rel: str, text: str):
    """定位真实 Python 调用和装饰器，绝不把注释/字符串内示例当作声明。"""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        return

    def dotted(node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            base = dotted(node.value)
            return f"{base}.{node.attr}" if base else ""
        return ""

    def literal_path(call):
        value = call.args[0] if call.args else None
        return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None

    decorators = {id(dec) for node in ast.walk(tree)
                  if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                  for dec in node.decorator_list}
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        path = literal_path(call)
        if not path:
            continue
        name = dotted(call.func)
        if name.rsplit(".", 1)[-1] in {"path", "re_path"} and len(call.args) >= 2:
            handler = dotted(call.args[1])
            clean = path.lstrip("^").rstrip("$")
            if not handler or "admin/" in clean and not clean.startswith("api/"):
                continue
            if clean.startswith(("api/", "/api/")) or "urls.py" in rel:
                yield "ANY", "/" + clean.lstrip("/"), call.lineno, handler, "django"
        if id(call) in decorators and "." in name:
            owner, _, verb = name.rpartition(".")
            if owner.lower() in {"app", "router", "bp", "api"} and verb.lower() in {
                "get", "post", "put", "delete", "patch", "route"
            }:
                yield "ANY" if verb.lower() == "route" else verb.upper(), path, call.lineno, "", "python_api"


def _extract_code_routes(rel: str, text: str, lines: list[str]) -> list[dict[str, Any]]:
    """跨语言提取后端 HTTP / Serverless / IPC 路由定义（多路由文件按局部窗口提取契约，防跨路由串味）。"""
    routes: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    file_contract = _extract_request_response_contract(text)

    def _window_contract(lineno: int, platform: str) -> dict[str, Any]:
        if platform in ("cloudflare_functions", "serverless_api", "nextjs_app_router", "pages_api"):
            return file_contract
        lo = max(0, lineno - 10)
        hi = min(len(lines), lineno + 45)
        return _extract_request_response_contract("\n".join(lines[lo:hi]))

    def _add(method: str, path: str, lineno: int, handler: str = "", platform: str = "http", extra: dict[str, Any] | None = None) -> None:
        clean_path = (path or "").strip()
        if not clean_path.startswith("/") and platform != "tauri_ipc":
            clean_path = "/" + clean_path
        if len(clean_path) > 200:
            return
        if clean_path in ("/", "/favicon.ico") and platform == "http":
            return
        if any(clean_path.lower().startswith(dp) for dp in DEV_INTERNAL_PATHS):
            return
        key = (method.upper(), clean_path, lineno)
        if key in seen:
            return
        seen.add(key)
        doc_summary = ""
        if platform in ("cloudflare_functions", "serverless_api", "nextjs_app_router", "pages_api"):
            doc_summary = _extract_file_summary(rel, text, lines, "javascript")
        else:
            above = lines[max(0, lineno - 6):max(0, lineno - 1)]
            doc_summary = _extract_file_summary(rel, "", above, "javascript")
        item = {
            "method": method.upper(),
            "path": clean_path,
            "file_path": rel,
            "line_number": lineno,
            "handler": handler[:100],
            "platform": platform,
            "doc_summary": doc_summary,
            "snippet": _snippet_at(lines, lineno, radius=1),
            **_window_contract(lineno, platform),
        }
        if extra:
            item.update(extra)
        routes.append(item)

    # 1. Serverless / 文件即路由
    for sr in _infer_serverless_route(rel, text):
        _add(sr["method"], sr["path"], sr["line"], handler=Path(rel).stem, platform=sr["platform"])

    if Path(rel).suffix.lower() == ".py":
        for method, path, lineno, handler, platform in _python_route_declarations(rel, text):
            _add(method, path, lineno, handler, platform)
        from .conditions import localize_handlers
        localize_handlers(rel, text, lines, routes, _extract_request_response_contract)
        return routes

    # 2. JS/TS Express / Fastify / Hono / Koa / Router
    for m in re.finditer(r"""\b(?:app|router|server|api|fastify|hono)\.(get|post|put|delete|patch|all|use)\s*\(\s*["'`](/(?:[^"'`]|\\.)*)["'`]""", text, re.I):
        meth = "ANY" if m.group(1).lower() in ("all", "use") else m.group(1).upper()
        path = m.group(2)
        if meth == "ANY" and not path.startswith("/api"):
            continue
        if not rel.endswith(".py"):
            _add(meth, path, _line_of(text, m.start()), platform="node_router")

    # 3. Raw Node/Deno/Go pathname 分发（如 server.mjs 的 url.pathname === '/api/audio'）
    for m in re.finditer(r"""pathname\s*(?:===?|==|\.startsWith\()\s*["'`](/(?:api|v\d+)[a-zA-Z0-9_/\-:{}]*)["'`]""", text):
        _add("ANY", m.group(1), _line_of(text, m.start()), platform="http_dispatch")
    for m in re.finditer(r"""\bcase\s+["'`](/(?:api|v\d+)[a-zA-Z0-9_/\-:{}]*)["'`]\s*:""", text):
        _add("ANY", m.group(1), _line_of(text, m.start()), platform="http_dispatch")
    # 路由表映射对象：{'/api/parse': parse, ...}（如 server.mjs）
    for m in re.finditer(r"""["'`](/(?:api|v\d+)[a-zA-Z0-9_/\-:{}]*)["'`]\s*:\s*([A-Za-z_]\w*)""", text):
        path = m.group(1)
        handler = m.group(2)
        if handler.lower() not in ("true", "false", "null", "none"):
            _add("ANY", path, _line_of(text, m.start()), handler=handler, platform="http_table")

    # 5. Go (Gin / Echo / Chi / Fiber / net/http)
    for m in re.finditer(r"""\b(?:[a-zA-Z_]\w*\.)?(GET|POST|PUT|DELETE|PATCH|HandleFunc|Handle)\s*\(\s*["'](/[^"']+)["']""", text):
        meth = "ANY" if "Handle" in m.group(1) else m.group(1).upper()
        _add(meth, m.group(2), _line_of(text, m.start()), platform="go_http")

    # 6. Java / Kotlin Spring Boot & JAX-RS
    for m in re.finditer(r"""@(Get|Post|Put|Delete|Patch|Request)Mapping\s*\(\s*(?:value\s*=\s*|path\s*=\s*)?["']([^"']+)["']""", text):
        meth = "ANY" if m.group(1) == "Request" else m.group(1).upper()
        _add(meth, m.group(2), _line_of(text, m.start()), platform="spring")

    # 7. Rust Actix / Axum / Rocket / Tauri commands
    for m in re.finditer(r"""#\[(get|post|put|delete|patch)\(\s*["']([^"']+)["']""", text, re.I):
        _add(m.group(1).upper(), m.group(2), _line_of(text, m.start()), platform="rust_http")
    for m in re.finditer(r"""#\[tauri::command\]\s*(?:pub\s+)?(?:async\s+)?fn\s+([a-zA-Z_]\w*)""", text):
        _add("IPC", f"tauri://{m.group(1)}", _line_of(text, m.start()), handler=m.group(1), platform="tauri_ipc")

    # 8. PHP Laravel / Ruby Rails / C# ASP.NET
    for m in re.finditer(r"""Route::(get|post|put|delete|patch)\s*\(\s*['"]([^'"]+)['"]""", text, re.I):
        _add(m.group(1).upper(), m.group(2), _line_of(text, m.start()), platform="laravel")
    for m in re.finditer(r"""\[Http(Get|Post|Put|Delete|Patch)\s*\(\s*["']([^"']+)["']""", text):
        _add(m.group(1).upper(), m.group(2), _line_of(text, m.start()), platform="aspnet")

    from .conditions import localize_handlers
    localize_handlers(rel, text, lines, routes, _extract_request_response_contract)
    return routes


def _extract_frontend_calls(rel: str, text: str, lines: list[str], base_line: int = 1, *, include_http=True) -> list[dict[str, Any]]:
    """提取前端对后端 API、Supabase 表、WebSocket、SSE 及 Tauri IPC 的调用点。"""
    calls: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()
    consts = _extract_url_constants(text)
    helpers = _extract_helper_api_map(text, consts)

    def _add(method: str, path: str, rel_line: int, kind: str = "http", raw_expr: str = "") -> None:
        if not include_http and kind in {"http", "http_helper"}:
            return
        clean = (path or "").strip()
        if not clean or clean.startswith(("/_headers", "/favicon", "/icons/")):
            return
        if any(clean.lower().startswith(dp) for dp in DEV_INTERNAL_PATHS):
            return
        if clean.endswith((".js", ".css", ".png", ".jpg", ".svg", ".webp", ".ico", ".json", ".webmanifest")):
            return
        lineno = base_line + rel_line - 1
        key = (method.upper(), clean, lineno)
        if key in seen:
            return
        seen.add(key)
        calls.append({
            "method": method.upper(),
            "path": clean,
            "kind": kind,
            "file_path": rel,
            "line_number": lineno,
            "raw_expr": raw_expr[:160],
            "snippet": _snippet_at(lines, lineno, radius=0),
        })

    # fetch(API_BASE + "/parse", { method: "POST" })
    for m in re.finditer(r"""\bfetch\s*\(\s*([^,\n)]{1,180})(?:,\s*(\{[^;]{0,300}))?""", text):
        arg = m.group(1).strip()
        opts = m.group(2) or ""
        meth_m = re.search(r"""method\s*:\s*["'](GET|POST|PUT|DELETE|PATCH|HEAD)["']""", opts, re.I)
        meth = meth_m.group(1).upper() if meth_m else "GET"
        ln = _line_of(text, m.start())

        # Case A: Supabase /rest/v1/table
        if "SUPABASE" in arg.upper() or "/rest/v1/" in arg:
            tbl_m = re.search(r"""/rest/v1/([a-zA-Z0-9_]+)""", arg)
            if tbl_m:
                _add(meth, f"/rest/v1/{tbl_m.group(1)}", ln, kind="supabase_rest", raw_expr=arg)
            else:
                _add(meth, "/rest/v1/{dynamic}", ln, kind="supabase_rest", raw_expr=arg)
            continue

        # Case B: CONST + "/path..."
        c_m = re.search(r"""\b([A-Z_][A-Z0-9_]*)\s*\+\s*["'`](/[^"'`?]+)(?:\?[^"'`]*)?["'`]""", arg)
        if c_m:
            base = consts.get(c_m.group(1), "/api")
            _add(meth, f"{base}{c_m.group(2)}", ln, kind="http", raw_expr=arg)
            continue

        # Case C: `${API_BASE}/path`
        t_m = re.search(r"""\$\{([A-Z_][A-Z0-9_]*)\}(/[^`?$]+)""", arg)
        if t_m:
            base = consts.get(t_m.group(1), "/api")
            _add(meth, f"{base}{t_m.group(2)}", ln, kind="http", raw_expr=arg)
            continue

        # Case D: helperUrlFor(...) -> mapped API path
        h_m = re.match(r"""^([A-Za-z_]\w*)\s*\(""", arg)
        if h_m and h_m.group(1) in helpers:
            _add(meth, helpers[h_m.group(1)], ln, kind="http_helper", raw_expr=arg)
            continue

        # Case E: direct literal "/api/..." or "`/api/...`"
        d_m = re.search(r"""["'`](/(?:api|v\d+|graphql|rest)[a-zA-Z0-9_/\-${}]*)(?:\?[^"'`]*)?["'`]""", arg)
        if d_m:
            p = re.sub(r"\$\{[^}]+\}", "{param}", d_m.group(1))
            _add(meth, p, ln, kind="http", raw_expr=arg)
            continue

    # axios.get/post/put/delete/patch("/api/...")
    for m in re.finditer(r"""\b(?:axios|http|client|api|request)\.(get|post|put|delete|patch)\s*(?:<[^>]+>)?\s*\(\s*["'`]([^"'`?]+)""", text, re.I):
        p = re.sub(r"\$\{[^}]+\}", "{param}", m.group(2))
        if p.startswith("/") or p.startswith("http"):
            _add(m.group(1).upper(), p, _line_of(text, m.start()), kind="http", raw_expr=m.group(0))

    # XMLHttpRequest.open("GET", "/api/...")
    for m in re.finditer(r"""\.open\(\s*["'](GET|POST|PUT|DELETE|PATCH)["']\s*,\s*["'`]([^"'`?]+)""", text, re.I):
        _add(m.group(1).upper(), m.group(2), _line_of(text, m.start()), kind="http", raw_expr=m.group(0))

    # EventSource / WebSocket
    for m in re.finditer(r"""new\s+(EventSource|WebSocket)\(\s*["'`]([^"'`?]+)""", text):
        kind = "sse" if m.group(1) == "EventSource" else "websocket"
        _add("WS" if kind == "websocket" else "GET", m.group(2), _line_of(text, m.start()), kind=kind, raw_expr=m.group(0))

    # Tauri IPC invoke('cmd')
    for m in re.finditer(r"""\binvoke\s*\(\s*["']([a-zA-Z_][a-zA-Z0-9_]*)["']""", text):
        _add("IPC", f"tauri://{m.group(1)}", _line_of(text, m.start()), kind="tauri_ipc", raw_expr=m.group(0))

    # 兼容 Supabase/REST 封装调用：sb("playlists?owner_token=...", { method: "PATCH" }) / sbRequest("tracks") / from("orders")
    for m in re.finditer(r"""\b(?:sb|sbRequest|supabaseFetch|restFetch|from)\s*\(\s*["']([a-z][a-z0-9_]{2,40})(?:\?[^"']*)?["'](?:\s*,\s*(\{[^;]{0,220}))?""", text):
        tbl = m.group(1)
        opts = m.group(2) or ""
        if tbl not in ("true", "false", "null", "select", "insert", "update", "delete", "utf8", "string", "object", "number"):
            meth_m = re.search(r"""method\s*:\s*["'](GET|POST|PUT|DELETE|PATCH)["']""", opts, re.I)
            meth = meth_m.group(1).upper() if meth_m else "ANY"
            _add(meth, f"/rest/v1/{tbl}", _line_of(text, m.start()), kind="supabase_rest", raw_expr=m.group(0))

    return calls


def _extract_db_models(rel: str, text: str, lines: list[str]) -> list[dict[str, Any]]:
    """提取 SQL CREATE TABLE / Prisma / Django / SQLAlchemy / GORM / JPA / Drizzle 数据模型。"""
    models: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. SQL CREATE TABLE
    if rel.lower().endswith(".sql") or "CREATE TABLE" in text.upper():
        for m in re.finditer(r"""CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:["`\[]?\w+["`\]]?\.)?["`\[]?([a-zA-Z_][a-zA-Z0-9_]*)["`\]]?\s*\((.*?)\)\s*;""", text, re.I | re.S):
            tname = m.group(1)
            body = m.group(2)
            lineno = _line_of(text, m.start())
            cols: list[dict[str, str]] = []
            fks: list[str] = []
            for raw_line in body.splitlines():
                ln = raw_line.strip().rstrip(",")
                if not ln or ln.startswith("--"):
                    continue
                fk_m = re.search(r"""REFERENCES\s+(?:public\.)?["`]?([a-zA-Z_][a-zA-Z0-9_]*)["`]?""", ln, re.I)
                if fk_m:
                    fks.append(fk_m.group(1))
                if re.match(r"^(?:PRIMARY\s+KEY|UNIQUE|CONSTRAINT|FOREIGN\s+KEY|CHECK|INDEX|KEY)\b", ln, re.I):
                    continue
                cm = re.match(r"""^["`\[]?([a-zA-Z_][a-zA-Z0-9_]*)["`\]]?\s+([a-zA-Z0-9_()]+)""", ln)
                if cm:
                    cols.append({"name": cm.group(1), "type": cm.group(2)[:30]})
            if tname not in seen:
                seen.add(tname)
                models.append({
                    "name": tname,
                    "kind": "sql_table",
                    "file_path": rel,
                    "line_number": lineno,
                    "fields": cols[:24],
                    "relations": sorted(set(fks)),
                    "snippet": _snippet_at(lines, lineno, radius=1),
                })

    # 2. Prisma model Foo { ... }
    if rel.lower().endswith(".prisma"):
        for m in re.finditer(r"""\bmodel\s+([A-Z]\w*)\s*\{([^}]+)\}""", text):
            name = m.group(1)
            lineno = _line_of(text, m.start())
            fields = []
            for ln in m.group(2).splitlines():
                cm = re.match(r"\s*([a-zA-Z_]\w*)\s+([A-Za-z0-9_\[\]?]+)", ln)
                if cm and not cm.group(1).startswith("@@"):
                    fields.append({"name": cm.group(1), "type": cm.group(2)})
            if name not in seen:
                seen.add(name)
                models.append({"name": name, "kind": "prisma_model", "file_path": rel, "line_number": lineno, "fields": fields[:24], "relations": [], "snippet": _snippet_at(lines, lineno, 1)})

    # 3. Python Django / SQLAlchemy / Pydantic models
    if rel.lower().endswith(".py"):
        for m in re.finditer(r"""^class\s+([A-Z]\w*)\s*\(([^)]*(?:Model|Base|BaseModel|SQLModel)[^)]*)\):""", text, re.M):
            name = m.group(1)
            if name.endswith("Meta"):
                continue
            lineno = _line_of(text, m.start())
            block = text[m.end():m.end() + 1200]
            fields = []
            rels = []
            for fm in re.finditer(r"""^\s{4}([a-z_]\w*)\s*=\s*(?:models\.)?(CharField|TextField|IntegerField|BooleanField|ForeignKey|OneToOneField|ManyToManyField|JSONField|DateTimeField|FloatField|Column)""", block, re.M):
                fields.append({"name": fm.group(1), "type": fm.group(2)})
            for rm in re.finditer(r"""(?:ForeignKey|OneToOneField|ManyToManyField)\(\s*["']?(?:\w+\.)?([A-Z]\w*)""", block):
                rels.append(rm.group(1))
            if name not in seen:
                seen.add(name)
                models.append({"name": name, "kind": "python_model", "file_path": rel, "line_number": lineno, "fields": fields[:24], "relations": sorted(set(rels)), "snippet": _snippet_at(lines, lineno, 1)})

    # 4. Drizzle / TypeORM / JPA / GORM
    for m in re.finditer(r"""\b(?:pgTable|mysqlTable|sqliteTable)\s*\(\s*["']([a-zA-Z_]\w*)["']""", text):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            models.append({"name": m.group(1), "kind": "drizzle_table", "file_path": rel, "line_number": _line_of(text, m.start()), "fields": [], "relations": [], "snippet": _snippet_at(lines, _line_of(text, m.start()), 0)})
    for m in re.finditer(r"""@Entity(?:\([^)]*\))?\s*(?:@Table\([^)]*\)\s*)?(?:public\s+)?(?:export\s+)?class\s+([A-Z]\w*)""", text):
        if m.group(1) not in seen:
            seen.add(m.group(1))
            models.append({"name": m.group(1), "kind": "entity_model", "file_path": rel, "line_number": _line_of(text, m.start()), "fields": [], "relations": [], "snippet": _snippet_at(lines, _line_of(text, m.start()), 0)})

    return models


def _extract_ui_views_and_storage(rel: str, text: str, lines: list[str], base_line: int = 1) -> tuple[list[dict[str, Any]], list[str]]:
    """提取前端页面/页签/路由定义与本地存储键（localStorage/indexedDB/caches）。"""
    views: list[dict[str, Any]] = []
    seen_v: set[str] = set()
    storage_keys: set[str] = set()

    # Vue/React Router paths
    for m in re.finditer(r"""\bpath\s*:\s*["'](/[a-zA-Z0-9_/\-:{}]*)["']""", text):
        p = m.group(1)
        if p not in ("/", "/*") and p not in seen_v:
            seen_v.add(p)
            views.append({"name": p, "kind": "spa_route", "file_path": rel, "line_number": base_line + _line_of(text, m.start()) - 1})

    # data-tab / data-view / data-page
    for m in re.finditer(r"""data-(?:tab|view|page)\s*=\s*["']([a-zA-Z0-9_\-]{2,40})["']""", text):
        v = m.group(1)
        if v not in seen_v and len(views) < 60:
            seen_v.add(v)
            views.append({"name": v, "kind": "ui_tab", "file_path": rel, "line_number": base_line + _line_of(text, m.start()) - 1})

    # 存储/离线缓存
    for m in re.finditer(r"""(?:localStorage|sessionStorage)\.(?:getItem|setItem|removeItem)\(\s*["']([a-zA-Z0-9_\-.:]{2,60})["']""", text):
        storage_keys.add(f"storage:{m.group(1)}")
    for m in re.finditer(r"""indexedDB\.open\(\s*["']([a-zA-Z0-9_\-.:]{2,60})["']""", text):
        storage_keys.add(f"indexedDB:{m.group(1)}")
    for m in re.finditer(r"""caches\.open\(\s*["']([a-zA-Z0-9_\-.:]{2,60})["']""", text):
        storage_keys.add(f"cache:{m.group(1)}")
    # 常量存储键（如 const KEY = 'bm_...'）
    for m in re.finditer(r"""(?:STORAGE_KEY|CACHE_NAME|DB_NAME|STORE_NAME)\s*=\s*["']([a-zA-Z0-9_\-.:]{2,60})["']""", text):
        storage_keys.add(f"cache_key:{m.group(1)}")

    return views, sorted(storage_keys)[:30]


def _extract_test_cases(rel: str, text: str, lines: list[str]) -> list[dict[str, Any]]:
    tests: list[dict[str, Any]] = []
    # JS/TS describe/it/test/assert
    for m in re.finditer(r"""\b(?:it|test|describe)\s*\(\s*["'`]([^"'`\n]{3,120})["'`]""", text):
        tests.append({"name": m.group(1).strip(), "file_path": rel, "line_number": _line_of(text, m.start()), "snippet": _snippet_at(lines, _line_of(text, m.start()), 0)})
    # Python def test_xxx
    for m in re.finditer(r"""^\s*(?:async\s+)?def\s+(test_[a-zA-Z0-9_]+)\s*\(""", text, re.M):
        tests.append({"name": m.group(1), "file_path": rel, "line_number": _line_of(text, m.start()), "snippet": _snippet_at(lines, _line_of(text, m.start()), 0)})
    # 自定义 Node verify/e2e 脚本里的 ok/check 名称
    if not tests and _is_test_file(rel):
        for m in re.finditer(r"""\b(?:check|assert|expect|step|log)\s*\(\s*["'`]([^"'`\n]{4,100})["'`]""", text):
            tests.append({"name": m.group(1).strip(), "file_path": rel, "line_number": _line_of(text, m.start()), "snippet": _snippet_at(lines, _line_of(text, m.start()), 0)})
    return tests


def _extract_headers_and_nfr(root: Path, rel: str, text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    name = Path(rel).name.lower()
    if name == "_headers":
        for i, ln in enumerate(text.splitlines(), 1):
            s = ln.strip()
            if ":" in s and not s.startswith("#"):
                items.append({"kind": "security_header", "file_path": rel, "line_number": i, "detail": s[:180]})
    elif name == "sw.js":
        items.append({"kind": "pwa_offline", "file_path": rel, "line_number": 1, "detail": "检测到 Service Worker 离线缓存与资源代理能力"})
    elif name in ("manifest.webmanifest", "manifest.json"):
        items.append({"kind": "pwa_manifest", "file_path": rel, "line_number": 1, "detail": "检测到 PWA Web App Manifest 配置"})
    elif name == "wrangler.toml":
        items.append({"kind": "deploy_cloudflare", "file_path": rel, "line_number": 1, "detail": "检测到 Cloudflare Workers/Pages 部署配置"})
    elif name == "capacitor.config.json":
        items.append({"kind": "mobile_capacitor", "file_path": rel, "line_number": 1, "detail": f"检测到 Capacitor 原生壳配置（{rel}）"})
    elif name == "cargo.toml" and "tauri" in text.lower():
        items.append({"kind": "desktop_tauri", "file_path": rel, "line_number": 1, "detail": f"检测到 Tauri 桌面端配置（{rel}）"})
    return items


def _detect_frameworks(rel: str, text: str, frameworks: set[str]) -> None:
    name = Path(rel).name.lower()
    if name == "package.json":
        try:
            pkg = json.loads(text)
            deps = {**(pkg.get("dependencies") or {}), **(pkg.get("devDependencies") or {})}
            mapping = {
                "vue": "Vue", "react": "React", "next": "Next.js", "nuxt": "Nuxt",
                "svelte": "Svelte", "@angular/core": "Angular", "express": "Express",
                "fastify": "Fastify", "hono": "Hono", "koa": "Koa", "@nestjs/core": "NestJS",
                "vite": "Vite", "@capacitor/core": "Capacitor", "@tauri-apps/api": "Tauri",
                "electron": "Electron", "prisma": "Prisma", "@supabase/supabase-js": "Supabase",
                "element-plus": "Element Plus", "tailwindcss": "TailwindCSS", "wrangler": "Cloudflare Wrangler",
                "@playwright/test": "Playwright", "jsdom": "jsdom",
            }
            for k, label in mapping.items():
                if k in deps:
                    frameworks.add(label)
        except ValueError:
            pass
    elif name in ("requirements.txt", "pyproject.toml"):
        low = text.lower()
        for k, label in [("django", "Django"), ("fastapi", "FastAPI"), ("flask", "Flask"), ("sqlalchemy", "SQLAlchemy"), ("pydantic", "Pydantic"), ("pytest", "pytest")]:
            if k in low:
                frameworks.add(label)
    elif name == "go.mod":
        for k, label in [("gin-gonic/gin", "Gin"), ("labstack/echo", "Echo"), ("gofiber/fiber", "Fiber"), ("go-chi/chi", "Chi"), ("gorm.io/gorm", "GORM")]:
            if k in text:
                frameworks.add(label)
    elif name == "cargo.toml":
        low = text.lower()
        for k, label in [("tauri", "Tauri"), ("axum", "Axum"), ("actix-web", "Actix-Web"), ("rocket", "Rocket")]:
            if k in low:
                frameworks.add(label)
    elif name in ("pom.xml", "build.gradle", "build.gradle.kts"):
        if "spring" in text.lower():
            frameworks.add("Spring Boot")
    elif name == "wrangler.toml":
        frameworks.add("Cloudflare Pages/Workers")
    elif name == "supabase" or "supabase/" in rel.lower():
        frameworks.add("Supabase/PostgreSQL")


def _extract_chinese_feature_labels(rel: str, text: str) -> list[str]:
    """从代码字面量/HTML 标题提取高密度中文业务词，辅助模块命名与摘要（跳过长注释）。"""
    labels: Counter[str] = Counter()
    for m in re.finditer(r"""<(?:h[1-4]|title|button|label|option)[^>]*>([^<]{2,20})<""", text, re.I):
        s = m.group(1).strip()
        if re.search(r"[\u4e00-\u9fff]{2,}", s) and not re.search(r"[{}<>]", s):
            labels[s] += 1
    for m in re.finditer(r"""(?:aria-label|placeholder|title)\s*=\s*["']([^"'\n]{2,24})["']""", text):
        s = m.group(1).strip()
        if re.search(r"[\u4e00-\u9fff]{2,}", s):
            labels[s] += 1
    return [k for k, _ in labels.most_common(12)]


def _extract_file_summary(rel: str, text: str, lines: list[str], lang: str) -> str:
    """提取文件顶部有业务价值的用途说明（跳过拆包/脚手架模板注释），供 PRD 用业务语言描述。"""
    noise_re = re.compile(
        r"^(eslint|prettier|ts-|@ts|type:|encoding|!|原为\s*index\.html|本文件声明的全局函数|用法[:：]|->|https?://|POST\s+/api|GET\s+/api|@license|copyright)",
        re.I,
    )
    snippets: list[str] = []
    for ln in lines[:16]:
        s = ln.strip()
        if not s:
            continue
        if s.startswith(("//", "#", "/*", "*")):
            cleaned = re.sub(r"^[/#*!\-\s]+|\*/$", "", s).strip()
            cleaned = re.sub(r"^.*?按需加载模块[:：]\s*", "", cleaned)
            cleaned = re.sub(r"^[\w.-]+\.(?:m?js|ts|py)\s*[—\-–:]\s*", "", cleaned)
            if len(cleaned) >= 6 and not noise_re.search(cleaned):
                if cleaned not in snippets:
                    snippets.append(cleaned)
                if len(snippets) >= 3:
                    break
        elif snippets:
            break
    return "；".join(snippets)[:280]


def _resolve_local_import(from_rel: str, imp: str, all_files_set: set[str]) -> str | None:
    if not imp or not imp.startswith("."):
        return None
    from_dir = Path(from_rel).parent
    raw_target = (from_dir / imp).as_posix()
    # 手动规范化 .. 和 .
    parts: list[str] = []
    for seg in raw_target.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
        else:
            parts.append(seg)
    norm = "/".join(parts)
    candidates = [norm]
    for ext in (".js", ".mjs", ".ts", ".tsx", ".jsx", ".py", "/index.js", "/index.ts"):
        candidates.append(norm + ext)
    for c in candidates:
        if c in all_files_set:
            return c
    return None


def scan_repository(root: Path, role: str = "fullstack", source_name: str = "") -> dict[str, Any]:
    """扫描单个代码仓库目录，返回标准化白盒知识图谱。"""
    from .product_facts import operations_from_json, test_references
    from .frontend_transport import TransportIndex
    transport = TransportIndex()
    digests, contracts, test_calls = {}, [], []
    unreadable = 0
    lang_counts: Counter[str] = Counter()
    lang_loc: Counter[str] = Counter()
    frameworks: set[str] = set()
    files_meta: list[dict[str, Any]] = []
    backend_routes: list[dict[str, Any]] = []
    frontend_calls: list[dict[str, Any]] = []
    db_models: list[dict[str, Any]] = []
    ui_views: list[dict[str, Any]] = []
    storage_keys: set[str] = set()
    tests: list[dict[str, Any]] = []
    nfr_items: list[dict[str, Any]] = []
    raw_imports: list[tuple[str, str]] = []
    all_files_set: set[str] = set()
    all_env_keys: set[str] = set()
    platforms: set[str] = set()
    scanned_count = 0
    truncated = False

    candidates: list[tuple[str, Path]] = []
    for p in sorted(root.rglob("*")):
        if p.is_symlink() or not p.is_file():
            continue
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        if _should_skip_file(rel, p):
            continue
        ext = p.suffix.lower()
        name_low = p.name.lower()
        if ext in TEXT_CODE_EXTS or name_low in ("_headers", "dockerfile", "go.mod", "cargo.toml", "pom.xml", "gemfile", "requirements.txt", "pyproject.toml"):
            candidates.append((rel, p))
            all_files_set.add(rel)
        if len(candidates) >= MAX_FILES_PER_REPO:
            truncated = True
            break

    # 识别多端形态
    for rel, _ in candidates:
        low = rel.lower()
        if low.startswith("app-android/") or low.endswith(".kt"):
            platforms.add("Android")
        if low.startswith("app-ios/") or low.endswith(".swift"):
            platforms.add("iOS")
        if low.startswith("app-car/"):
            platforms.add("Car/车机")
        if low.startswith("desktop/") or "src-tauri/" in low:
            platforms.add("Desktop (Tauri)")
        if low.startswith("functions/api/"):
            platforms.add("Cloudflare Functions")
        if low.startswith("api/"):
            platforms.add("Serverless API")
        if low.startswith("supabase/"):
            platforms.add("Supabase SQL")
        if low == "sw.js":
            platforms.add("PWA/Web")

    for rel, p in candidates:
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            unreadable += 1
            continue
        digests[rel] = hashlib.sha256(text.encode()).hexdigest()
        scanned_count += 1
        lines = text.splitlines()
        ext = p.suffix.lower()
        lang = EXT_TO_LANG.get(ext, "config")
        lang_counts[lang] += 1
        lang_loc[lang] += len(lines)

        _detect_frameworks(rel, text, frameworks)
        nfr_items.extend(_extract_headers_and_nfr(root, rel, text))

        if lang == "json":
            contracts.extend(operations_from_json(text, rel))
        if lang in ("json", "toml", "yaml", "css"):
            # 配置/样式文件只提取框架与 NFR，不当作源码解析
            if p.name.lower() == "manifest.webmanifest":
                platforms.add("PWA/Web")
            continue

        file_is_test = _is_test_file(rel)
        if file_is_test:
            tests.extend(_extract_test_cases(rel, text, lines))
            test_calls.extend(test_references(text, rel))
            continue

        # 提取函数与 import（HTML 取内联 <script> 块并保留真实行号）
        funcs: list[dict[str, Any]] = []
        imports: list[str] = []
        if lang == "html":
            blocks = _extract_inline_scripts_from_html(text)
            for start_line, body, script_lang in blocks:
                if role != "backend":
                    transport.add(rel, start_line, body, _get_ts_parser(script_lang))
                bf, bi = _extract_ts_functions_and_imports(script_lang, body, base_line=start_line)
                funcs.extend(bf[:80])
                imports.extend(bi)
                # HTML 内联脚本的前端 API 调用（带精确偏移行号！）
                frontend_calls.extend(_extract_frontend_calls(rel, body, lines, base_line=start_line, include_http=False))
                v_items, sk = _extract_ui_views_and_storage(rel, body, lines, base_line=start_line)
                ui_views.extend(v_items)
                storage_keys.update(sk)
            v_html, sk_html = _extract_ui_views_and_storage(rel, text, lines, base_line=1)
            ui_views.extend(v_html)
            storage_keys.update(sk_html)
        elif lang in ("javascript", "typescript", "tsx", "python", "java", "go", "rust", "kotlin", "swift", "csharp", "php", "ruby"):
            funcs, imports = _extract_ts_functions_and_imports(lang, text, base_line=1)

        for imp in imports[:60]:
            raw_imports.append((rel, imp))

        is_be = role == "backend" or (role == "fullstack" and _is_backend_hint(rel, text))
        is_fe = role == "frontend" or (role == "fullstack" and _is_frontend_hint(rel, text))

        file_routes: list[dict[str, Any]] = []
        if is_be:
            file_routes = _extract_code_routes(rel, text, lines)
            backend_routes.extend(file_routes)
            for r in file_routes:
                all_env_keys.update(r.get("env_keys") or [])

        js = lang in {"javascript", "typescript", "tsx"}
        if js and role != "backend":
            # Index dependencies even when in a generic services/ directory;
            # only emit from files identified as possible browser code.
            transport.add(rel, 1, text, _get_ts_parser(lang), emit=is_fe or not is_be)
        file_calls: list[dict[str, Any]] = []
        if is_fe and lang != "html":
            # These match JS browser APIs, not Python/Go/etc. comments or code
            # generators containing JS examples. Preserve native UI detection.
            if js:
                file_calls = _extract_frontend_calls(rel, text, lines, base_line=1, include_http=False)
                frontend_calls.extend(file_calls)
            v_items, sk = _extract_ui_views_and_storage(rel, text, lines, base_line=1)
            ui_views.extend(v_items)
            storage_keys.update(sk)
        elif js and not is_be:
            # 兜底：若角色未标记但源码含 fetch/axios 调用也提取
            if re.search(r"\b(fetch|axios|EventSource|WebSocket)\s*\(", text):
                file_calls = _extract_frontend_calls(rel, text, lines, base_line=1, include_http=False)
                frontend_calls.extend(file_calls)

        file_models = _extract_db_models(rel, text, lines)
        db_models.extend(file_models)

        env_refs = re.findall(r"""(?:process\.env\.|os\.environ(?:\.get\(\s*["']|\[["'])|env\.)([A-Z][A-Z0-9_]{2,40})""", text)
        all_env_keys.update(env_refs)

        ui_labels = _extract_chinese_feature_labels(rel, text) if (is_fe or lang == "html") else []
        summary = _extract_file_summary(rel, text, lines, lang)

        files_meta.append({
            "file_path": rel,
            "repo_role": role,
            "language": lang,
            "loc": len(lines),
            "is_backend": is_be,
            "is_frontend": is_fe,
            "summary": summary,
            "functions": [f["name"] for f in funcs[:20]],
            "ui_labels": ui_labels,
            "route_count": len(file_routes),
            "call_count": len(file_calls),
            "model_count": len(file_models),
        })

    frontend_calls.extend(transport.rows())
    fe_counts = Counter(v["file_path"] for v in frontend_calls)
    for f in files_meta:
        f["call_count"] = fe_counts.get(f["file_path"], 0)

    # Django 路由与跨文件真实处理函数关联（仅静态解析被测源码）。
    from .django_routes import resolve_django_routes
    backend_routes = resolve_django_routes(root, backend_routes, all_files_set, _extract_request_response_contract)
    from .service_facts import enrich_service_routes
    backend_routes = enrich_service_routes(root, backend_routes, all_files_set)

    # 解析文件间 import 边
    import_edges: list[tuple[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()
    for src, imp in raw_imports:
        dst = _resolve_local_import(src, imp, all_files_set)
        if dst and dst != src and (src, dst) not in seen_edges:
            seen_edges.add((src, dst))
            import_edges.append((src, dst))

    return {
        "repo_role": role,
        "source_name": source_name or role,
        "root_path": str(root),
        "scanned_files": scanned_count,
        "truncated": truncated, "unreadable": unreadable,
        "digests": digests, "contracts": contracts, "test_references": test_calls,
        "languages": dict(lang_counts.most_common()),
        "language_loc": dict(lang_loc.most_common()),
        "frameworks": sorted(frameworks),
        "platforms": sorted(platforms) or ["Web"],
        "files": files_meta,
        "backend_routes": backend_routes,
        "frontend_calls": frontend_calls,
        "frontend_transport_gaps": transport.gaps,
        "frontend_transport_unresolved": transport.unresolved,
        "db_models": db_models,
        "ui_views": ui_views,
        "storage_keys": sorted(storage_keys)[:40],
        "tests": tests,
        "nfr_items": nfr_items[:80],
        "env_keys": sorted(all_env_keys)[:40],
        "import_edges": import_edges[:600],
    }
