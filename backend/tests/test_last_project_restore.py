from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from apps.core.models import AuditLog
from apps.projects.models import Project, ProjectMember


class LastProjectRestoreTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(username="selector")
        self.other = User.objects.create_user(username="other")
        self.owned = Project.objects.create(name="Owned", key="OWNED", owner=self.user)
        self.shared = Project.objects.create(name="Shared", key="SHARED", owner=self.other)
        self.private = Project.objects.create(name="Private", key="PRIVATE", owner=self.other)
        ProjectMember.objects.create(project=self.shared, user=self.user, role="viewer")
        self.client.force_login(self.user)
        self.path = "/api/auth/last-project"

    def select(self, project):
        return self.client.post(self.path, {"project_id": project.pk}, content_type="application/json")

    def test_restore_and_skip_archived_or_revoked_selection(self):
        self.assertIsNone(self.client.get(self.path).json()["project_id"])
        self.assertEqual(self.select(self.owned).status_code, 200)
        self.assertEqual(self.select(self.shared).status_code, 200)
        self.assertEqual(self.client.get(self.path).json()["project_id"], self.shared.pk)
        ProjectMember.objects.filter(project=self.shared, user=self.user).delete()
        self.assertEqual(self.client.get(self.path).json()["project_id"], self.owned.pk)
        self.owned.deleted_at = timezone.now()
        self.owned.save()
        self.assertIsNone(self.client.get(self.path).json()["project_id"])
        self.assertEqual(AuditLog.objects.filter(actor=self.user, action="last_project_select").count(), 2)

    def test_unavailable_project_not_saved_and_other_user_audits_ignored(self):
        self.assertEqual(self.select(self.private).status_code, 404)
        AuditLog.objects.create(actor=self.other, action="last_project_select", object_type="project",
                                object_id=str(self.shared.pk), detail={"project_id": self.shared.pk})
        self.assertIsNone(self.client.get(self.path).json()["project_id"])
        self.assertEqual(self.client.post(self.path, {"project_id":"bad"}, content_type="application/json").status_code, 400)
        self.assertEqual(self.client.post(self.path, "[]", content_type="application/json").status_code, 400)
