from django.db import models
from django.conf import settings
from apps.core.models import TimeStampedModel

class RequirementDocument(TimeStampedModel):
    """需求文档：兼容暂无需求——可后导入 Word/Markdown/PDF/Excel 再拆分。"""
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="req_documents")
    title = models.CharField(max_length=300)
    file_ref = models.CharField(max_length=500, blank=True)  # MinIO 对象引用，不存文件本体
    version_label = models.CharField(max_length=50, default="v1")

class Requirement(TimeStampedModel):
    project = models.ForeignKey("projects.Project", on_delete=models.CASCADE, related_name="requirements")
    code = models.CharField(max_length=32)  # REQ-102，项目内唯一
    title = models.CharField(max_length=300)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="owned_requirements")
    iteration = models.ForeignKey("projects.Iteration", null=True, blank=True, on_delete=models.SET_NULL)
    current_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20, default="active")
    class Meta:
        unique_together = ("project", "code")

class RequirementVersion(models.Model):
    """不可变历史版本：内容、验收标准、变更说明、diff 摘要。"""
    requirement = models.ForeignKey(Requirement, on_delete=models.CASCADE, related_name="versions")
    version_no = models.PositiveIntegerField()
    content = models.TextField()
    acceptance_criteria = models.TextField(blank=True)
    change_note = models.CharField(max_length=500, blank=True)
    source = models.CharField(max_length=20, choices=[("import","导入拆分"),("manual","手工"),("edit","编辑"),("restore","恢复")], default="manual")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        unique_together = ("requirement", "version_no")
        ordering = ["version_no"]
