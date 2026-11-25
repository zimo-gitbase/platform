import os
from celery import Celery
from kombu import Queue

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("platform")
app.config_from_object("django.conf:settings", namespace="CELERY")

app.conf.task_queues = (
    Queue("default"),
    Queue("heavy_cpu_mem"),
    Queue("security"),
    Queue("device"),
)
app.conf.task_default_queue = "default"
app.conf.task_routes = {
    "apps.perf.tasks.*": {"queue": "heavy_cpu_mem"},
    "apps.elements.tasks.*": {"queue": "heavy_cpu_mem"},
    "apps.secscan.tasks.*": {"queue": "security"},
    "apps.chaos.tasks.*": {"queue": "device"},
    "apps.executions.tasks.run_appium*": {"queue": "device"},
    "apps.pipeline.tasks.*": {"queue": "default"},
}

# 资源隔离与可靠性配置：重型任务禁止预取，超时自动回收
app.conf.worker_prefetch_multiplier = 1
app.conf.task_acks_late = True
app.conf.task_soft_time_limit = 1800
app.conf.task_time_limit = 1860

app.autodiscover_tasks()
