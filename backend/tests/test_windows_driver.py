"""Windows WinAppDriver 驱动：假服务验证协议、截图落盘、不可达语义。"""
import base64
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from django.test import TestCase, override_settings

from apps.executions.drivers import WindowsDriver


class FakeWinApp(BaseHTTPRequestHandler):
    deleted = {"v": False}

    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        raw = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/status":
            return self._send({"status": 0, "value": {"ready": True}})
        if self.path.endswith("/screenshot"):
            return self._send({"status": 0, "value": base64.b64encode(b"\x89PNG\r\n\x1a\nwin").decode()})
        return self._send({"status": 0, "value": None})

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"{}")
        if self.path == "/session":
            return self._send({"status": 0, "sessionId": "win-1", "value": {}})
        if self.path.endswith("/element"):
            return self._send({"status": 0, "value": {"ELEMENT": "e1"}})
        return self._send({"status": 0, "value": None})

    def do_DELETE(self):
        FakeWinApp.deleted["v"] = True
        return self._send({"status": 0, "value": None})


class WindowsDriverTest(TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeWinApp)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        super().tearDownClass()

    def test_available_and_run(self):
        url = f"http://127.0.0.1:{self.port}"
        driver = WindowsDriver()
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp):
            with self.settings():  # noqa: SIM117
                os.environ["WINAPPDRIVER_URL"] = url
                try:
                    ok, reason = driver.available()
                    self.assertTrue(ok, reason)
                    FakeWinApp.deleted["v"] = False
                    out = driver.run(None, {
                        "app": "C:\\\\Program Files\\\\Demo.exe",
                        "steps": [{"action": "screenshot"}],
                    }, run_id=7)
                    self.assertTrue(out["passed"], out["output"])
                    self.assertTrue(out["evidence"]["screenshots"])
                    self.assertTrue(os.path.isfile(out["evidence"]["screenshots"][0]))
                    self.assertTrue(FakeWinApp.deleted["v"])
                finally:
                    os.environ.pop("WINAPPDRIVER_URL", None)

    def test_unreachable(self):
        os.environ["WINAPPDRIVER_URL"] = "http://127.0.0.1:1"
        try:
            ok, reason = WindowsDriver().available()
            self.assertFalse(ok)
            self.assertIn("不可达", reason)
        finally:
            os.environ.pop("WINAPPDRIVER_URL", None)
