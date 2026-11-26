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


@shared_task(bind=True, name="apps.elements.tasks.run_crawl_task")
def run_crawl_task(self, job_id: int, cfg: dict, use_ts: bool = True) -> dict:
    """
    在 heavy_cpu_mem 队列中执行元素抓取（TS 爬虫或本地 Python 爬虫）。
    """
    from apps.elements.crawler import _run_job, _run_job_ts

    project_id = cfg.get("project_id", job_id)
    logger.info("Celery heavy_cpu_mem 队列开始元素抓取 job_id=%s use_ts=%s", job_id, use_ts)
    with project_resource_lock(project_id, "elements_crawl", timeout=1800, blocking_timeout=5):
        target = _run_job_ts if use_ts else _run_job
        target(job_id, cfg)
        return {"job_id": job_id, "use_ts": use_ts, "status": "done"}
