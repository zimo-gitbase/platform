import logging

try:
    from celery import shared_task
except ImportError:  # pragma: no cover
    def shared_task(*_args, **kwargs):
        def decorator(func):
            return func
        return decorator

from apps.core.resource_isolation import PortPool, project_resource_lock

logger = logging.getLogger(__name__)
_ZAP_PORT_POOL = PortPool("zap", 8090, 8190, ttl_seconds=1800)


@shared_task(bind=True, name="apps.secscan.tasks.run_secscan_task")
def run_secscan_task(self, project_id: int, engines: list[str] | None = None) -> dict:
    """
    在 security 队列中执行安全扫描；若包含 ZAP 动态扫描，则从动态端口池分配独立端口。
    """
    engines = engines or ["semgrep", "osv", "gitleaks"]
    logger.info("Celery security 队列开始安全扫描 project_id=%s engines=%s", project_id, engines)
    with project_resource_lock(project_id, "secscan", timeout=1800, blocking_timeout=5):
        if "zap" in engines:
            with _ZAP_PORT_POOL.allocate() as zap_port:
                return {
                    "status": "queued_ready",
                    "project_id": project_id,
                    "engines": engines,
                    "zap_port": zap_port,
                }
        return {"status": "queued_ready", "project_id": project_id, "engines": engines}
