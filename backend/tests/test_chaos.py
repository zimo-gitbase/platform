"""容错域阶段 5 F1 验收：Toxiproxy 编排——白名单拦截、代理创建/加 toxic/清理、
基线与故障观测、两种预期判定。守护进程用桩 HTTP 服务模拟其 REST API；
真实二进制联调在实机冒烟中另行验证。
"""
import json, os, socket, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from django.test import TestCase as DjangoTestCase, Client


class _Forwarder(threading.Thread):
    """极简 TCP 转发（模拟 Toxiproxy 的数据面）：监听端口 → 上游，一连接一线程双向管道。"""

    def __init__(self, listen_port: int, upstream_host: str, upstream_port: int):
        super().__init__(daemon=True)
        self.listen_port = listen_port
        self.upstream = (upstream_host, upstream_port)
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", listen_port))
        self.sock.listen(5)
        self.stopped = False

    def run(self):
        while not self.stopped:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn):
        try:
            up = socket.create_connection(self.upstream, timeout=5)
        except OSError:
            conn.close()
            return

        def pipe(src, dst):
            try:
                while True:
                    data = src.recv(65536)
                    if not data:
                        break
                    dst.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        threading.Thread(target=pipe, args=(conn, up), daemon=True).start()
        pipe(up, conn)
        conn.close()
        up.close()

    def stop(self):
        self.stopped = True
        try:
            self.sock.close()
        except OSError:
            pass


class _ToxiStub(BaseHTTPRequestHandler):
    proxies = {}
    forwarders = {}

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/proxies":
            self._json(200, list(type(self).proxies.values()))
        else:
            self._json(404, {})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/proxies":
            type(self).proxies[payload["name"]] = {"name": payload["name"],
                                                   "listen": payload["listen"],
                                                   "upstream": payload["upstream"], "toxics": []}
            listen_port = int(payload["listen"].rsplit(":", 1)[1])
            uh, up = payload["upstream"].rsplit(":", 1)
            fwd = _Forwarder(listen_port, uh, int(up))
            fwd.start()
            type(self).forwarders[payload["name"]] = fwd
            self._json(201, type(self).proxies[payload["name"]])
        elif self.path.startswith("/proxies/") and self.path.endswith("/toxics"):
            name = self.path.split("/")[2]
            type(self).proxies[name]["toxics"].append(payload)
            self._json(200, payload)
        else:
            self._json(404, {})

    def do_DELETE(self):
        if self.path.startswith("/proxies/"):
            name = self.path.split("/")[2]
            type(self).proxies.pop(name, None)
            fwd = type(self).forwarders.pop(name, None)
            if fwd:
                fwd.stop()
            self._json(200, {})

    def log_message(self, *args):
        pass


class ChaosTest(DjangoTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _ToxiStub)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        # 被演练的“上游”：一个立即响应的本地小服务
        import http.server as hs

        class _Up(BaseHTTPRequestHandler):
            def do_GET(self):
                body = b"ok"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _Up)
        cls.upstream_port = cls.upstream.server_address[1]
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.upstream.shutdown()
        super().tearDownClass()

    def setUp(self):
        _ToxiStub.proxies = {}
        _ToxiStub.forwarders = {}
        self.client = Client()
        resp = self.client.post("/api/projects/", data=json.dumps({"name": "容错", "key": "CHAOS"}),
                                content_type="application/json")
        self.project_id = resp.json()["id"]
        os.environ["TOXIPROXY_URL"] = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        os.environ.pop("TOXIPROXY_URL", None)

    def post(self, payload):
        return self.client.post(f"/api/projects/{self.project_id}/chaos-runs",
                                data=json.dumps(payload), content_type="application/json")

    def test_whitelist_blocks_public_target(self):
        body = self.post({"target_url": "https://example.com/api", "toxic_type": "latency"}).json()
        self.assertEqual(body["status"], "skipped")
        self.assertIn("白名单", body["note"])

    def test_latency_run_cleans_up(self):
        # limit_data 型预期：桩代理不真正注入延迟，但编排链（基线→建代理→加 toxic→观测→清理）须完整，
        # 预期用 completes 且不设上限，判定应通过且代理被删除。
        body = self.post({
            "name": "延迟演练", "toxic_type": "latency",
            "target_url": f"http://127.0.0.1:{self.upstream_port}/health",
            "params": {"latency_ms": 300}, "expectation": {"mode": "completes"}}).json()
        self.assertEqual(body["status"], "passed")
        self.assertIn("baseline_ms", body["observed"])
        self.assertIn("fault_ms", body["observed"])
        self.assertTrue(body["observed"]["cleaned"])
        self.assertEqual(_ToxiStub.proxies, {})
