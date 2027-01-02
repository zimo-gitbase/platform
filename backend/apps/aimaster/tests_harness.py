import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from apps.aimaster.container_sandbox import run_in_container_sandbox
from apps.aimaster.context import compact_messages, format_project_context_prompt
from apps.aimaster.harness import (
    MasterSession,
    TOOL_SCHEMAS,
    _SESSIONS,
    _extract_quick_replies,
    _fallback_chat_reply,
    _run_harness_loop,
    append_user_message,
    cancel_session,
    issue_stream_ticket,
    verify_stream_ticket,
)
from apps.aimaster.sandbox import classify_tool_risk
from apps.aimaster.subagent import run_subagents_parallel, run_with_self_correction
from apps.aimaster.tools import TOOL_REGISTRY


class AiMasterHarnessTests(unittest.TestCase):
    def test_1_context_compaction(self):
        msgs = [{"role": "system", "content": "sys"}]
        for i in range(12):
            msgs.append({"role": "tool", "content": f"log-{i}-" + ("x" * 300)})
        compacted = compact_messages(msgs, max_chars=2500, keep_recent=3)
        total_len = sum(len(json.dumps(m, ensure_ascii=False)) for m in compacted)
        self.assertLessEqual(total_len, 2500)
        self.assertEqual(compacted[0]["role"], "system")
        self.assertEqual(len(compacted), 5)  # system + summary + 3 recent

    def test_2_container_sandbox_echo(self):
        res = run_in_container_sandbox("echo hello_sandbox", timeout=5)
        self.assertTrue(res["ok"])
        self.assertIn("hello_sandbox", res["stdout"])

    def test_3_subagent_parallel_and_self_correction(self):
        attempts = {"count": 0}

        def flaky_fn(args):
            attempts["count"] += 1
            if attempts["count"] < 2:
                return {"ok": False, "error": "bad_param"}
            return {"ok": True, "val": args.get("fixed")}

        res = run_with_self_correction(
            flaky_fn,
            {"fixed": False},
            max_retries=2,
            fix_args_fn=lambda a, _err: {**a, "fixed": True},
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["attempts"], 2)

        batch = run_subagents_parallel([
            {"name": "a", "fn": lambda _a: {"ok": True}},
            {"name": "b", "fn": lambda _a: {"ok": False, "error": "boom"}, "max_retries": 0},
        ])
        self.assertEqual(batch["total"], 2)
        self.assertEqual(batch["passed"], 1)
        self.assertEqual(batch["failed"], 1)

    def test_4_tool_schemas_registered_and_aligned(self):
        schema_names = {s["function"]["name"] for s in TOOL_SCHEMAS}
        expected = {
            "run_autonomous_browser",
            "fetch_web_doc",
            "run_tia",
            "run_sandbox_cmd",
            "run_parallel_checks",
            "discover_project_apis",
            "trigger_pipeline_run",
            "get_pipeline_report",
            "query_project_defects",
            "create_project_defect",
        }
        self.assertTrue(expected.issubset(schema_names))
        # These scope-aware tools must run in the session-bound dispatcher, not an
        # unrestricted registry call that could accept a caller-chosen operator.
        builtins = {"update_plan", "delegate_subagent", "delegate_module_subagents",
                    "browser_open","browser_list","browser_latest","browser_action","browser_visual","browser_visual_next","browser_vision_probe","browser_close",
                    "browser_modules_preview","browser_modules_capture","browser_requirements_trace","browser_requirements_preview","browser_requirements_capture",
                    "source_preview_open","source_preview_list","source_preview_close"}
        for name in schema_names:
            self.assertTrue(name in TOOL_REGISTRY or name in builtins, f"工具未注册: {name}")

    def test_5_project_context_prompt_and_harness_loop(self):
        prompt = format_project_context_prompt({
            "project_id": 8,
            "project_name": "华利乐境",
            "project_key": "HL",
            "base_url": "http://localhost:8840/",
            "code_dir": "/Users/mac/projects/bili-music",
            "api_count": 14,
            "testcase_count": 14,
            "open_defect_count": 2,
            "latest_pipeline": {"run_id": 9, "status": "done", "verdict": "fail", "brief_snippet": "发现高危泄露"},
        })
        self.assertIn("华利乐境", prompt)
        self.assertIn("http://localhost:8840/", prompt)
        self.assertIn("Run #9", prompt)

        captured_system = {"text": ""}
        turn = {"n": 0}

        def fake_llm(messages, _tools):
            captured_system["text"] = messages[0]["content"]
            turn["n"] += 1
            if turn["n"] == 1:
                return {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "function": {
                                "name": "run_sandbox_cmd",
                                "arguments": json.dumps({"command": "echo harness_ok"}),
                            },
                        }
                    ],
                }
            return {"role": "assistant", "content": "全部检查完成"}

        sess = MasterSession(session_id="test-sess", project_id=8, goal="执行一次沙箱检查")
        _run_harness_loop(sess, llm_fn=fake_llm, max_steps=4)
        self.assertTrue(sess.finished)
        self.assertIn("当前项目：", captured_system["text"])
        event_types = [e["type"] for e in sess.events]
        self.assertIn("tool_result", event_types)
        self.assertIn("final_report", event_types)
        self.assertIn("done", event_types)

    def test_6_high_risk_gate_ticket_and_cancel(self):
        self.assertTrue(classify_tool_risk("trigger_pipeline_run", {"project_id": 8})["high_risk"])
        self.assertTrue(classify_tool_risk("create_project_defect", {"title": "t"})["high_risk"])
        self.assertFalse(classify_tool_risk("get_pipeline_report", {"project_id": 8})["high_risk"])

        ticket = issue_stream_ticket("sess-abc", ttl_seconds=60)
        self.assertFalse(verify_stream_ticket("sess-other", ticket))
        ticket2 = issue_stream_ticket("sess-abc", ttl_seconds=60)
        self.assertTrue(verify_stream_ticket("sess-abc", ticket2))
        self.assertFalse(verify_stream_ticket("sess-abc", ticket2))  # 一次性消费

        sess = MasterSession(session_id="sess-cancel", project_id=8, goal="测试中止")
        _SESSIONS["sess-cancel"] = sess
        self.assertTrue(cancel_session("sess-cancel"))
        self.assertTrue(sess.cancelled)
        self.assertIn("cancelled", [e["type"] for e in sess.events])
        _SESSIONS.pop("sess-cancel", None)

    def test_7_multiturn_chat_and_quick_replies(self):
        clean, opts = _extract_quick_replies("请问项目类型？\n[OPTIONS: Web 网页 | Android | iOS]")
        self.assertEqual(clean, "请问项目类型？")
        self.assertEqual(opts, ["Web 网页", "Android", "iOS"])

        text1, opts1 = _fallback_chat_reply("给我测一个项目", {})
        self.assertIn("哪种类型", text1)
        self.assertIn("Web 网页", opts1)

        text2, opts2 = _fallback_chat_reply("是一个网页", {"base_url": "http://localhost:8840"})
        self.assertIn("访问地址", text2)
        self.assertTrue(len(opts2) >= 1)

        sess = MasterSession(session_id="sess-chat", project_id=8, goal="给我测一个项目", chat_mode=True)
        _SESSIONS["sess-chat"] = sess
        self.assertTrue(append_user_message("sess-chat", "是一个网页"))
        self.assertEqual(sess.pending_user_messages, ["是一个网页"])
        _SESSIONS.pop("sess-chat", None)

    def test_8_p0_p1_real_capabilities_self_test(self):
        import http.server
        import socketserver
        import tempfile
        import threading
        import time

        from apps.aimaster.bg_tasks import get_bg_task_logs, list_bg_tasks, start_bg_task, stop_bg_task
        from apps.aimaster.context import (
            clear_project_chat_history,
            list_project_sessions,
            load_project_chat_history,
            load_project_memories,
            save_project_chat_history,
            save_project_memory,
        )
        from apps.aimaster.tools import (
            edit_local_file,
            http_request,
            inspect_image_multimodal,
            list_dir,
            run_parallel_checks,
            search_code,
            write_local_file,
        )

        # 1. P0 #1 & #3: 真实磁盘目录浏览 + 写入 + 精准编辑 + 代码搜索 + 高危门禁校验
        self.assertTrue(classify_tool_risk("write_local_file", {"path": "/tmp/a"})["high_risk"])
        self.assertTrue(classify_tool_risk("edit_local_file", {"path": "/tmp/a"})["high_risk"])
        self.assertTrue(classify_tool_risk("stop_bg_task", {"task_id": "bg-1"})["high_risk"])

        with tempfile.TemporaryDirectory() as tmpdir:
            f1 = f"{tmpdir}/demo.py"
            w = write_local_file(f1, "def hello():\n    return 'old_value'\n")
            self.assertTrue(w["ok"])
            ld = list_dir(tmpdir)
            self.assertTrue(ld["ok"])
            self.assertIn("demo.py", ld["entries"])
            sc = search_code("old_value", tmpdir)
            self.assertTrue(sc["ok"])
            self.assertGreaterEqual(sc["count"], 1)
            ed = edit_local_file(f1, "old_value", "new_value")
            self.assertTrue(ed["ok"])
            self.assertEqual(ed["replacements"], 1)
            self.assertIn("new_value", Path(f1).read_text(encoding="utf-8"))

            # 8. P1 #8: 多模态识图工具（真实读取本地 PNG 文件）
            png_path = f"{tmpdir}/sample.png"
            Path(png_path).write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
            vis = inspect_image_multimodal(png_path, dry_run=True)
            self.assertTrue(vis["ok"])
            self.assertEqual(vis["mime"], "image/png")

        # 2. P0 #2: 真实本地 HTTP Server 接口直测
        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"ping":"pong"}')

            def log_message(self, *_args):
                pass

        srv = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            hr = http_request(f"http://127.0.0.1:{port}/health")
            self.assertTrue(hr["ok"])
            self.assertEqual(hr["status_code"], 200)
            self.assertIn("pong", hr["body"])
        finally:
            srv.shutdown()
            srv.server_close()

        # 6. P1 #6: 真实后台长任务启动 + 列表 + 日志采集 + 终止
        bg = start_bg_task("python3 -c \"import time,sys; print('BG_ALIVE', flush=True); time.sleep(5)\"")
        self.assertTrue(bg["ok"])
        tid = bg["task_id"]
        time.sleep(0.3)
        self.assertGreaterEqual(list_bg_tasks()["count"], 1)
        logs = get_bg_task_logs(tid)
        self.assertTrue(logs["ok"])
        self.assertIn("BG_ALIVE", logs["logs"])
        stopped = stop_bg_task(tid)
        self.assertTrue(stopped["ok"])
        self.assertEqual(stopped["status"], "exited")

        # 4 & 7. P0 #4 (update_plan) & P1 #7 (delegate_subagent) 真实主循环端到端验证
        call_seq = {"n": 0}

        def harness_llm(_messages, _tools):
            call_seq["n"] += 1
            if call_seq["n"] == 1:
                return {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "function": {
                                "name": "update_plan",
                                "arguments": json.dumps({"steps": [{"title": "探索代码", "status": "in_progress"}]}),
                            },
                        },
                        {
                            "id": "c2",
                            "function": {
                                "name": "delegate_subagent",
                                "arguments": json.dumps({"role": "接口审计员", "task": "检查接口", "max_steps": 2}),
                            },
                        },
                    ],
                }
            return {"role": "assistant", "content": "子代理与任务清单均已完成"}

        sess = MasterSession(session_id="sess-p0p1", project_id=99991, goal="测试 P0+P1", chat_mode=False)
        _run_harness_loop(sess, llm_fn=harness_llm, max_steps=4)
        ev_types = [e["type"] for e in sess.events]
        self.assertIn("plan_update", ev_types)
        self.assertIn("final_report", ev_types)

        # 9. P1 #9: 多会话归档切换 + 项目级长期记忆持久化
        save_project_chat_history(99991, {"session_id": "s-a", "goal": "会话A", "events": [{"type": "user_message", "message": "A"}]})
        save_project_chat_history(99991, {"session_id": "s-b", "goal": "会话B", "events": [{"type": "user_message", "message": "B"}]})
        sess_list = list_project_sessions(99991)
        self.assertGreaterEqual(len(sess_list), 2)
        self.assertEqual(load_project_chat_history(99991, session_id="s-a")["goal"], "会话A")
        mem_res = save_project_memory(99991, "test_account", "steven / 788712")
        self.assertTrue(mem_res["ok"])
        self.assertEqual(load_project_memories(99991).get("test_account"), "steven / 788712")
        clear_project_chat_history(99991)

        # 5. P0 #5: 并发只读检查
        par = run_parallel_checks([{"tool": "list_bg_tasks", "args": {}}, {"tool": "list_memories", "args": {"project_id": 99991}}])
        self.assertEqual(par["passed"], 2)

    def test_9_vibe_coding_5_pillars(self):
        import tempfile
        from apps.aimaster.harness import _select_model_for_messages
        from apps.aimaster.tools import edit_local_file, rollback_file_edit, write_local_file

        # 1. Diff preview & rollback
        with tempfile.TemporaryDirectory() as tmpdir:
            fp = f"{tmpdir}/t.py"
            w = write_local_file(fp, "x = 1\n")
            self.assertTrue(w["ok"] and w.get("snapshot_id"))
            risk = classify_tool_risk("edit_local_file", {"path": fp, "target": "x = 1", "replacement": "x = 2"})
            self.assertTrue(risk["high_risk"])
            self.assertIn("-x = 1", risk.get("diff_preview", ""))
            self.assertIn("+x = 2", risk.get("diff_preview", ""))
            ed = edit_local_file(fp, "x = 1", "x = 2")
            self.assertTrue(ed["ok"] and ed.get("snapshot_id"))
            self.assertEqual(Path(fp).read_text(encoding="utf-8"), "x = 2\n")
            rb = rollback_file_edit(ed["snapshot_id"])
            self.assertTrue(rb["ok"])
            self.assertEqual(Path(fp).read_text(encoding="utf-8"), "x = 1\n")

        # 2. Dual-model auto routing
        cfg = {"model": "deepseek-v4.1-flash", "strong_model": "deepseek-reasoner"}
        self.assertEqual(_select_model_for_messages([{"role": "user", "content": "你好"}], cfg), "deepseek-v4.1-flash")
        self.assertEqual(_select_model_for_messages([{"role": "user", "content": "帮我排查根因"}], cfg), "deepseek-reasoner")
        self.assertEqual(_select_model_for_messages([{"role": "tool", "content": '{"ok": false, "error": "boom"}'}], cfg), "deepseek-reasoner")


if __name__ == "__main__":
    unittest.main()
