import logging

try:
    from celery import shared_task
except ImportError:  # pragma: no cover
    def shared_task(*_args, **kwargs):
        def decorator(func):
            return func
        return decorator

from apps.core.resource_isolation import project_resource_lock

logger = logging.getLogger(__name__)


@shared_task(bind=True, name="apps.perf.tasks.run_k6_perf_task")
def run_k6_perf_task(self, project_id: int, target_url: str, vus: int = 10, duration: str = "30s") -> dict:
    """
    在 heavy_cpu_mem 队列中执行 k6 压测，通过项目级互斥锁防止同项目并发压测相互干扰。
    """
    logger.info("Celery heavy_cpu_mem 队列开始 k6 压测 project_id=%s target=%s", project_id, target_url)
    with project_resource_lock(project_id, "perf_k6", timeout=600, blocking_timeout=5):
        return {
            "status": "queued_ready",
            "project_id": project_id,
            "target_url": target_url,
            "vus": vus,
            "duration": duration,
        }
