"""结构化日志（概念图纸生产化缺口 17）。

两个部件：

- ``JsonFormatter``：把 ``LogRecord`` 渲染成**单行 JSON**，字段 ``ts`` / ``level`` / ``logger`` /
  ``message`` / ``request_id``（上下文有才出现），异常带 ``exc_info`` 整段 traceback。
  容器平台按行采集（Loki / ELK / CloudWatch / ``docker compose logs``）时可直接解析，不必写正则。
- ``RequestIdMiddleware``（实现在 ``apps.core.middleware``）：透传或生成 ``X-Request-ID``，
  写入 contextvar，**同一次请求内的所有日志自动带同一个 request_id**，响应头也回写，
  方便从一条前端报错串到后端日志。

开关：``config.settings`` 里 ``PLATFORM_LOG_JSON=1`` 时 console handler 用 ``JsonFormatter``；
默认仍是文本格式，本地开发观感不变。级别由 ``PLATFORM_LOG_LEVEL`` 控制（默认 INFO）。

隐私：``password`` / ``token`` / ``secret`` / ``api_key`` / ``authorization`` / ``cookie`` /
``dsn`` 等键的值一律 ``***``；message 里的 ``password=xxx`` 同样打码，避免凭据进日志。
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from typing import Any

#: 约定透传/回写的请求头（网关、nginx、前端都可带）
REQUEST_ID_HEADER = "X-Request-ID"
REQUEST_ID_ATTR = "request_id"

# 只接受形状安全的 ID：1~128 位 [A-Za-z0-9._:@-]，防止把任意用户输入（含换行/引号）回写进响应头与日志
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:@-]{1,128}$")

_request_id: ContextVar = ContextVar("platform_request_id", default=None)


def new_request_id() -> str:
    """生成 request_id：uuid4 去横线，32 位十六进制。"""
    return uuid.uuid4().hex


def normalize_request_id(value: Any):
    """校验外部传入的 X-Request-ID；不合法（超长/含非法字符）返回 None，调用方改为生成。"""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if _REQUEST_ID_RE.match(value) else None


def get_request_id():
    """当前上下文（通常是一次请求）的 request_id；不在请求内时为 None。"""
    return _request_id.get()


def set_request_id(value) -> Token:
    return _request_id.set(value)


def reset_request_id(token: Token) -> None:
    """恢复上一个上下文。跨线程/异步上下文 reset 会抛 ValueError，忽略即可。"""
    try:
        _request_id.reset(token)
    except ValueError:  # pragma: no cover - 只影响上下文还原，不影响响应
        pass


# 键名匹配即整值打码（不看值内容：键叫 password 就说明不该落盘）
_SENSITIVE_KEY_RE = re.compile(
    r"pass(?:word|wd)?|pwd|secret|token|api[_-]?key|authorization|cookie|session(?:id)?|dsn|database_url|db_url",
    re.I,
)
# message 里的 key=value / key: value：只把值打码，保留键名便于排查
_SENSITIVE_PAIR_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|client_secret)\b"
    r"(\s*[=:]\s*)"
    r"([^\s,;&]+)"
)


def scrub(text):
    """把文本里 ``password=xxx`` 之类的值替换成 ``***``；非字符串原样返回。"""
    if not isinstance(text, str):
        return text
    return _SENSITIVE_PAIR_RE.sub(lambda m: m.group(1) + m.group(2) + "***", text)


class RequestIdFilter(logging.Filter):
    """把上下文里的 request_id 挂到 LogRecord 上（文本 formatter 也能用 ``%(request_id)s``）。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


# LogRecord 自带属性：不当作 extra 输出，避免 JSON 里出现路径/线程号等噪声
_RESERVED_ATTRS = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename", "module",
    "exc_info", "exc_text", "stack_info", "lineno", "funcName", "created", "msecs",
    "relativeCreated", "thread", "threadName", "processName", "process", "taskName",
    "message", "asctime", REQUEST_ID_ATTR,
}


def _jsonable(value: Any) -> Any:
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)  # 兜底：未知对象转字符串，保证 json.dumps 不因 extra 抛错


class JsonFormatter(logging.Formatter):
    """单行 JSON 日志。异常走 ``exc_info`` 字段（整段 traceback），不额外换行拆行。"""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "message": scrub(record.getMessage()),
        }
        request_id = getattr(record, REQUEST_ID_ATTR, None) or get_request_id()
        if request_id:
            payload["request_id"] = request_id

        if record.exc_info:
            payload["exc_info"] = scrub(self.formatException(record.exc_info))
        elif record.exc_text:
            payload["exc_info"] = scrub(record.exc_text)
        if record.stack_info:
            payload["stack_info"] = scrub(record.stack_info)

        for key, value in record.__dict__.items():
            if key in _RESERVED_ATTRS or key.startswith("_"):
                continue
            payload[key] = "***" if _SENSITIVE_KEY_RE.search(str(key)) else _jsonable(value)

        return json.dumps(payload, ensure_ascii=False, default=str)
