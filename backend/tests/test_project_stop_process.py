"""An actual owned subprocess exits before cancellation is acknowledged."""
import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch
from django.test import SimpleTestCase
from apps.projects import fuzz


@skipUnless(os.name=="posix","process-group test requires POSIX")
class FuzzProcessStopTests(SimpleTestCase):
    def test_supervised_child_is_actually_terminated_before_ack(self):
        with tempfile.TemporaryDirectory() as folder:
            marker=Path(folder)/"pid"
            flag=threading.Event()
            flag.set()
            outcomes=[]
            child_code="import os, pathlib, time; pathlib.Path(__import__('sys').argv[1]).write_text(str(os.getpid())); time.sleep(60)"
            def worker():
                try:
                    fuzz._run_process([sys.executable,"-c",child_code,str(marker)],run_id=91,timeout=20)
                    outcomes.append("unexpected")
                except fuzz.FuzzCancelled:
                    outcomes.append("cancelled")
            with patch.object(fuzz,"_heartbeat",side_effect=lambda _id:flag.is_set()), \
                 patch.object(fuzz,"_still_running",side_effect=lambda _id:flag.is_set()), \
                 patch.object(fuzz,"_worker_exited") as ack:
                t=threading.Thread(target=worker);t.start()
                deadline=time.monotonic()+5
                while not marker.exists() and time.monotonic()<deadline:
                    time.sleep(.03)
                self.assertTrue(marker.exists())
                pid=int(marker.read_text())
                flag.clear();t.join(timeout=5)
                self.assertFalse(t.is_alive(),"cancellation must not leave subprocess running")
                self.assertEqual(outcomes,["cancelled"])
                ack.assert_called_once_with(91)
                with self.assertRaises(ProcessLookupError):
                    os.kill(pid,0)
