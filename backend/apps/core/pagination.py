"""列表分页（向后兼容）。

用法：
    page = paginate(queryset_or_list, request, default_limit=50, max_limit=200)
    return ok({"testcases": page["rows"], "total": page["total"],
               "limit": page["limit"], "offset": page["offset"], "has_more": page["has_more"]})

规则：
- 读取 query 参数 ?limit=&offset=；缺省时 limit=default_limit、offset=0。
- 非法参数（非整数、limit<=0、offset<0）回退默认值，不抛异常。
- limit 超过 max_limit 时钳制为 max_limit。
- QuerySet 走 count() + 切片（不把全表读进内存）；list 走 len() + 切片。
- 返回 {"rows", "total", "limit", "offset", "has_more"}，rows 为 list。
"""
from __future__ import annotations

DEFAULT_LIMIT = 50
MAX_LIMIT = 200


def _is_queryset(obj) -> bool:
    try:
        from django.db.models import QuerySet
    except Exception:  # pragma: no cover - Django 不可用时按 list 处理
        return False
    return isinstance(obj, QuerySet)


def _param_source(request):
    """兼容 Django HttpRequest(.GET) 与 DRF Request(.query_params)；无 request 返回空。"""
    if request is None:
        return {}
    for attr in ("GET", "query_params"):
        params = getattr(request, attr, None)
        if params is not None:
            return params
    return {}


def _int_param(params, name, default, *, minimum, maximum):
    raw = params.get(name) if hasattr(params, "get") else None
    if raw is None or raw == "":
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    if value < minimum:
        return default if name != "offset" else minimum
    if maximum is not None and value > maximum:
        return maximum
    return value


def _limits(request, default_limit, max_limit):
    try:
        default_limit = int(default_limit)
    except (TypeError, ValueError):
        default_limit = DEFAULT_LIMIT
    if default_limit <= 0:
        default_limit = DEFAULT_LIMIT
    try:
        max_limit = int(max_limit)
    except (TypeError, ValueError):
        max_limit = MAX_LIMIT
    if max_limit <= 0:
        max_limit = MAX_LIMIT
    limit = _int_param(_param_source(request), "limit", default_limit,
                       minimum=1, maximum=max_limit)
    offset = _int_param(_param_source(request), "offset", 0,
                        minimum=0, maximum=None)
    return limit, offset


def paginate(rows_or_qs, request=None, default_limit: int = DEFAULT_LIMIT,
             max_limit: int = MAX_LIMIT) -> dict:
    """对 QuerySet 或 list 做 limit/offset 分页，返回统一结构。"""
    limit, offset = _limits(request, default_limit, max_limit)

    if _is_queryset(rows_or_qs):
        total = rows_or_qs.count()
        rows = list(rows_or_qs[offset:offset + limit])
    else:
        data = rows_or_qs or []
        total = len(data)
        rows = list(data[offset:offset + limit])

    return {
        "rows": rows,
        "total": total,
        "limit": limit,
        "offset": offset,
        "has_more": offset + len(rows) < total,
    }
