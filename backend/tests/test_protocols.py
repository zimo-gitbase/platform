"""阶段 7：gRPC/Kafka/RabbitMQ/SQS/Celery 协议适配器。"""
import os
import socket
import threading
import time
from concurrent import futures
from unittest import mock

from django.test import TestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, TaskCheck
from apps.executions import protocols, taskcheck
from apps.defects.models import Defect


class GrpcLiveTest(TestCase):
    def setUp(self):
        import grpc
        self.grpc = grpc
        self.server = grpc.server(futures.ThreadPoolExecutor(max_workers=2))
        handler = grpc.method_handlers_generic_handler(
            "grpc.health.v1.Health",
            {"Check": grpc.unary_unary_rpc_method_handler(lambda request, context: b"\x08\x01")})
        self.server.add_generic_rpc_handlers((handler,))
        self.port = self.server.add_insecure_port("127.0.0.1:0")
        self.server.start()
        self.addCleanup(lambda: self.server.stop(0))

    def test_grpc_health_serving(self):
        out = protocols.run("grpc_health", {"target": f"127.0.0.1:{self.port}"})
        self.assertTrue(out["passed"])
        self.assertEqual(out["detail"]["status_text"], "SERVING")

    def test_grpc_health_not_serving(self):
        # 起一个返回 NOT_SERVING(2) 的独立端口
        server = self.grpc.server(futures.ThreadPoolExecutor(max_workers=1))
        handler = self.grpc.method_handlers_generic_handler(
            "grpc.health.v1.Health",
            {"Check": self.grpc.unary_unary_rpc_method_handler(lambda request, context: b"\x08\x02")})
        server.add_generic_rpc_handlers((handler,))
        port = server.add_insecure_port("127.0.0.1:0")
        server.start()
        self.addCleanup(lambda: server.stop(0))
        out = protocols.run("grpc_health", {"target": f"127.0.0.1:{port}"})
        self.assertFalse(out["passed"])
        self.assertEqual(out["detail"]["status_text"], "NOT_SERVING")


class AdapterUnitTest(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("pr", password="x")
        self.project = Project.objects.create(name="协议项目", key="PRT", owner=self.user)

    def test_rabbit_unreachable_is_error_not_defect(self):
        check = TaskCheck.objects.create(project=self.project, name="rabbit 不可达", kind="rabbit_depth",
                                         config={"host": "127.0.0.1", "port": 1, "queue": "q"})
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "error")
        self.assertFalse(Defect.objects.exists())

    def test_kafka_unreachable_is_error(self):
        check = TaskCheck.objects.create(project=self.project, name="kafka 不可达", kind="kafka_topics",
                                         config={"bootstrap": "127.0.0.1:1", "timeout": 1})
        out = taskcheck.run_check(check)
        self.assertEqual(out["status"], "error")

    def test_sqs_depth_with_mocked_client(self):
        fake = mock.Mock()
        fake.get_queue_attributes.return_value = {"Attributes": {
            "ApproximateNumberOfMessages": "3", "ApproximateNumberOfMessagesNotVisible": "1"}}
        with mock.patch("boto3.client", return_value=fake):
            out = protocols.run("sqs_depth", {"queue_url": "https://sqs/x", "max": 2})
        self.assertFalse(out["passed"])
        self.assertEqual(out["detail"]["visible"], 3)

    def test_celery_redis_delegate(self):
        port_box = {}

        def serve():
            srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", 0)); srv.listen(1)
            port_box["port"] = srv.getsockname()[1]
            conn, _ = srv.accept(); conn.recv(4096); conn.sendall(b":4\r\n"); conn.close(); srv.close()

        threading.Thread(target=serve, daemon=True).start()
        for _ in range(50):
            if "port" in port_box: break
            time.sleep(0.01)
        out = protocols.run("celery_queue", {"broker": "redis", "host": "127.0.0.1",
                                             "port": port_box["port"], "queue": "celery", "max": 3})
        self.assertFalse(out["passed"])
        self.assertEqual(out["detail"]["messages"], 4)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_api_allows_new_kind(self):
        r = Client().post(f"/api/projects/{self.project.id}/task-checks",
                          data='{"name":"gRPC 健康","kind":"grpc_health","config":{"target":"127.0.0.1:1"}}',
                          content_type="application/json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(r.json()["kind"], "grpc_health")
