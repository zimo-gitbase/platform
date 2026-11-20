"""``/api/metrics``：以 Prometheus text exposition 格式暴露聚合指标。

- 无需登录：监控系统（Prometheus / VictoriaMetrics / Grafana Agent）无法走平台登录流程。
  这里只暴露**聚合数字**（方法 + 状态码维度的计数与耗时），不含路径、项目 ID、用户等
  业务信息，所以匿名可读不构成数据泄露面。
- 不做渲染以外的副作用：不查库、不写库，抓取本身不产生 SQL。
"""
from __future__ import annotations

from django.http import HttpRequest, HttpResponse, HttpResponseNotAllowed
from django.views.decorators.csrf import csrf_exempt

from . import metrics as _metrics

CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@csrf_exempt
def metrics_view(request: HttpRequest) -> HttpResponse:
    """GET/HEAD 返回 Prometheus 文本；其他方法 405（抓取器只用 GET）。"""
    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    body = _metrics.render_prometheus()
    return HttpResponse(body, content_type=CONTENT_TYPE, status=200)
