from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.test import SimpleTestCase
from apps.elements.source_preview import _files,_static,_build,local_allowed

class SourcePreviewTest(SimpleTestCase):
    def test_static_artifact_only_and_no_hidden_or_symlink(self):
        with TemporaryDirectory() as d, TemporaryDirectory() as other:
            root=Path(d);dist=root/"dist";dist.mkdir()
            (dist/"index.html").write_text("<h1>Actual static preview input</h1>")
            (dist/"assets").mkdir();(dist/"assets"/"app.js").write_text("console.log('ok')")
            (dist/".env").write_text("SECRET");(dist/"package-lock.json").write_text("{}")
            private=Path(other)/"secret.txt";private.write_text("private")
            (dist/"outside.txt").symlink_to(private)
            self.assertEqual(_static(root),dist)
            self.assertEqual({r["path"] for r in _files(dist)},{"index.html","assets/app.js"})
            with patch.dict("os.environ",{"PLATFORM_PREVIEW_ROOTS":d}):
                self.assertTrue(local_allowed(dist));self.assertFalse(local_allowed(Path(other)))
    def test_unbuilt_project_never_runs_host_script(self):
        with TemporaryDirectory() as d:
            root=Path(d)
            (root/"index.html").write_text('<script type="module" src="/src/main.ts"></script>')
            (root/"package.json").write_text('{"scripts":{"build":"echo forbidden"}}')
            (root/"package-lock.json").write_text('{}')
            self.assertIsNone(_static(root))
            with patch.dict("os.environ",{"PLATFORM_ENABLE_SOURCE_BUILD":"0"}),patch("apps.elements.source_preview.subprocess.run") as run:
                with self.assertRaisesRegex(ValueError,"授权"):_build(root,d,False)
                with self.assertRaisesRegex(ValueError,"Docker"):_build(root,d,True)
                run.assert_not_called()

import json
import subprocess
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, Client, override_settings
from apps.projects.models import Project, ProjectMember
from apps.elements.source_preview import _choose_directory, source_preview_command

class NativeDirectoryPickerTest(SimpleTestCase):
    def test_native_macos_selection_and_cancel(self):
        with TemporaryDirectory(prefix="project with spaces ") as folder:
            with patch("apps.elements.source_preview.sys.platform","darwin"),patch("apps.elements.source_preview.subprocess.run") as run:
                run.return_value=subprocess.CompletedProcess([],0,folder+"/\n","")
                self.assertEqual(_choose_directory(),Path(folder).resolve())
                args,kwargs=run.call_args
                self.assertEqual(args[0][:2],["/usr/bin/osascript","-e"])
                self.assertIn("choose folder",args[0][2])
                self.assertNotIn(folder,args[0][2])
                self.assertNotIn("shell",kwargs)
                run.return_value=subprocess.CompletedProcess([],1,"","User canceled. (-128)")
                self.assertIsNone(_choose_directory())

@override_settings(PLATFORM_AUTH_REQUIRED=False)
class SourcePickerAuthorizationTest(TestCase):
    def setUp(self):
        cache.clear()
        self.owner=get_user_model().objects.create_user("picker-owner")
        self.other=get_user_model().objects.create_user("picker-other")
        self.project=Project.objects.create(name="Picker project",key="PICKER",owner=self.owner)
        self.project2=Project.objects.create(name="Other project",key="PICKER2",owner=self.owner)
        ProjectMember.objects.create(project=self.project,user=self.other,role="tester")
        self.client=Client()
        self.client.force_login(self.owner)
        self.url=f"/api/projects/{self.project.pk}/source-previews/pick-directory"

    def test_picker_is_local_and_user_selection_scopes_launch(self):
        with TemporaryDirectory() as first,TemporaryDirectory() as second:
            selected=Path(first).resolve();other=Path(second).resolve()
            for root in (selected,other):(root/"index.html").write_text("<h1>preview</h1>")
            payload={"source_type":"local","source_address":str(selected)}
            with patch.dict("os.environ",{"PLATFORM_LOCAL_DIRECTORY_PICKER":"1","PLATFORM_PREVIEW_ROOTS":""}),patch("apps.elements.source_preview._choose_directory",return_value=selected) as picker,patch("apps.elements.source_preview._request",return_value=({"ok":True,"runtime_id":"preview"},200)) as runner:
                self.assertEqual(self.client.post(self.url,HTTP_ORIGIN="https://evil.example").status_code,403)
                self.assertEqual(self.client.post(self.url,HTTP_ORIGIN="http://localhost:5173",REMOTE_ADDR="192.0.2.1").status_code,403)
                self.assertEqual(self.client.post(self.url,HTTP_ORIGIN="http://localhost:5173",HTTP_SEC_FETCH_SITE="cross-site").status_code,403)
                picker.assert_not_called()
                result=self.client.post(self.url,HTTP_ORIGIN="http://localhost:5173",HTTP_SEC_FETCH_SITE="same-origin")
                self.assertEqual(result.status_code,200,result.content)
                self.assertEqual(result.json()["path"],str(selected))
                grant=result.json()["directory_grant"]
                self.assertEqual(source_preview_command(self.project.pk,self.owner.pk,payload=payload)[1],400)
                runner.assert_not_called()
                for pid,uid,path in ((self.project2.pk,self.owner.pk,selected),(self.project.pk,self.other.pk,selected),(self.project.pk,self.owner.pk,other)):
                    self.assertEqual(source_preview_command(pid,uid,payload={**payload,"source_address":str(path),"directory_grant":grant})[1],400)
                runner.assert_not_called()
                accepted,status=source_preview_command(self.project.pk,self.owner.pk,payload={**payload,"directory_grant":grant})
                self.assertEqual(status,200,accepted)
                self.assertEqual(source_preview_command(self.project.pk,self.owner.pk,payload={"source_id":accepted["source_id"]})[1],200)
                self.assertEqual(source_preview_command(self.project.pk,self.other.pk,payload={"source_id":accepted["source_id"]})[1],400)
                cache.clear()
                self.assertEqual(source_preview_command(self.project.pk,self.owner.pk,payload={**payload,"directory_grant":grant})[1],400)

    def test_cancel_and_remote_deployment(self):
        with patch.dict("os.environ",{"PLATFORM_LOCAL_DIRECTORY_PICKER":"0"}),patch("apps.elements.source_preview._choose_directory") as picker:
            self.assertEqual(self.client.post(self.url,HTTP_ORIGIN="http://localhost:5173").status_code,403)
            picker.assert_not_called()
        with patch.dict("os.environ",{"PLATFORM_LOCAL_DIRECTORY_PICKER":"1"}),patch("apps.elements.source_preview._choose_directory",return_value=None):
            result=self.client.post(self.url,HTTP_ORIGIN="http://localhost:5173")
            self.assertEqual(result.json(),{"ok":True,"cancelled":True})

@override_settings(PLATFORM_AUTH_REQUIRED=False)
class LocalRuntimeAuthorizationTest(TestCase):
    def test_local_run_requires_native_selection_and_explicit_confirmation(self):
        cache.clear()
        owner=get_user_model().objects.create_user("runner-owner")
        project=Project.objects.create(name="Runner project",key="RUNNERLOCAL",owner=owner)
        client=Client();client.force_login(owner)
        base=f"/api/projects/{project.pk}/source-previews"
        with TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            (root/"package.json").write_text('{"scripts":{"dev":"vite"}}')
            params={"source_type":"local","source_address":str(root),"launch_mode":"local_runtime","allow_local_run":True}
            with patch.dict("os.environ",{"PLATFORM_LOCAL_DIRECTORY_PICKER":"1","PLATFORM_PREVIEW_ROOTS":str(root)}),patch("apps.elements.source_preview._choose_directory",return_value=root),patch("apps.elements.source_preview._request",return_value=({"ok":True,"runtime_id":"runtime","status":"starting"},202)) as runner:
                self.assertEqual(client.post(base,data=json.dumps(params),content_type="application/json",HTTP_ORIGIN="http://localhost:5173").status_code,403)
                chosen=client.post(base+"/pick-directory",HTTP_ORIGIN="http://localhost:5173").json()
                params["directory_grant"]=chosen["directory_grant"]
                self.assertEqual(client.post(base,data=json.dumps(params),content_type="application/json",HTTP_ORIGIN="https://not-local.example").status_code,403)
                self.assertEqual(client.post(base,data=json.dumps({**params,"allow_local_run":False}),content_type="application/json",HTTP_ORIGIN="http://localhost:5173").status_code,403)
                runner.assert_not_called()
                launched=client.post(base,data=json.dumps(params),content_type="application/json",HTTP_ORIGIN="http://localhost:5173")
                self.assertEqual(launched.status_code,202,launched.content)
                endpoint,data=runner.call_args.args
                self.assertEqual(endpoint,"/runtime-previews/local")
                self.assertEqual(data["root"],str(root))
                self.assertTrue(data["confirm"])
