"""阶段 7 扩展：GraphQL / WebSocket / Kafka 消费积压。

全部用本地假服务与 fake 客户端，不依赖真实网络/broker：
- GraphQL：本地 http.server 假服务（200+data、200+errors、500、慢响应超时）
- WebSocket：手写最小 RFC6455 服务（成功 / 内容不匹配 / 握手后不回包超时 / 端口拒绝）
- Kafka lag：monkeypatch KafkaAdminClient + KafkaConsumer 的位点与 end_offset
"""
import base64
import hashlib
import json
import socket
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings

from apps.defects.models import Defect
from apps.executions import protocols, taskcheck
from apps.projects.models import Project, TaskCheck

WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# ---------------------------------------------------------------- GraphQL 假服务

class _GraphQLHandler(BaseHTTPRequestHandler):
    routes = {}          # path -> (status, payload, delay_seconds)
    seen = []            # 每个请求的 path/method/headers/body

    def do_POST(self):  # noqa: N802 (http.server 约定)
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        type(self).seen.append({"path": self.path, "method": "POST",
                                "content_type": self.headers.get("Content-Type") or "",
                                "body": raw})
        status, payload, delay = type(self).routes.get(self.path, (404, {"error": "no route"}, 0))
        if delay:
            time.sleep(delay)
        body = json.dumps(payload, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception:  # 客户端已超时断开
            pass

    def log_message(self, *args):  # 静音
        pass


def _serve_graphql(routes: dict):
    handler = type("Handler", (_GraphQLHandler,), {"routes": routes, "seen": []})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, handler


# ---------------------------------------------------------------- WebSocket 假服务

def _recv_exact(conn, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise ValueError("连接提前关闭")
        buf += chunk
    return buf


def _read_client_frame(conn):
    head = _recv_exact(conn, 2)
    opcode = head[0] & 0x0F
    length = head[1] & 0x7F
    if length == 126:
        length = struct.unpack(">H", _recv_exact(conn, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _recv_exact(conn, 8))[0]
    masked = head[1] & 0x80
    mask = _recv_exact(conn, 4) if masked else b"\x00\x00\x00\x00"
    payload = bytearray(_recv_exact(conn, length) if length else b"")
    if masked:
        for i in range(len(payload)):
            payload[i] ^= mask[i % 4]
    return opcode, bytes(payload)


def _send_text_frame(conn, text: str):
    payload = text.encode()
    n = len(payload)
    frame = b"\x81"
    if n < 126:
        frame += bytes([n])
    elif n < 65536:
        frame += b"\x7e" + struct.pack(">H", n)
    else:
        frame += b"\x7f" + struct.pack(">Q", n)
    conn.sendall(frame + payload)


class _WsServer:
    """最小 WebSocket 服务：握手 → 读一帧 → 回一条文本（可延迟/可不回）。"""

    def __init__(self, reply="hello", reply_delay=0.0):
        self.reply = reply
        self.reply_delay = reply_delay
        self.received = []
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(2)
        self.port = self.sock.getsockname()[1]
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    @property
    def url(self):
        return f"ws://127.0.0.1:{self.port}"

    def _handshake(self, conn):
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = conn.recv(1024)
            if not chunk:
                return False
            request += chunk
        key = ""
        for line in request.decode(errors="replace").split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        accept = base64.b64encode(hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                      f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n").encode())
        return True

    def _run(self):
        try:
            conn, _ = self.sock.accept()
        except OSError:
            return
        try:
            if not self._handshake(conn):
                return
            _opcode, payload = _read_client_frame(conn)
            self.received.append(payload.decode(errors="replace"))
            if self.reply_delay:
                time.sleep(self.reply_delay)
            if self.reply is not None:
                _send_text_frame(conn, self.reply)
            conn.sendall(b"\x88\x00")  # close
            try:
                conn.settimeout(2)
                conn.recv(1024)
            except Exception:
                pass
        except Exception:
            pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    def close(self):
        try:
            self.sock.close()
        except Exception:
            pass


def _closed_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ---------------------------------------------------------------- Django 基类

class _Base(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("px", password="x")
        self.project = Project.objects.create(name="协议扩展", key="PX", owner=self.user)

    def _check(self, kind, config, name="协议检查"):
        return TaskCheck.objects.create(project=self.project, name=name, kind=kind, config=config)


# ---------------------------------------------------------------- GraphQL

class GraphQLTest(_Base):
    def setUp(self):
        super().setUp()
        self.server, self.handler = _serve_graphql({
            "/ok": (200, {"data": {"user": {"id": 1, "name": "Ada"}}}, 0),
            "/gql-error": (200, {"data": None, "errors": [
                {"message": "Cannot query field 'x' on type 'Query'", "path": ["x"]}]}, 0),
            "/partial": (200, {"data": {"user": None}, "errors": [{"message": "resolver failed"}]}, 0),
            "/boom": (500, {"errors": [{"message": "internal error"}]}, 0),
            "/slow": (200, {"data": {"user": {"id": 1}}}, 0.6),
        })
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.server.server_close)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def test_success_uses_post_json_and_asserts_path(self):
        out = protocols.graphql_query(self.base + "/ok", "query { user { id name } }",
                                      variables={"id": 1}, expect_json_path="user.name")
        self.assertTrue(out["ok"])
        self.assertEqual(out["status"], 200)
        self.assertEqual(out["errors"], [])
        self.assertIn("Ada", out["data_excerpt"])
        self.assertIsNone(out["error"])
        seen = self.handler.seen[-1]
        self.assertEqual(seen["method"], "POST")
        self.assertTrue(seen["content_type"].startswith("application/json"))
        body = json.loads(seen["body"])
        self.assertEqual(body["query"], "query { user { id name } }")
        self.assertEqual(body["variables"], {"id": 1})

    def test_business_errors_are_fail_but_http_200(self):
        out = protocols.graphql_query(self.base + "/gql-error", "{ x }")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 200)
        self.assertIsNone(out["error"])  # 传输层没问题
        self.assertIn("Cannot query field", out["errors"][0])

        res = taskcheck.run_check(self._check("graphql_query",
                                              {"url": self.base + "/gql-error", "query": "{ x }"}))
        self.assertEqual(res["status"], "fail")
        self.assertEqual(Defect.objects.count(), 1)
        self.assertEqual(res["result"]["errors"][0][:18], "Cannot query field")

    def test_http_500_is_fail(self):
        out = protocols.graphql_query(self.base + "/boom", "{ x }")
        self.assertFalse(out["ok"])
        self.assertEqual(out["status"], 500)
        self.assertIsNone(out["error"])
        res = taskcheck.run_check(self._check("graphql_query",
                                              {"url": self.base + "/boom", "query": "{ x }"}))
        self.assertEqual(res["status"], "fail")

    def test_timeout_is_error_not_defect(self):
        out = protocols.graphql_query(self.base + "/slow", "{ user { id } }", timeout=0.2)
        self.assertFalse(out["ok"])
        self.assertIn("请求失败", out["error"])
        res = taskcheck.run_check(self._check("graphql_query",
                                              {"url": self.base + "/slow",
                                               "query": "{ user { id } }", "timeout": 0.2}))
        self.assertEqual(res["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_expect_path_empty_is_fail(self):
        out = protocols.graphql_query(self.base + "/ok", "{ user { id } }",
                                      expect_json_path="user.email")
        self.assertFalse(out["ok"])
        self.assertFalse(out["path_found"])
        self.assertIn("为空", out["message"])
        res = taskcheck.run_check(self._check(
            "graphql_query", {"url": self.base + "/ok", "query": "{ user { id } }",
                              "expect_json_path": "user.email"}))
        self.assertEqual(res["status"], "fail")

    def test_list_index_path_and_missing_config(self):
        out = protocols.graphql_query(self.base + "/ok", "{ user { id } }",
                                      expect_json_path="user.id")
        self.assertTrue(out["ok"])
        self.assertEqual(protocols.graphql_query("", "{ x }")["error"], "缺少 url 或 query")


# ---------------------------------------------------------------- WebSocket

class WebSocketTest(_Base):
    def test_success(self):
        server = _WsServer(reply='{"event":"order.created"}')
        self.addCleanup(server.close)
        out = protocols.ws_check(server.url, "ping", "order.created", timeout=3)
        self.assertTrue(out["ok"])
        self.assertTrue(out["matched"])
        self.assertIsNone(out["error"])
        self.assertIn("order.created", out["received_excerpt"])
        self.assertEqual(server.received, ["ping"])

    def test_content_mismatch_is_fail(self):
        server = _WsServer(reply='{"event":"order.created"}')
        self.addCleanup(server.close)
        out = protocols.ws_check(server.url, "ping", "order.failed", timeout=3)
        self.assertFalse(out["ok"])
        self.assertFalse(out["matched"])
        self.assertIsNone(out["error"])
        server2 = _WsServer(reply='{"event":"order.created"}')
        self.addCleanup(server2.close)
        res = taskcheck.run_check(self._check(
            "ws_check", {"url": server2.url, "send_text": "ping",
                         "expect_substring": "order.failed", "timeout": 3}))
        self.assertEqual(res["status"], "fail")
        self.assertEqual(Defect.objects.count(), 1)

    def test_server_not_replying_is_timeout_error(self):
        server = _WsServer(reply="late", reply_delay=1.0)
        self.addCleanup(server.close)
        out = protocols.ws_check(server.url, "ping", "late", timeout=0.3)
        self.assertFalse(out["ok"])
        self.assertIn("超时", out["error"])
        server2 = _WsServer(reply="late", reply_delay=1.0)
        self.addCleanup(server2.close)
        res = taskcheck.run_check(self._check(
            "ws_check", {"url": server2.url, "send_text": "ping",
                         "expect_substring": "late", "timeout": 0.3}))
        self.assertEqual(res["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_connection_refused_is_error(self):
        url = f"ws://127.0.0.1:{_closed_port()}"
        out = protocols.ws_check(url, "ping", "x", timeout=1)
        self.assertFalse(out["ok"])
        self.assertIn("连接失败", out["error"])
        res = taskcheck.run_check(self._check(
            "ws_check", {"url": url, "send_text": "ping", "expect_substring": "x", "timeout": 1}))
        self.assertEqual(res["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_bad_scheme_and_taskcheck_pass(self):
        out = protocols.ws_check("http://127.0.0.1:1", "ping", "x")
        self.assertIn("ws://", out["error"])
        server = _WsServer(reply="pong")
        self.addCleanup(server.close)
        res = taskcheck.run_check(self._check(
            "ws_check", {"url": server.url, "send_text": "ping",
                         "expect_substring": "pong", "timeout": 3}))
        self.assertEqual(res["status"], "pass")
        self.assertEqual(Defect.objects.count(), 0)


# ---------------------------------------------------------------- Kafka lag

def _tp(topic: str, partition: int):
    from kafka.structs import TopicPartition
    return TopicPartition(topic, partition)


def _meta(offset: int):
    from kafka.structs import OffsetAndMetadata
    return OffsetAndMetadata(offset, "")


class _FakeAdmin:
    offsets = {}
    error = None
    use_modern_getter = False

    def __init__(self, **kwargs):
        if type(self).error:
            raise type(self).error
        self.kwargs = kwargs

    def list_group_offsets(self, group):
        return {group: type(self).offsets}

    def list_consumer_group_offsets(self, group):  # 新客户端命名
        return type(self).offsets

    def close(self):
        pass


class _FakeConsumer:
    ends = {}
    error = None
    created = []

    def __init__(self, **kwargs):
        if type(self).error:
            raise type(self).error
        type(self).created.append(kwargs)

    def end_offsets(self, partitions):
        return {tp: type(self).ends[tp] for tp in partitions}

    def close(self):
        pass


class KafkaLagTest(_Base):
    def setUp(self):
        super().setUp()
        self.tp0, self.tp1 = _tp("orders", 0), _tp("orders", 1)
        _FakeAdmin.offsets = {self.tp0: _meta(100), self.tp1: _meta(5)}
        _FakeAdmin.error = None
        _FakeConsumer.ends = {self.tp0: 140, self.tp1: 5}
        _FakeConsumer.error = None
        self.addCleanup(setattr, _FakeAdmin, "offsets", {})
        self.addCleanup(setattr, _FakeAdmin, "error", None)
        self.addCleanup(setattr, _FakeConsumer, "error", None)
        patcher_admin = mock.patch("kafka.admin.KafkaAdminClient", _FakeAdmin)
        patcher_consumer = mock.patch("kafka.KafkaConsumer", _FakeConsumer)
        patcher_admin.start()
        patcher_consumer.start()
        self.addCleanup(patcher_admin.stop)
        self.addCleanup(patcher_consumer.stop)

    def test_total_lag_computed(self):
        out = protocols.kafka_lag("127.0.0.1:9092", "orders", max_lag=10)
        self.assertFalse(out["ok"])
        self.assertIsNone(out["error"])
        self.assertEqual(out["total_lag"], 40)
        self.assertEqual(out["partition_count"], 2)
        self.assertEqual(out["partitions"][0], {"topic": "orders", "partition": 0,
                                               "committed": 100, "end": 140, "lag": 40})
        self.assertEqual(_FakeConsumer.created[0]["group_id"], None)

    def test_within_threshold_passes(self):
        out = protocols.kafka_lag("127.0.0.1:9092", "orders", max_lag=40)
        self.assertTrue(out["ok"])
        self.assertEqual(out["total_lag"], 40)

    def test_new_client_getter_shape(self):
        class Modern(_FakeAdmin):
            def list_group_offsets(self, group):  # 旧名不可用，走新名
                raise AssertionError("不应调用 list_group_offsets")
        _FakeAdmin.offsets = {self.tp0: _meta(10)}
        with mock.patch("kafka.admin.KafkaAdminClient", Modern):
            out = protocols.kafka_lag("127.0.0.1:9092", "orders", max_lag=0)
        self.assertIsNone(out["error"])
        self.assertEqual(out["total_lag"], 130)

    def test_broker_unreachable_is_error_not_fail(self):
        _FakeAdmin.error = RuntimeError("NoBrokersAvailable")
        out = protocols.kafka_lag("127.0.0.1:9092", "orders")
        self.assertFalse(out["ok"])
        self.assertIn("不可达", out["error"])
        res = taskcheck.run_check(self._check(
            "kafka_lag", {"bootstrap": "127.0.0.1:9092", "group": "orders", "max_lag": 0}))
        self.assertEqual(res["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_end_offsets_failure_is_error(self):
        _FakeConsumer.error = RuntimeError("broker went away")
        out = protocols.kafka_lag("127.0.0.1:9092", "orders")
        self.assertIn("end_offset", out["error"])

    def test_no_committed_offsets_is_error(self):
        _FakeAdmin.offsets = {}
        out = protocols.kafka_lag("127.0.0.1:9092", "orders")
        self.assertIn("无已提交位点", out["error"])

    def test_missing_bootstrap_and_group(self):
        self.assertIn("bootstrap", protocols.kafka_lag("", "g")["error"])
        self.assertIn("group", protocols.kafka_lag("127.0.0.1:9092", "")["error"])

    def test_taskcheck_lag_over_threshold_is_fail(self):
        res = taskcheck.run_check(self._check(
            "kafka_lag", {"bootstrap": "127.0.0.1:9092", "group": "orders", "max_lag": 10}))
        self.assertEqual(res["status"], "fail")
        self.assertEqual(res["result"]["total_lag"], 40)
        self.assertEqual(Defect.objects.count(), 1)

    def test_taskcheck_within_threshold_passes(self):
        res = taskcheck.run_check(self._check(
            "kafka_lag", {"bootstrap": "127.0.0.1:9092", "group": "orders", "max_lag": 100}))
        self.assertEqual(res["status"], "pass")
        self.assertFalse(Defect.objects.exists())


# ---------------------------------------------------------------- 路由 / API

class RoutingTest(_Base):
    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_new_kinds_accepted_by_api(self):
        client = Client()
        for kind, config in (("graphql_query", {"url": "http://127.0.0.1:1/graphql", "query": "{x}"}),
                             ("ws_check", {"url": "ws://127.0.0.1:1", "expect_substring": "x"}),
                             ("kafka_lag", {"bootstrap": "127.0.0.1:9092", "group": "g"})):
            r = client.post(f"/api/projects/{self.project.id}/task-checks",
                            data=json.dumps({"name": f"新 {kind}", "kind": kind, "config": config}),
                            content_type="application/json")
            self.assertEqual(r.status_code, 201)
            self.assertEqual(r.json()["kind"], kind)

    def test_run_due_routes_each_protocol_kind(self):
        server, _handler = _serve_graphql({"/ok": (200, {"data": {"ping": "pong"}}, 0)})
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        base = f"http://127.0.0.1:{server.server_address[1]}"
        ws = _WsServer(reply="pong")
        self.addCleanup(ws.close)

        _FakeAdmin.offsets = {_tp("orders", 0): _meta(9)}
        _FakeConsumer.ends = {_tp("orders", 0): 9}
        _FakeAdmin.error = None
        self.addCleanup(setattr, _FakeAdmin, "error", None)

        self._check("graphql_query", {"url": base + "/ok", "query": "{ ping }",
                                      "expect_json_path": "ping"}, name="gql")
        self._check("ws_check", {"url": ws.url, "send_text": "ping",
                                 "expect_substring": "pong", "timeout": 3}, name="ws")
        self._check("kafka_lag", {"bootstrap": "127.0.0.1:9092", "group": "orders",
                                  "max_lag": 0}, name="lag")

        with mock.patch("kafka.admin.KafkaAdminClient", _FakeAdmin), \
                mock.patch("kafka.KafkaConsumer", _FakeConsumer):
            out = {row["name"]: row["status"] for row in taskcheck.run_due_task_checks()}
        self.assertEqual(out, {"gql": "pass", "ws": "pass", "lag": "pass"})
        self.assertEqual(Defect.objects.count(), 0)
