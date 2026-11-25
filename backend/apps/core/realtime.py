import json
import os
import threading
import time
from collections import deque
from typing import Any, Iterator

from django.http import StreamingHttpResponse

from apps.core.resource_isolation import _get_redis_client

_MEM_LOGS: dict[str, deque[dict[str, Any]]] = {}
_MEM_COND = threading.Condition()


def publish_task_log(
    task_id: str,
    message: str,
    level: str = "info",
    stage: str = "",
    progress: int | None = None,
    done: bool = False,
) -> None:
    """
    向指定任务实时推送一条日志/进度事件（Redis Pub/Sub + 历史缓冲，不可用时降级内存缓冲）。
    """
    event = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "task_id": str(task_id),
        "level": level,
        "stage": stage,
        "progress": progress,
        "message": message,
        "done": done,
    }
    payload = json.dumps(event, ensure_ascii=False)
    client = _get_redis_client()
    if client is not None:
        list_key = f"platform:tasklog:history:{task_id}"
        channel = f"platform:tasklog:ch:{task_id}"
        client.rpush(list_key, payload)
        client.ltrim(list_key, -500, -1)
        client.expire(list_key, 3600)
        client.publish(channel, payload)
        return

    with _MEM_COND:
        buf = _MEM_LOGS.setdefault(str(task_id), deque(maxlen=500))
        buf.append(event)
        _MEM_COND.notify_all()


def get_worker_metrics() -> dict[str, Any]:
    """采集当前执行机负载（CPU loadavg、内存）与 Redis 队列积压。"""
    load1, load5, load15 = (0.0, 0.0, 0.0)
    if hasattr(os, "getloadavg"):
        load1, load5, load15 = os.getloadavg()

    mem_total_kb, mem_avail_kb = 0, 0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_total_kb = int(line.split()[1])
                elif line.startswith("MemAvailable:"):
                    mem_avail_kb = int(line.split()[1])
    except OSError:
        pass

    queues: dict[str, int] = {}
    client = _get_redis_client()
    if client is not None:
        for q in ("default", "heavy_cpu_mem", "security", "device"):
            try:
                queues[q] = int(client.llen(q))
            except Exception:
                queues[q] = -1

    return {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "redis_connected": client is not None,
        "cpu_load": {"1m": round(load1, 2), "5m": round(load5, 2), "15m": round(load15, 2)},
        "memory_mb": {
            "total": round(mem_total_kb / 1024, 1) if mem_total_kb else None,
            "available": round(mem_avail_kb / 1024, 1) if mem_avail_kb else None,
        },
        "queues": queues,
    }


def _sse_format(event_name: str, data: str) -> str:
    return f"event: {event_name}\ndata: {data}\n\n"


def stream_task_logs_sse(_request, task_id: str) -> StreamingHttpResponse:
    """SSE 实时推送指定任务的全部日志与进度。"""

    def event_stream() -> Iterator[str]:
        client = _get_redis_client()
        if client is not None:
            for raw in client.lrange(f"platform:tasklog:history:{task_id}", 0, -1):
                yield _sse_format("log", raw)
            pubsub = client.pubsub()
            pubsub.subscribe(f"platform:tasklog:ch:{task_id}")
            try:
                while True:
                    msg = pubsub.get_message(ignore_subscribe_messages=True, timeout=15.0)
                    if msg and msg.get("data"):
                        raw = msg["data"]
                        yield _sse_format("log", raw)
                        try:
                            if json.loads(raw).get("done"):
                                break
                        except Exception:
                            pass
                    else:
                        yield ": keepalive\n\n"
            finally:
                pubsub.close()
            return

        sent_idx = 0
        while True:
            with _MEM_COND:
                buf = list(_MEM_LOGS.get(str(task_id), ()))
                while sent_idx < len(buf):
                    item = buf[sent_idx]
                    sent_idx += 1
                    yield _sse_format("log", json.dumps(item, ensure_ascii=False))
                    if item.get("done"):
                        return
                _MEM_COND.wait(timeout=15.0)
            yield ": keepalive\n\n"

    resp = StreamingHttpResponse(event_stream(), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp


def stream_worker_metrics_sse(_request) -> StreamingHttpResponse:
    """SSE 实时推送执行机 CPU/内存负载与 Celery 队列积压。"""

    def event_stream() -> Iterator[str]:
        while True:
            yield _sse_format("metrics", json.dumps(get_worker_metrics(), ensure_ascii=False))
            time.sleep(2.0)

    resp = StreamingHttpResponse(event_stream(), content_type="text/event-stream; charset=utf-8")
    resp["Cache-Control"] = "no-cache"
    resp["X-Accel-Buffering"] = "no"
    return resp
