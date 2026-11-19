"""审计日志写入助手（只追加、尽力而为，绝不拖垮主流程）。

约定：detail 里尽量带 ``project_id``，便于按项目查审计。
调用方：from apps.core.audit import log_audit
"""
from __future__ import annotations


def log_audit(actor, action: str, object_type: str, object_id, detail: dict | None = None) -> None:
    from apps.core.models import AuditLog
    try:
        AuditLog.objects.create(
            actor=actor if actor is not None and getattr(actor, "pk", None) else None,
            action=action,
            object_type=object_type,
            object_id=str(object_id),
            detail=detail or {},
        )
    except Exception:
        # 审计失败不阻断业务（如测试库表未迁移时）
        pass
