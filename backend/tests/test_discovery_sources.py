import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from apps.projects.models import Project, ProjectMember
from apps.requirements_mgmt.discovery.sources import Root, SourceIndex, digest, original_position
from apps.requirements_mgmt.discovery.trace import link_actions
from apps.requirements_mgmt.discovery.views import discovery_command
from apps.requirements_mgmt.models import ProjectCodeSource


def frame(code, path="/app.js", **kwargs):
    lines = code.split("\n")
    return {"line": 1, "column": 1, "path": path, "start_line": 1, "start_column": 1,
            "end_line": len(lines), "end_column": len(lines[-1].encode("utf-16-le"))//2+1,
            "sha256": digest(code.encode()), "symbol": "load", "basis": "trusted_event_listener", **kwargs}


class TraceSourceTests(SimpleTestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.index = lambda: SourceIndex([Root(1, "frontend", self.folder)])
        self.code = "function load(){ return 2 }"

    def test_inline_uses_utf16_positions_and_exact_script_not_line_coincidence(self):
        (self.folder / "index.html").write_text("🎱<script>"+self.code+"</script>")
        f = frame(self.code, "/", column=21, start_column=11, end_column=11+len(self.code))
        index = self.index()
        point, gap = index.locate(f)
        self.assertEqual(gap, "")
        self.assertEqual(point.doc.path, "index.html")
        self.assertEqual(point.doc.text[point.begin:point.end], self.code)
        self.assertEqual(index.locate({**f, "sha256": "0"*64})[1], "script_digest_unmatched")
        self.assertEqual(index.locate({**f, "column": 10})[1], "invalid_coordinates")
        (self.folder / "index.html").write_text("🎱<strong>"+self.code+"</strong>")
        self.assertIsNone(self.index().locate(f)[0])

    def test_duplicate_digests_need_path_or_explicit_preview_source(self):
        (self.folder / "app.js").write_text(self.code)
        index = SourceIndex([Root(i, "frontend", self.folder) for i in (1, 2)])
        self.assertEqual(index.locate(frame(self.code))[1], "ambiguous_script")
        self.assertEqual(index.locate(frame(self.code), 2)[0].doc.source_id, 2)
        self.assertEqual(index.locate(frame(self.code), 3)[1], "script_digest_unmatched")

    def test_map_requires_matching_local_original_and_correct_generated_file(self):
        original = self.folder / "src.ts"
        original.write_text(self.code)
        script = "a();\n//# sourceMappingURL=app.js.map\n"
        (self.folder / "app.js").write_text(script)
        mapping = dict(file="app.js", version=3, sources=["src.ts"], mappings="AAAS", sourcesContent=[self.code])
        mapfile = self.folder / "app.js.map"
        mapfile.write_text(json.dumps(mapping))
        point, gap = self.index().locate(frame(script))
        self.assertEqual((point.doc.path, point.line, point.column, gap), ("src.ts", 1, 10, ""))
        self.assertEqual(point.generated.doc.path, "app.js")
        original.write_text("altered")
        point, gap = self.index().locate(frame(script))
        self.assertEqual((point.doc.path, gap), ("app.js", "mapped_source_changed"))
        mapping.update(sources=["../../private.ts"], sourcesContent=["altered"])
        mapfile.write_text(json.dumps(mapping))
        self.assertEqual(self.index().locate(frame(script))[1], "mapped_source_missing")
        mapfile.write_text("{invalid")
        self.assertEqual(self.index().locate(frame(script))[1], "invalid_source_map")

    def test_map_never_bleeds_across_an_unmapped_segment_or_line(self):
        self.assertEqual(original_position("AAAA,G;AACA", 0, 2), (0,0,0))
        self.assertIsNone(original_position("AAAA,G;AACA", 0, 3))
        self.assertIsNone(original_position("AAAA;;AACA", 1, 0))
        self.assertEqual(original_position("AAAA;;AACA", 2, 0), (0,1,0))

    def test_do_not_label_changed_worktree_bytes_as_committed(self):
        def git(*args):
            return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                            "-C", self.folder, *args], stderr=subprocess.DEVNULL).decode().strip()
        git("init")
        file = self.folder / "app.js"
        file.write_text(self.code)
        git("add", "app.js")
        git("commit", "-m", "fixture")
        self.assertEqual(self.index().locate(frame(self.code))[0].doc.commit, git("rev-parse", "HEAD"))
        file.write_text(self.code + " ")
        self.assertFalse(self.index().locate(frame(self.code+" "))[0].doc.commit)
        self.assertIsNone(self.index().locate(frame(self.code))[0])

    def test_excludes_untrusted_sources_and_does_not_join_timing_hints(self):
        for name in (".hidden.js", "credentials.js", "openapi.backup.json", "app.test.js"):
            (self.folder / name).write_text(self.code)
        (self.folder / "link.js").symlink_to(self.folder / ".hidden.js")
        (self.folder / "empty.py").write_bytes(b"\x00")
        idx = self.index()
        self.assertFalse(idx.files)
        trace = link_actions(idx, {"revision": 2, "traffic": [{"action_sequence": 1}],
            "interaction_trace": {"capture": "chromium", "actions": [{"sequence": 1,
                "requests": [{"basis": "time_window_only", "request_id": "1"}], "handlers": []}]}})
        self.assertEqual(trace["actions"][0]["requests"], [])
        self.assertEqual(trace["assertion_result"], "not_checked")


class DiscoveryScopeTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create(username="trace-owner")
        self.viewer = User.objects.create(username="trace-viewer")
        self.project = Project.objects.create(name="Demo", key="DS", owner=self.owner)
        ProjectMember.objects.create(project=self.project, user=self.viewer, role="viewer")

    def test_scoped_project_and_revision_before_source_access(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = ProjectCodeSource.objects.create(project=self.project, local_path=folder.name)
        other = Project.objects.create(name="Other", key="OS", owner=self.owner)
        foreign = ProjectCodeSource.objects.create(project=other, local_path=folder.name)
        (Path(folder.name) / "app.js").write_text("void 0")
        state = {"revision": 2, "source_snapshot": {"source_id": source.pk}, "interaction_trace": {
            "capture": "chromium", "actions": [{"handlers": [frame("void 0")], "sequence": 1, "requests": []}]}}
        def run(user, **extra):
            return discovery_command(self.project.pk, user.pk, "trace",
                                     {"session_id": "session", "revision": 2, **extra})
        with patch("apps.requirements_mgmt.discovery.views.browser_command", return_value=({"state":state},200)) as get:
            self.assertEqual(run(self.viewer)[1], 403)
            get.assert_not_called()
            self.assertEqual(run(self.owner, revision=1)[1],409)
            self.assertEqual(run(self.owner, source_ids=[foreign.pk])[1],400)
            self.assertEqual(run(self.owner, source_ids=["/tmp"])[1],400)
            with patch.dict(os.environ, {"PLATFORM_PREVIEW_ROOTS":""}):
                self.assertEqual(run(self.owner)[0]["gaps"][0]["reason"], "local_not_authorized")
            with patch.dict(os.environ, {"PLATFORM_PREVIEW_ROOTS":folder.name}):
                data, code = run(self.owner, interaction_trace={"actions":[]})
            self.assertEqual(code, 200)
            self.assertEqual(data["actions"][0]["handlers"][0]["source"]["file"], "app.js")
            self.assertNotIn(folder.name, json.dumps(data))
