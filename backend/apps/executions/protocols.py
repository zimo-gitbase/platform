"""协议适配器：gRPC / Kafka / RabbitMQ / SQS / Celery 的只读健康与积压检查。

所有适配器：连接失败=error（不建缺陷）；断言失败=fail（建缺陷）；不可用时给明确原因。
"""
from __future__ import annotations


def _grpc_health(cfg: dict) -> dict:
    import grpc
    target = str(cfg.get("target") or "").strip()
    if not target:
        raise ValueError("缺少 target（host:port）")
    service = str(cfg.get("service") or "")
    timeout = float(cfg.get("timeout") or 5)
    req = b""
    if service:
        raw = service.encode()
        req = b"\x0a" + bytes([len(raw)]) + raw
    channel = grpc.insecure_channel(target)
    try:
        grpc.channel_ready_future(channel).result(timeout=timeout)
        call = channel.unary_unary("/grpc.health.v1.Health/Check",
                                   request_serializer=lambda b: b,
                                   response_deserializer=lambda b: b)
        resp = call(req, timeout=timeout)
        status = resp[1] if len(resp) >= 2 and resp[0] == 0x08 else 0
        passed = status == 1  # SERVING
        return {"passed": passed, "detail": {"target": target, "service": service,
                                             "status": status,
                                             "status_text": {0: "UNKNOWN", 1: "SERVING", 2: "NOT_SERVING"}.get(status, "?")}}
    finally:
        channel.close()


def _rabbit_depth(cfg: dict) -> dict:
    import pika
    host = cfg.get("host", "127.0.0.1")
    port = int(cfg.get("port", 5672))
    queue = str(cfg.get("queue") or "")
    if not queue:
        raise ValueError("缺少 queue")
    credentials = pika.PlainCredentials(cfg.get("user", "guest"), cfg.get("password", "guest"))
    conn = pika.BlockingConnection(pika.ConnectionParameters(host=host, port=port,
                                                             credentials=credentials,
                                                             connection_attempts=1,
                                                             socket_timeout=float(cfg.get("timeout") or 5)))
    try:
        ch = conn.channel()
        method = ch.queue_declare(queue=queue, passive=True).method
        count = int(method.message_count)
        max_n = int(cfg.get("max", 0))
        return {"passed": count <= max_n,
                "detail": {"queue": queue, "messages": count, "max": max_n}}
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _kafka_topics(cfg: dict) -> dict:
    from kafka.admin import KafkaAdminClient
    bootstrap = cfg.get("bootstrap") or "127.0.0.1:9092"
    required = list(cfg.get("topics") or [])
    admin = KafkaAdminClient(bootstrap_servers=bootstrap,
                             request_timeout_ms=int(float(cfg.get("timeout") or 5) * 1000),
                             api_version_auto_timeout_ms=int(float(cfg.get("timeout") or 5) * 1000))
    try:
        topics = set(admin.list_topics())
        missing = [t for t in required if t not in topics]
        return {"passed": not missing,
                "detail": {"bootstrap": bootstrap, "topics": len(topics),
                           "missing": missing}}
    finally:
        admin.close()


def _sqs_depth(cfg: dict) -> dict:
    import boto3
    queue_url = str(cfg.get("queue_url") or "").strip()
    if not queue_url:
        raise ValueError("缺少 queue_url")
    kwargs = {"region_name": cfg.get("region") or "us-east-1"}
    if cfg.get("endpoint_url"):
        kwargs["endpoint_url"] = cfg["endpoint_url"]
    client = boto3.client("sqs", **kwargs)
    attrs = client.get_queue_attributes(QueueUrl=queue_url,
                                        AttributeNames=["ApproximateNumberOfMessages",
                                                        "ApproximateNumberOfMessagesNotVisible"])
    values = attrs.get("Attributes") or {}
    visible = int(values.get("ApproximateNumberOfMessages", 0))
    inflight = int(values.get("ApproximateNumberOfMessagesNotVisible", 0))
    max_n = int(cfg.get("max", 0))
    return {"passed": visible <= max_n,
            "detail": {"queue_url": queue_url, "visible": visible, "inflight": inflight, "max": max_n}}


def _celery_queue(cfg: dict) -> dict:
    broker = str(cfg.get("broker") or "rabbitmq")
    if broker == "redis":
        from apps.executions.taskcheck import _redis_command
        queue = str(cfg.get("queue") or "celery")
        length = _redis_command(cfg.get("host", "127.0.0.1"), int(cfg.get("port", 6379)),
                                int(cfg.get("db", 0)), cfg.get("password", ""), ["LLEN", queue])
        max_n = int(cfg.get("max", 0))
        return {"passed": int(length) <= max_n,
                "detail": {"broker": "redis", "queue": queue, "messages": length, "max": max_n}}
    result = _rabbit_depth(cfg)
    result["detail"]["broker"] = "rabbitmq"
    return result


ADAPTERS = {
    "grpc_health": {"label": "gRPC 健康检查", "run": _grpc_health, "lib": "grpcio"},
    "rabbit_depth": {"label": "RabbitMQ 队列深度", "run": _rabbit_depth, "lib": "pika"},
    "kafka_topics": {"label": "Kafka 主题/连通性", "run": _kafka_topics, "lib": "kafka-python"},
    "sqs_depth": {"label": "SQS 队列深度", "run": _sqs_depth, "lib": "boto3"},
    "celery_queue": {"label": "Celery 队列积压", "run": _celery_queue, "lib": "pika/redis"},
}


def run(kind: str, config: dict) -> dict:
    adapter = ADAPTERS.get(kind)
    if adapter is None:
        raise ValueError(f"未知协议检查：{kind}")
    return adapter["run"](config or {})
