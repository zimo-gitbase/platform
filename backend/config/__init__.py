try:
    from .celery import app as celery_app
except ImportError:  # 允许未安装 celery 的轻量环境正常导入 Django
    celery_app = None

__all__ = ("celery_app",)
