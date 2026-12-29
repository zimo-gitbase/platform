"""Default query scope for assets retained by project soft deletion.

Every persisted project-owned model declares its ownership path(s). Deleted
projects and their records remain in the unfiltered archival manager; ordinary
views, reverse relation managers and schedulers never include them.
"""
from django.db import models
from django.db.models import Q


class VisibleProjectManager(models.Manager):
    def __init__(self, *project_paths):
        super().__init__()
        self.project_paths = tuple(project_paths)

    def _paths(self):
        # Django's generated reverse RelatedManager subclasses instantiate
        # the manager without constructor arguments. Recover the declaration
        # from the actual model's default manager, not the owning model.
        return self.project_paths or getattr(self.model._default_manager, "project_paths", ()) or ("",)

    def get_queryset(self):
        queryset = super().get_queryset()
        for path in self._paths():
            field = f"{path}__deleted_at__isnull" if path else "deleted_at__isnull"
            queryset = queryset.filter(**{field: True})
        return queryset

    def related_to(self, project_id):
        """Unfiltered retained records belonging to either side of a bridge."""
        scope = Q()
        for path in self._paths():
            scope |= Q(**{f"{path}__pk" if path else "pk": project_id})
        return self.model.all_objects.filter(scope)


def project_inventory(project_id):
    from django.apps import apps
    rows = {}
    for model in apps.get_models():
        manager = model._default_manager
        if isinstance(manager, VisibleProjectManager):
            ids = set(manager.related_to(project_id).order_by().values_list("pk", flat=True))
            if ids:
                rows[model] = ids
    return rows


def visible_audit_logs():
    """Audit data is retained, but normal audit/alert pages hide deleted scopes."""
    from apps.core.models import AuditLog
    from apps.projects.models import Project
    deleted = list(Project.all_objects.filter(deleted_at__isnull=False).values_list("pk", flat=True))
    if not deleted:
        return AuditLog.objects.all()
    from django.apps import apps
    from django.db.models import Subquery, CharField
    from django.db.models.functions import Cast
    strings=[str(pk) for pk in deleted]
    hidden=((Q(detail__has_key="project_id") & Q(detail__project_id__in=deleted+strings)) |
            Q(object_type__iexact="project",object_id__in=strings) |
            Q(object_type__iexact="ProjectMember",object_id__in=strings))
    # Historical audits sometimes omit detail.project_id. Resolve their
    # declared model and object ID against the archival vs visible scope.
    def norm(value):
        return "".join(c.lower() for c in value if c.isalnum())
    kinds=list(AuditLog.objects.order_by().values_list("object_type",flat=True).distinct())
    for model in apps.get_models():
        manager=model._default_manager
        if model is Project or not isinstance(manager,VisibleProjectManager):continue
        matches=[kind for kind in kinds if norm(kind)==norm(model.__name__)]
        if not matches:continue
        archived=model.all_objects.exclude(pk__in=model.objects.values("pk")).annotate(
            archived_id=Cast("pk",output_field=CharField())).order_by().values("archived_id")
        hidden |= Q(object_type__in=matches,object_id__in=Subquery(archived))
    return AuditLog.objects.exclude(hidden)
