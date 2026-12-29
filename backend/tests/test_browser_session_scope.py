from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from apps.projects.models import Project, ProjectMember
from apps.elements.browser_sessions import browser_command, inspect_frame, master_browser_command

class BrowserSessionScopeTests(TestCase):
    def setUp(self):
        User=get_user_model()
        self.owner=User.objects.create(username="browser-owner")
        self.viewer=User.objects.create(username="browser-viewer")
        self.project=Project.objects.create(name="isolated",key="BROWSER",owner=self.owner)
        ProjectMember.objects.create(project=self.project,user=self.viewer,role="viewer")
    def test_project_permission_and_host_scope_before_transport(self):
        with patch("apps.elements.browser_sessions.requests.post") as send:
            self.assertEqual(browser_command(self.project.pk,self.viewer.pk,"list")[1],403)
            self.assertEqual(browser_command(self.project.pk,self.owner.pk,"open",payload={"url":"https://unapproved.example"})[1],403)
            self.assertEqual(browser_command(self.project.pk,self.owner.pk,"open",payload={"url":"http://169.254.169.254"})[1],403)
            send.assert_not_called()
    def test_master_is_bound_to_owner_and_does_not_expose_base64_or_enable_writes(self):
        response={"ok":True,"state":{"session_id":"x","revision":1,"screenshot":"data:image/jpeg;base64,abc","view_id":"42"}}
        with patch("apps.elements.browser_sessions.requests.post") as send:
            send.return_value.status_code=201;send.return_value.json.return_value=response
            result=master_browser_command(self.project.pk,self.owner.pk,"browser_open",{"url":"http://127.0.0.1:8840","owner":"other","allow_writes":True})
            self.assertNotIn("screenshot",result["state"])
            self.assertEqual(send.call_args.kwargs["json"]["owner"],f"p{self.project.pk}:u{self.owner.pk}")
            self.assertFalse(send.call_args.kwargs["json"]["allow_writes"])
    def test_external_api_direct_operator_consent_and_scope(self):
        sid="a"*36
        data={"origin":"https://api.example.com","decision":"approve","revision":1}
        with patch("apps.elements.browser_sessions.requests.post") as send:
            self.assertEqual(browser_command(self.project.pk,self.owner.pk,"api-access",session_id=sid,payload=data)[1],403)
            self.assertEqual(browser_command(self.project.pk,self.viewer.pk,"api-access",session_id=sid,payload={**data,"confirm":True})[1],403)
            self.assertEqual(browser_command(self.project.pk,self.owner.pk,"api-access",session_id=sid,payload={**data,"confirm":True,"revision":"1"})[1],400)
            send.assert_not_called()
            send.return_value.status_code=200;send.return_value.json.return_value={"ok":True}
            self.assertEqual(browser_command(self.project.pk,self.owner.pk,"api-access",session_id=sid,payload={**data,"confirm":True,"owner":"different"})[1],200)
            self.assertTrue(send.call_args.args[0].endswith(f"/{sid}/api-access"))
            self.assertEqual(send.call_args.kwargs["json"]["owner"],f"p{self.project.pk}:u{self.owner.pk}")
            self.assertTrue(send.call_args.kwargs["json"]["confirm"])
            with self.assertRaises(KeyError):
                master_browser_command(self.project.pk,self.owner.pk,"browser_api_access",data)
    def test_no_model_does_not_count_as_vision(self):
        with patch("apps.core.llm_config.get_global_llm_config",return_value={}),patch("apps.elements.browser_sessions.requests.post") as send:
            res=inspect_frame({"screenshot":"data:image/jpeg;base64,abc"},"recognize")
            self.assertFalse(res["ok"]);self.assertFalse(res["vision_called"]);send.assert_not_called()
