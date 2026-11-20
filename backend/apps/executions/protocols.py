"""协议适配器：gRPC / Kafka / RabbitMQ / SQS / Celery / GraphQL / WebSocket 的只读检查。

所有适配器：连接失败=error（不建缺陷）；断言失败=fail（建缺陷）；不可用时给明确原因。
"""
from __future__ import annotations

import json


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
                             request_timeout_ms=int(float(cfg.get("timeout") or 5) * 1000))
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
    if cfg.get("access_key") and cfg.get("secret_key"):
        kwargs["aws_access_key_id"] = cfg["access_key"]
        kwargs["aws_secret_access_key"] = cfg["secret_key"]
        if cfg.get("session_token"):
            kwargs["aws_session_token"] = cfg["session_token"]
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


def _excerpt(value, limit: int = 800):
    """JSON 值截断成短字符串：只入 last_result，不把整包响应落库。"""
    if value is None:
        return None
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)
    return text[:limit]


def _dig_path(data, path: str):
    """点路径取值：user.name / items[0].id / results.0.title；取不到返回 None。"""
    current = data
    for part in (p for p in str(path).replace("[", ".").replace("]", ".").split(".") if p):
        if isinstance(current, dict):
            if part not in current:
                return None
            current = current[part]
        elif isinstance(current, (list, tuple)):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return current


def _is_empty(value) -> bool:
    if value is None:
        return True
    return isinstance(value, (str, list, dict, tuple)) and len(value) == 0


def _gql_error_text(item) -> str:
    if isinstance(item, dict):
        message = str(item.get("message") or item)
        path = item.get("path")
        if path:
            message += " (path=" + ".".join(str(p) for p in path) + ")"
        return message
    return str(item)


def graphql_query(url: str, query: str, variables: dict | None = None,
                  expect_json_path: str | None = None, timeout: float = 10.0) -> dict:
    """POST 一个 GraphQL 查询/变更，按“HTTP 成功 + 无业务 errors + 断言路径非空”判通过。

    返回 {ok, status, errors, data_excerpt, error, expect_json_path, path_found, message}：
    - 传输层失败（超时/拒连/DNS）→ ok=False 且 error 有值（调用方记 error，不建缺陷）
    - HTTP 200 但 body.errors 非空 → ok=False（GraphQL 业务失败，记 fail，不记 error）
    - HTTP 4xx/5xx → ok=False（服务端明确报错，记 fail）
    """
    import requests

    out = {"ok": False, "status": None, "errors": [], "data_excerpt": None,
           "error": None, "expect_json_path": expect_json_path or "",
           "path_found": None, "message": ""}
    url = str(url or "").strip()
    query = str(query or "").strip()
    out["url"] = url
    if not url or not query:
        out["error"] = "缺少 url 或 query"
        return out
    payload = {"query": query}
    if variables:
        payload["variables"] = variables
    try:
        resp = requests.post(url, json=payload, timeout=float(timeout or 10),
                             headers={"Content-Type": "application/json",
                                      "Accept": "application/json"})
    except Exception as exc:
        out["error"] = f"GraphQL 请求失败：{type(exc).__name__}: {str(exc)[:200]}"
        return out

    status = int(getattr(resp, "status_code", 0) or 0)
    out["status"] = status
    try:
        body = resp.json()
    except Exception:
        body = None
    if not isinstance(body, dict):
        out["errors"] = [f"响应不是 GraphQL JSON 对象（HTTP {status}）：{str(getattr(resp, 'text', ''))[:200]}"]
        out["message"] = "响应不是 GraphQL JSON"
        return out

    errors = [_gql_error_text(e) for e in (body.get("errors") or [])][:5]
    out["errors"] = errors
    out["data_excerpt"] = _excerpt(body.get("data"))
    if status >= 400:
        out["message"] = f"HTTP {status}"
        return out
    if errors:
        out["message"] = f"GraphQL 业务错误：{errors[0]}"
        return out
    if expect_json_path:
        value = _dig_path(body.get("data"), expect_json_path)
        out["path_found"] = not _is_empty(value)
        if not out["path_found"]:
            out["message"] = f"data 路径 {expect_json_path} 为空"
            return out
        out["data_excerpt"] = _excerpt(value)
    out["ok"] = True
    return out


def ws_check(url: str, send_text: str = "", expect_substring: str = "",
             timeout: float = 5.0) -> dict:
    """连 WebSocket、发一条文本、收一条，断言包含 expect_substring。

    返回 {ok, matched, received_excerpt, error, message, url}：
    - 连接失败/握手失败/等消息超时 → ok=False 且 error 有值（记 error，不建缺陷）
    - 收到消息但不包含期望子串（或空期望却收到空消息）→ ok=False、error=None（记 fail）
    """
    out = {"ok": False, "matched": False, "received_excerpt": "", "error": None,
           "message": "", "url": str(url or "").strip()}
    url = str(url or "").strip()
    if not url.startswith(("ws://", "wss://")):
        out["error"] = "url 必须是 ws:// 或 wss:// 开头"
        return out
    try:
        import websocket
    except ImportError:
        out["error"] = "缺少 websocket-client（pip install websocket-client）"
        return out
    seconds = float(timeout or 5)
    try:
        ws = websocket.create_connection(url, timeout=seconds)
    except Exception as exc:
        out["error"] = f"WebSocket 连接失败：{type(exc).__name__}: {str(exc)[:200]}"
        return out
    received = ""
    try:
        if send_text not in (None, ""):
            payload = send_text if isinstance(send_text, str) else json.dumps(send_text, ensure_ascii=False)
            ws.send(payload)
        ws.settimeout(seconds)
        received = ws.recv()
    except websocket.WebSocketTimeoutException:
        out["error"] = f"等待 WebSocket 消息超时（{seconds}s）"
        return out
    except Exception as exc:
        out["error"] = f"WebSocket 收发失败：{type(exc).__name__}: {str(exc)[:200]}"
        return out
    finally:
        try:
            ws.close()
        except Exception:
            pass
    if isinstance(received, bytes):
        received = received.decode(errors="replace")
    received = str(received or "")
    out["received_excerpt"] = received[:500]
    expect = "" if expect_substring is None else str(expect_substring)
    out["matched"] = (expect in received) if expect else bool(received)
    out["ok"] = bool(out["matched"])
    if not out["ok"]:
        out["message"] = (f"未收到包含 {expect!r} 的消息" if expect else "未收到消息")
    return out


def _group_committed_offsets(admin, group: str) -> dict:
    """取消费组已提交位点。兼容 list_consumer_group_offsets 与 kafka-python 的 list_group_offsets。"""
    getter = getattr(admin, "list_consumer_group_offsets", None) or \
        getattr(admin, "list_group_offsets", None)
    if getter is None:
        raise RuntimeError("当前 kafka 客户端不支持查询消费组位点")
    raw = getter(group) or {}
    if isinstance(raw, dict) and group in raw and not isinstance(raw[group], (int, float)):
        raw = raw[group] or {}
    return dict(raw)


def kafka_lag(bootstrap, group: str, max_lag: int = 0, timeout: float = 10.0) -> dict:
    """总 lag = Σ(分区 end_offset - 已提交 offset)，用 admin 查位点 + consumer 查末尾。

    返回 {ok, total_lag, max_lag, partitions, group, error, message}：
    - broker 不可达/无权限/无提交位点 → ok=False 且 error 有值（记 error，不建缺陷）
    - lag 超过 max_lag → ok=False、error=None（记 fail）
    """
    servers = [bootstrap] if isinstance(bootstrap, str) else list(bootstrap or [])
    servers = [str(s).strip() for s in servers if str(s).strip()]
    group = str(group or "").strip()
    out = {"ok": False, "error": None, "message": "", "group": group,
           "bootstrap": ",".join(servers), "total_lag": None,
           "max_lag": int(max_lag or 0), "partitions": [], "partition_count": 0}
    if not servers:
        out["error"] = "缺少 bootstrap（host:port）"
        return out
    if not group:
        out["error"] = "缺少 group"
        return out
    try:
        from kafka import KafkaConsumer
        from kafka.admin import KafkaAdminClient
    except ImportError:
        out["error"] = "缺少 kafka-python（pip install kafka-python）"
        return out

    millis = int(float(timeout or 10) * 1000)
    admin = None
    try:
        admin = KafkaAdminClient(bootstrap_servers=servers, request_timeout_ms=millis,
                                 )
        committed = _group_committed_offsets(admin, group)
    except Exception as exc:
        out["error"] = f"Kafka 不可达或查询失败：{type(exc).__name__}: {str(exc)[:200]}"
        return out
    finally:
        if admin is not None:
            try:
                admin.close()
            except Exception:
                pass

    if not committed:
        out["error"] = f"消费组 {group} 无已提交位点（未启动或未提交），无法计算 lag"
        return out

    partitions = list(committed.keys())
    consumer = None
    try:
        consumer = KafkaConsumer(bootstrap_servers=servers, group_id=None,
                                 enable_auto_commit=False, request_timeout_ms=millis,
                                 )
        ends = consumer.end_offsets(partitions)
    except Exception as exc:
        out["error"] = f"Kafka 不可达或读取 end_offset 失败：{type(exc).__name__}: {str(exc)[:200]}"
        return out
    finally:
        if consumer is not None:
            try:
                consumer.close()
            except Exception:
                pass

    rows, total = [], 0
    for tp in partitions:
        meta = committed[tp]
        committed_offset = int(getattr(meta, "offset", meta))
        if committed_offset < 0:  # -1 = 无有效位点，不计入
            continue
        end = int(ends.get(tp, 0) or 0)
        lag = max(0, end - committed_offset)
        total += lag
        rows.append({"topic": getattr(tp, "topic", str(tp)),
                     "partition": getattr(tp, "partition", 0),
                     "committed": committed_offset, "end": end, "lag": lag})
    rows.sort(key=lambda r: r["lag"], reverse=True)
    out["total_lag"] = total
    out["partition_count"] = len(rows)
    out["partitions"] = rows[:20]
    out["ok"] = total <= out["max_lag"]
    if not out["ok"]:
        out["message"] = f"消费组 {group} 积压 {total} 条，超过阈值 {out['max_lag']}"
    return out


def _graphql_check(cfg: dict) -> dict:
    out = graphql_query(cfg.get("url") or "", cfg.get("query") or "",
                        cfg.get("variables"), cfg.get("expect_json_path"),
                        timeout=float(cfg.get("timeout") or 10))
    return {"passed": out["ok"], "error": out["error"],
            "detail": {"url": out.get("url"), "status": out["status"],
                       "errors": out["errors"], "data_excerpt": out["data_excerpt"],
                       "expect_json_path": out["expect_json_path"],
                       "path_found": out["path_found"],
                       "graphql_message": out["message"]}}


def _ws_check_adapter(cfg: dict) -> dict:
    out = ws_check(cfg.get("url") or "", cfg.get("send_text") or "",
                   cfg.get("expect_substring") or "",
                   timeout=float(cfg.get("timeout") or 5))
    return {"passed": out["ok"], "error": out["error"],
            "detail": {"url": out["url"], "matched": out["matched"],
                       "expect_substring": cfg.get("expect_substring") or "",
                       "received_excerpt": out["received_excerpt"],
                       "ws_message": out["message"]}}


def _kafka_lag_adapter(cfg: dict) -> dict:
    out = kafka_lag(cfg.get("bootstrap"), cfg.get("group") or "",
                    max_lag=int(cfg.get("max_lag") or 0),
                    timeout=float(cfg.get("timeout") or 10))
    return {"passed": out["ok"], "error": out["error"],
            "detail": {"bootstrap": out["bootstrap"], "group": out["group"],
                       "total_lag": out["total_lag"], "max_lag": out["max_lag"],
                       "partition_count": out["partition_count"],
                       "partitions": out["partitions"]}}


ADAPTERS = {
    "grpc_health": {"label": "gRPC 健康检查", "run": _grpc_health, "lib": "grpcio"},
    "rabbit_depth": {"label": "RabbitMQ 队列深度", "run": _rabbit_depth, "lib": "pika"},
    "kafka_topics": {"label": "Kafka 主题/连通性", "run": _kafka_topics, "lib": "kafka-python"},
    "sqs_depth": {"label": "SQS 队列深度", "run": _sqs_depth, "lib": "boto3"},
    "celery_queue": {"label": "Celery 队列积压", "run": _celery_queue, "lib": "pika/redis"},
    "graphql_query": {"label": "GraphQL 查询", "run": _graphql_check, "lib": "requests"},
    "ws_check": {"label": "WebSocket 消息断言", "run": _ws_check_adapter, "lib": "websocket-client"},
    "kafka_lag": {"label": "Kafka 消费组积压", "run": _kafka_lag_adapter, "lib": "kafka-python"},
}


def run(kind: str, config: dict) -> dict:
    adapter = ADAPTERS.get(kind)
    if adapter is None:
        raise ValueError(f"未知协议检查：{kind}")
    out = adapter["run"](config or {})
    out.setdefault("error", None)
    return out
