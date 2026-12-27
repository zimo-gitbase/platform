"""Serve the built frontend and real Django APIs on loopback with a fresh, temporary database."""
import argparse
import mimetypes
import os
import sys
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = (ROOT / "frontend/dist").resolve()


class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


def make_application(db_path):
    # Do not import local project settings, model or service credentials into the isolated demo.
    permitted = {"PATH", "HOME", "VIRTUAL_ENV", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR",
                 "PLAYWRIGHT_BROWSERS_PATH", "CHROMIUM_PATH", "XDG_CACHE_HOME"}
    for name in list(os.environ):
        if name not in permitted:
            os.environ.pop(name)
    os.environ.update(PLATFORM_SKIP_DOTENV="1", DB_ENGINE="sqlite", SQLITE_PATH=str(db_path),
                      PLATFORM_AUTH_REQUIRED="0", DJANGO_SETTINGS_MODULE="config.settings",
                      PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PLATFORM_AUTOFIX="0")
    sys.path.insert(0, str(ROOT / "backend"))
    from django.core.management import call_command
    from django.core.wsgi import get_wsgi_application
    app = get_wsgi_application()
    call_command("migrate", interactive=False, verbosity=0)

    def serve(environ, start):
        path = environ["PATH_INFO"]
        if path.startswith("/api/"):
            return app(environ, start)
        file = (FRONTEND / path.lstrip("/")).resolve()
        if not file.is_relative_to(FRONTEND) or not file.is_file():
            file = FRONTEND / "index.html"
        mime = mimetypes.guess_type(str(file))[0] or "application/octet-stream"
        start("200 OK", [("Content-Type", mime), ("Content-Length", str(file.stat().st_size))])
        return [file.read_bytes()]

    return serve


def start(stack, server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return f"http://127.0.0.1:{server.server_port}"


def demo(output, port, keep):
    if not (FRONTEND / "index.html").is_file():
        raise SystemExit("请先在 frontend 中运行 npm ci 和 npm run build")
    with tempfile.TemporaryDirectory(prefix="seat-platform-") as temp, ExitStack() as stack:
        app = make_application(Path(temp) / "review.sqlite3")
        from acceptance import exercise
        from fixture import fixture
        server = stack.enter_context(make_server("127.0.0.1", port, app, LocalServer, QuietHandler))
        base = start(stack, server)
        result = exercise(base, output)
        print("验收已完成", result["report"], str(output / "acceptance.json"), flush=True)
        if keep:
            faulty = start(stack, stack.enter_context(fixture()))
            fixed = start(stack, stack.enter_context(fixture(fixed=True)))
            print("复核页面", base + result["review"], "\n错误版", faulty, "\n修正版", fixed,
                  "\n按 Ctrl+C 结束并清理临时库", flush=True)
            try:
                threading.Event().wait()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--keep", action="store_true", help="验收后保留页面与两套本地被测样例，直至手动停止")
    args = parser.parse_args()
    demo(args.output, args.port, args.keep)
