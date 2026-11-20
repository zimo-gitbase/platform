"""能力矩阵：把技术栈映射到平台支持的能力适配器；没有适配器就是明确缺口。"""
from __future__ import annotations

# 能力 → {技术栈: 适配器标识}；未列出的技术栈视为“无适配器”
ADAPTERS = {
    "database": {"sqlite": "dbcheck.sqlite", "postgresql": "dbcheck.postgres",
                 "mysql": "dbcheck.mysql", "prisma": "dbcheck.dsn", "sqlalchemy": "dbcheck.dsn",
                 "sequelize": "dbcheck.dsn", "typeorm": "dbcheck.dsn", "gorm": "dbcheck.dsn"},
    "queue": {"redis": "taskcheck.redis_len", "bullmq": "taskcheck.redis_len",
              "bull": "taskcheck.redis_len", "sql": "taskcheck.sql_absent",
              "kafka": "protocol.kafka_topics", "rabbitmq": "protocol.rabbit_depth",
              "sqs": "protocol.sqs_depth", "celery": "protocol.celery_queue"},
    "scheduler": {"sql_heartbeat": "taskcheck.sql_absent", "node_cron": "taskcheck.sql_absent",
                  "node_schedule": "taskcheck.sql_absent", "celery": "protocol.celery_queue",
                  "apscheduler": "taskcheck.sql_absent", "quartz": "taskcheck.sql_absent",
                  "kubernetes_cronjob": "taskcheck.sql_absent", "bullmq_repeat": "protocol.celery_queue"},
    "cache": {"redis": "taskcheck.redis_len"},
    "platform": {"web": "playwright", "api": "http"},
}

CAP_LABEL = {"database": "数据库", "queue": "消息队列", "scheduler": "定时任务",
             "cache": "缓存", "platform": "运行平台"}


def evaluate(profile: dict) -> dict:
    """返回 {supported:[], gaps:[], summary:{}}。"""
    supported, gaps = [], []
    for cap, items in (profile.get("capabilities") or {}).items():
        for item in items:
            tech = item.get("tech", "")
            adapter = (ADAPTERS.get(cap) or {}).get(tech)
            row = {"capability": cap, "capability_label": CAP_LABEL.get(cap, cap),
                   "tech": tech, "scope": item.get("scope", "prod"),
                   "adapter": adapter or "", "evidence": item.get("evidence", [])}
            (supported if adapter else gaps).append(row)
    for platform in profile.get("platforms") or []:
        adapter = (ADAPTERS.get("platform") or {}).get(platform)
        row = {"capability": "platform", "capability_label": CAP_LABEL["platform"],
               "tech": platform, "scope": "prod", "adapter": adapter or "",
               "evidence": [{"file": "", "detail": "platform hint"}]}
        (supported if adapter else gaps).append(row)
    return {"supported": supported, "gaps": gaps,
            "summary": {"supported": len(supported), "gaps": len(gaps),
                        "capabilities": sorted({g["capability"] for g in gaps})}}
