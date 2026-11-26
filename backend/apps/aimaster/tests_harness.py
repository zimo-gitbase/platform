import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from apps.aimaster.container_sandbox import run_in_container_sandbox
from apps.aimaster.context import compact_messages
from apps.aimaster.subagent import run_subagents_parallel, run_with_self_correction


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


if __name__ == "__main__":
    unittest.main()
