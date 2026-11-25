import logging

try:
    from celery import shared_task
except ImportError:  # pragma: no cover - 兼容未安装 celery 的环境
    def shared_task(*_args, **kwargs):
        def decorator(func):
            return func
        return decorator

from apps.core.resource_isolation import project_resource_lock

logger = logging.getLogger(__name__)


@shared_task(bind=True, name="apps.pipeline.tasks.run_pipeline_task")
def run_pipeline_task(self, run_id: int, project_id: int) -> dict:
    """
    在 Celery default 队列中执行一键全流程编排，避免占用 Web 请求线程。
    """
    from apps.pipeline.services import run_pipeline  # 延迟导入避免循环依赖

    logger.info("Celery 开始执行全流程任务 run_id=%s project_id=%s", run_id, project_id)
    with project_resource_lock(project_id, "pipeline", timeout=3600, blocking_timeout=10):
        run = run_pipeline(run_id)
        return {"run_id": run.id, "status": run.status}
