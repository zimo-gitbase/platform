import os

def _load_dotenv() -> None:
    """读取项目根目录与 backend 目录的 .env（不覆盖已有环境变量）。
    大模型 Key 等敏感配置只放 .env，不进代码与仓库。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for candidate in (os.path.join(here, "..", "..", ".env"), os.path.join(here, "..", ".env")):
        try:
            with open(candidate, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, _, value = line.partition("=")
                    os.environ.setdefault(key.strip(), value.strip())
        except OSError:
            pass

if os.environ.get("PLATFORM_SKIP_DOTENV") != "1":
    _load_dotenv()
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-only")
DEBUG = os.environ.get("DJANGO_DEBUG", "true") == "true"
ALLOWED_HOSTS = ["*"]
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "apps.core", "apps.projects", "apps.requirements_mgmt", "apps.testcases",
    "apps.traceability", "apps.codegen", "apps.defects", "apps.executions", "apps.elements", "apps.perf", "apps.secscan", "apps.chaos", "apps.pipeline",
]
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

MIDDLEWARE = [
    # RequestId 放最外层：先生成/透传 X-Request-ID，后续所有中间件与视图的日志都带同一个 id
    "apps.core.middleware.RequestIdMiddleware",
    # 指标采集放最外层：连 TokenAuth 直接返回的 401/403 也能计数（见 apps/core/metrics.py）
    "apps.core.middleware.MetricsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.core.middleware.ApiErrorMiddleware",
    "apps.core.middleware.TokenAuthMiddleware",
    "apps.core.isolation.ProjectIsolationMiddleware",
    "apps.core.querycount.QueryCountMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [], "APP_DIRS": True,
              "OPTIONS": {"context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth", "django.contrib.messages.context_processors.messages"]}}]
_DB_ENGINE = os.environ.get("DB_ENGINE", "sqlite").lower()
if _DB_ENGINE == "sqlite":  # 默认本地开发用 SQLite；生产用 postgres（compose 默认）或 mysql
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3",
                             "NAME": os.environ.get("SQLITE_PATH", str(os.path.join(os.path.dirname(__file__), "..", "db.sqlite3")))}}
elif _DB_ENGINE in ("postgres", "postgresql"):  # docker-compose 默认走这里；依赖 psycopg[binary]（requirements-prod.txt）
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("POSTGRES_DB", "platform"),
        "USER": os.environ.get("POSTGRES_USER", "platform"),
        "PASSWORD": os.environ.get("POSTGRES_PASSWORD", ""),
        "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
        "PORT": os.environ.get("POSTGRES_PORT", "5432"),
        "CONN_MAX_AGE": int(os.environ.get("DB_CONN_MAX_AGE", "60")),
    }}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("MYSQL_DATABASE", "platform"),
        "USER": os.environ.get("MYSQL_USER", "platform"),
        "PASSWORD": os.environ.get("MYSQL_PASSWORD", ""),
        "HOST": os.environ.get("MYSQL_HOST", "127.0.0.1"),
        "PORT": os.environ.get("MYSQL_PORT", "3306"),
    }}
if os.environ.get("DB_ENGINE", "sqlite") == "sqlite":
    # SQLite 并发调优：WAL 模式让读写互不阻塞，busy_timeout 让撞锁的写等一等而不是直接报
    # 'database is locked'（抓取后台线程入库 + 前端轮询并发时最容易撞）。
    from django.db.backends.signals import connection_created as _connection_created

    def _sqlite_tuning(sender, connection, **kwargs):
        if connection.vendor == "sqlite":
            cursor = connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA busy_timeout=30000;")
            cursor.close()

    _connection_created.connect(_sqlite_tuning)
USE_TZ = True
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Shanghai")
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

PLATFORM_AUTH_REQUIRED = os.environ.get("PLATFORM_AUTH_REQUIRED", "1") != "0"

# ---- 结构化日志（概念图纸生产化缺口 17）----
# PLATFORM_LOG_JSON=1：console 输出单行 JSON（ts/level/logger/message/request_id[/exc_info]），
# 给容器与日志采集（docker logs → Loki/ELK/CloudWatch）直接解析；默认 0 = 原来的文本日志，本地观感不变。
# PLATFORM_LOG_LEVEL 调级别（默认 INFO）。实现见 apps/core/logging.py；request_id 由
# apps.core.middleware.RequestIdMiddleware 注入（contextvar），同一次请求的所有日志共用。
PLATFORM_LOG_JSON = os.environ.get("PLATFORM_LOG_JSON", "0") == "1"
PLATFORM_LOG_LEVEL = os.environ.get("PLATFORM_LOG_LEVEL", "INFO")
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"request_id": {"()": "apps.core.logging.RequestIdFilter"}},
    "formatters": {
        "platform_json": {"()": "apps.core.logging.JsonFormatter"},
        "text": {"format": "[%(asctime)s] %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "platform_json" if PLATFORM_LOG_JSON else "text",
            "filters": ["request_id"],
        },
    },
    "root": {"handlers": ["console"], "level": PLATFORM_LOG_LEVEL},
    # 与 Django 默认一致：django.server（runserver 访问日志）自己一条，不再冒到 root 重复打印
    "loggers": {
        "django.server": {"handlers": ["console"], "level": "INFO", "propagate": False},
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
    },
}

# Celery / Redis 异步调度配置
REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", REDIS_URL)
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", REDIS_URL)
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = globals().get("TIME_ZONE", "UTC")
CELERY_TASK_ALWAYS_EAGER = os.environ.get("CELERY_TASK_ALWAYS_EAGER", "0") == "1"

