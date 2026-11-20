"""项目成员管理：增删/权限/owner 保护。"""
import json

from django.test import TestCase as DjangoTestCase, Client, override_settings
from django.contrib.auth import get_user_model

from apps.projects.models import Project, ProjectMember


class MembersTest(DjangoTestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user("mowner", password="x")
        self.tester = get_user_model().objects.create_user("mtester", password="x")
        self.outsider = get_user_model().objects.create_user("moutsider", password="x")
        self.project = Project.objects.create(name="成员项目", key="MEM", owner=self.owner)
        ProjectMember.objects.create(project=self.project, user=self.owner, role="owner")

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_owner_add_list_remove(self):
        c = Client(); c.force_login(self.owner)
        r = c.post(f"/api/projects/{self.project.id}/members",
                   data=json.dumps({"username": "mtester", "role": "tester"}),
                   content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        rows = c.get(f"/api/projects/{self.project.id}/members").json()["members"]
        self.assertIn("mtester", [m["username"] for m in rows])
        r = c.delete(f"/api/projects/{self.project.id}/members",
                     data=json.dumps({"user_id": self.tester.id}),
                     content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertFalse(ProjectMember.objects.filter(project=self.project, user=self.tester).exists())

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_outsider_cannot_manage(self):
        c = Client(); c.force_login(self.outsider)
        r = c.post(f"/api/projects/{self.project.id}/members",
                   data=json.dumps({"username": "moutsider"}),
                   content_type="application/json")
        self.assertEqual(r.status_code, 403)
        r = c.get(f"/api/projects/{self.project.id}/members")
        self.assertEqual(r.status_code, 403)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_owner_cannot_be_removed(self):
        c = Client(); c.force_login(self.owner)
        r = c.delete(f"/api/projects/{self.project.id}/members",
                     data=json.dumps({"user_id": self.owner.id}),
                     content_type="application/json")
        self.assertEqual(r.status_code, 400)
