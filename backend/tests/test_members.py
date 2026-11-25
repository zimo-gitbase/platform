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

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_member_add_and_remove_creates_audit_log(self):
        from apps.core.models import AuditLog
        c = Client(); c.force_login(self.owner)
        r = c.post(f"/api/projects/{self.project.id}/members",
                   data=json.dumps({"username": "mtester", "role": "tester"}),
                   content_type="application/json")
        self.assertEqual(r.status_code, 201)
        self.assertTrue(
            AuditLog.objects.filter(
                action="member_added",
                object_type="ProjectMember",
                object_id=str(self.project.id),
            ).exists()
        )
        r = c.delete(f"/api/projects/{self.project.id}/members",
                     data=json.dumps({"user_id": self.tester.id}),
                     content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(
            AuditLog.objects.filter(
                action="member_removed",
                object_type="ProjectMember",
                object_id=str(self.project.id),
            ).exists()
        )
        res = c.get(f"/api/projects/{self.project.id}/members").json()
        self.assertGreaterEqual(len(res.get("audit_logs", [])), 2)

    @override_settings(PLATFORM_AUTH_REQUIRED=False)
    def test_write_endpoint_requires_write_permission(self):
        viewer = get_user_model().objects.create_user("mviewer", password="x")
        ProjectMember.objects.create(project=self.project, user=viewer, role="viewer")
        c = Client(); c.force_login(viewer)
        # Viewer 可以 GET，但不能 POST 写接口
        r_get = c.get(f"/api/projects/{self.project.id}/testcases/")
        self.assertEqual(r_get.status_code, 200)
        r_post = c.post(
            f"/api/projects/{self.project.id}/testcases/",
            data=json.dumps({"title": "非法写入用例", "kind": "api"}),
            content_type="application/json",
        )
        self.assertEqual(r_post.status_code, 403)
        # /api/projects/ 返回 viewer 角色的 can_write=False，供前端直接置灰写按钮
        proj_list = c.get("/api/projects/").json()["projects"]
        cur = [p for p in proj_list if p["id"] == self.project.id][0]
        self.assertEqual(cur["role"], "viewer")
        self.assertFalse(cur["can_write"])
