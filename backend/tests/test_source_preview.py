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
