"""Loopback-only test applications. Keep the independent scoring sheet outside both source roots."""
from contextlib import contextmanager
from hashlib import sha256
import importlib.util
from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep
from urllib.error import HTTPError
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent


def frozen():
    for line in (HERE/"frozen.sha256").read_text().splitlines():
        expected, name = line.split()
        if sha256((HERE/name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"输入已变化 {name}")


@contextmanager
def serve(name):
    import uvicorn
    spec = importlib.util.spec_from_file_location(name, HERE/name/"main.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    log = []

    @module.app.middleware("http")
    async def observe(request, next_step):
        log.append((request.method, request.url.path))
        return await next_step(request)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(module.app, log_level="error", access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets":[sock]}, daemon=True)
        thread.start()
        try:
            end = monotonic()+10
            while not server.started:
                if monotonic()>end or not thread.is_alive():
                    raise RuntimeError("本机测试应用启动失败")
                sleep(.025)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}", log
        finally:
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    frozen()
    for name, tests in {"editor":[("",403), ("?role=editor",200), ("?role=editor&size=25",422)],
                        "greenhouse":[("",200), ("?hours=0",400), ("?hours=73",422), ("?sensor=offline",503)]}.items():
        with serve(name) as (url, requests):
            for query, expected in tests:
                try:
                    with urlopen(url+"/api/query"+query,timeout=4) as response:
                        code = response.status
                except HTTPError as exc:
                    code = exc.code
                assert code==expected,(code,expected)
            print(name,len(tests),"GET 核对通过")
