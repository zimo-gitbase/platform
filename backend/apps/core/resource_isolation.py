import contextlib
import logging
import os
import threading
from typing import Iterator

logger = logging.getLogger(__name__)

_LOCAL_LOCKS_GUARD = threading.Lock()
_LOCAL_LOCKS: dict[str, threading.Lock] = {}
_LOCAL_PORTS_GUARD = threading.Lock()
_LOCAL_USED_PORTS: set[int] = set()


def _get_redis_client():
    redis_url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=1.5)
        client.ping()
        return client
    except Exception:
        return None


class ResourceLockError(RuntimeError):
    """当同一项目的互斥资源锁被占用且超时未释放时抛出。"""


@contextlib.contextmanager
def project_resource_lock(
    project_id: int | str,
    resource_type: str,
    timeout: int = 1800,
    blocking_timeout: int = 5,
) -> Iterator[None]:
    """
    项目级分布式互斥锁（基于 Redis，不可用时降级为进程内线程锁）。
    防止同一项目同时运行多个重型任务（如 k6 压测、Toxiproxy 故障演练）导致端口/状态冲突。
    """
    lock_key = f"platform:lock:project:{project_id}:{resource_type}"
    client = _get_redis_client()
    if client is not None:
        lock = client.lock(lock_key, timeout=timeout, blocking_timeout=blocking_timeout)
        acquired = lock.acquire(blocking=True)
        if not acquired:
            raise ResourceLockError(f"项目 {project_id} 的 {resource_type} 资源正在被其他任务占用")
        try:
            yield
        finally:
            try:
                lock.release()
            except Exception as exc:
                logger.warning("释放 Redis 锁失败 (%s): %s", lock_key, exc)
        return

    with _LOCAL_LOCKS_GUARD:
        local_lock = _LOCAL_LOCKS.setdefault(lock_key, threading.Lock())
    acquired = local_lock.acquire(timeout=blocking_timeout)
    if not acquired:
        raise ResourceLockError(f"项目 {project_id} 的 {resource_type} 资源正在被其他任务占用")
    try:
        yield
    finally:
        local_lock.release()


class PortPool:
    """
    动态端口池：为 ZAP、Toxiproxy 等需要监听端口的引擎分配不冲突的端口。
    """

    def __init__(self, name: str, start_port: int, end_port: int, ttl_seconds: int = 1800):
        self.name = name
        self.start_port = start_port
        self.end_port = end_port
        self.ttl_seconds = ttl_seconds

    @contextlib.contextmanager
    def allocate(self) -> Iterator[int]:
        port = self.acquire()
        try:
            yield port
        finally:
            self.release(port)

    def acquire(self) -> int:
        client = _get_redis_client()
        if client is not None:
            for port in range(self.start_port, self.end_port + 1):
                key = f"platform:portpool:{self.name}:{port}"
                if client.set(key, "1", nx=True, ex=self.ttl_seconds):
                    return port
            raise ResourceLockError(f"端口池 {self.name} ({self.start_port}-{self.end_port}) 已耗尽")

        with _LOCAL_PORTS_GUARD:
            for port in range(self.start_port, self.end_port + 1):
                if port not in _LOCAL_USED_PORTS:
                    _LOCAL_USED_PORTS.add(port)
                    return port
        raise ResourceLockError(f"端口池 {self.name} ({self.start_port}-{self.end_port}) 已耗尽")

    def release(self, port: int) -> None:
        client = _get_redis_client()
        if client is not None:
            try:
                client.delete(f"platform:portpool:{self.name}:{port}")
            except Exception as exc:
                logger.warning("释放端口池 %s:%s 失败: %s", self.name, port, exc)
            return

        with _LOCAL_PORTS_GUARD:
            _LOCAL_USED_PORTS.discard(port)
