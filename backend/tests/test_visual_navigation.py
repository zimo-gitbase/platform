"""Offline protocol/safety tests. Mock responses are not model-capability proof."""
import hashlib
import json
from unittest.mock import patch,Mock

from django.test import SimpleTestCase
from django.core import signing

from apps.elements import visual_navigation as v
from apps.elements.browser_sessions import vision_operation


class VisionProtocolTests(SimpleTestCase):
    def setUp(self):
        self.cfg={"api_base":"https://example.invalid/v1","api_key":"isolated-key","model":"text-model","vision_model":"image-model"}
        self.state={"session_id":"session","revision":9,"screenshot_sha256":"hash","screenshot":"data:image/jpeg;base64,AA==",
            "viewport":{"width":1000,"height":800},"allow_writes":False,"controls":[
                {"id":"e1","label":"Open catalog","box":{"x":100,"y":100,"width":200,"height":70},"auto_safe":True,"selected":False},
                {"id":"e2","label":"Delete account","box":{"x":400,"y":100,"width":200,"height":70},"auto_safe":False,"selected":False}]}

    def test_pixel_probe_random_no_business_data_and_actual_answer_scored(self):
        image,expected=v._pixel_challenge()
        self.assertTrue(image.startswith(b"\x89PNG"))
        self.assertEqual(len(expected),4)
        # Fixture only simulates API transport; never report this as actual model proof.
        response=Mock(status_code=200);response.json.return_value={"choices":[{"message":{"content":json.dumps(expected)}}]}
        with patch.object(v,"_pixel_challenge",return_value=(image,expected)),patch.object(v,"get_global_llm_config",return_value=self.cfg),patch.object(v.requests,"post",return_value=response) as post:
            result=v.probe_vision()
            self.assertTrue(result["passed"]);self.assertEqual(result["correct_quadrants"],4)
            self.assertFalse(result["product_screenshot_sent"])
            payload=post.call_args.kwargs["json"]
            self.assertEqual(payload["model"],"image-model")
            text=payload["messages"][1]["content"][0]["text"]
            self.assertNotIn(json.dumps(expected),text)
            response.json.return_value={"choices":[{"message":{"content":json.dumps([{"color":"unknown","shape":"unknown"}]*4)}}]}
            self.assertFalse(v.probe_vision()["passed"])

    def test_no_config_never_calls_model(self):
        with patch.object(v,"get_global_llm_config",return_value={}),patch.object(v.requests,"post") as post:
            self.assertFalse(v.probe_vision()["vision_called"]);post.assert_not_called()
            self.assertFalse(v.suggest_visual_navigation(self.state,"Explore")["vision_called"]);post.assert_not_called()

    def test_visual_coordinate_matches_actual_snapshot_only(self):
        def result(label,x,y):
            with patch.object(v,"_ask",return_value={"ok":True,"vision_called":True,"data":{"decision":"click","label":label,"x":x,"y":y,"reason":"visible"}}):
                return v.suggest_visual_navigation(self.state,"Explore")
        good=result("Open catalog",150,150)
        self.assertTrue(good["eligible_for_runner_check"]);self.assertEqual(good["target"],"e1")
        self.assertFalse(good["executed"])
        unsafe=result("Delete account",450,150)
        self.assertFalse(unsafe["eligible_for_runner_check"]);self.assertTrue(unsafe["requires_confirmation"])
        wrong=result("Open catalog",450,150)
        self.assertIsNone(wrong["target"])
        self.assertFalse(result("Open catalog",1500,10)["ok"])

    def test_execution_requires_fresh_scoped_probe_and_targeted_runner_check(self):
        state=self.state
        with patch.object(v,"get_global_llm_config",return_value=self.cfg),patch("apps.elements.browser_sessions.browser_command",return_value=({"ok":True,"state":state},200)) as runner,patch.object(v,"suggest_visual_navigation",return_value={"ok":True,"vision_called":True,"decision":"click","target":"e1","eligible_for_runner_check":True,"executed":False}) as model:
            stale,status=vision_operation(1,2,"session","visual-next",{"revision":8,"execute_safe":True})
            self.assertEqual(status,409);model.assert_not_called()
            missing,status=vision_operation(1,2,"session","visual-next",{"revision":9,"execute_safe":True})
            self.assertEqual(status,409);model.assert_not_called()
            proof=signing.dumps({"project":1,"operator":2,"session":"session","config":v.configuration_fingerprint()},salt="platform.browser.vision.probe")
            runner.side_effect=[({"ok":True,"state":state},200),({"ok":True,"state":{**state,"revision":10},"event":{"status":"performed"}},200)]
            got,status=vision_operation(1,2,"session","visual-next",{"revision":9,"execute_safe":True,"probe_proof":proof})
            self.assertEqual(status,200);self.assertTrue(got["executed"])
            self.assertEqual(runner.call_args.kwargs["payload"],{"action":"discover","revision":9,"target":"e1"})
