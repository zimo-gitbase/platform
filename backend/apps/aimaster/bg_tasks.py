import os
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any


@dataclass
class BgTask:
    task_id: str
    command: str
    cwd: str
    proc: subprocess.Popen
    started_at: float = field(default_factory=time.time)
    logs: deque[str] = field(default_factory=lambda: deque(maxlen=500))
    lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def status(self) -> str:
        return "running" if self.proc.poll() is None else "exited"

    @property
    def returncode(self) -> int | None:
        return self.proc.poll()


_BG_TASKS: dict[str, BgTask] = {}
_BG_LOCK = threading.Lock()


def _drain_stream(task: BgTask) -> None:
    if not task.proc.stdout:
        return
    try:
        for line in task.proc.stdout:
            with task.lock:
                task.logs.append(line.rstrip("\n"))
    except Exception:
        pass


def start_bg_task(command: str, cwd: str = ".") -> dict[str, Any]:
    """启动后台常驻/长耗时进程（如 dev server、长跑测试），实时采集日志。"""
    if not command or not command.strip():
        return {"ok": False, "error": "command 不能为空"}
    work_dir = cwd or "."
    if not os.path.isdir(work_dir):
        return {"ok": False, "error": f"工作目录不存在: {work_dir}"}
    proc = subprocess.Popen(
        command,
        shell=True,
        cwd=work_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    tid = f"bg-{uuid.uuid4().hex[:8]}"
    task = BgTask(task_id=tid, command=command, cwd=work_dir, proc=proc)
    with _BG_LOCK:
        _BG_TASKS[tid] = task
    threading.Thread(target=_drain_stream, args=(task,), daemon=True).start()
    return {"ok": True, "task_id": tid, "pid": proc.pid, "status": task.status, "cwd": work_dir}


def list_bg_tasks() -> dict[str, Any]:
    """列出当前所有后台任务及其运行状态。"""
    with _BG_LOCK:
        items = [
            {
                "task_id": t.task_id,
                "pid": t.proc.pid,
                "command": t.command,
                "cwd": t.cwd,
                "status": t.status,
                "returncode": t.returncode,
            }
            for t in _BG_TASKS.values()
        ]
    return {"ok": True, "count": len(items), "tasks": items}


def get_bg_task_logs(task_id: str, tail_lines: int = 80) -> dict[str, Any]:
    """查看指定后台任务的运行状态与最近日志输出。"""
    with _BG_LOCK:
        task = _BG_TASKS.get(task_id)
    if not task:
        return {"ok": False, "error": f"后台任务不存在: {task_id}"}
    n = max(1, min(int(tail_lines or 80), 300))
    with task.lock:
        lines = list(task.logs)[-n:]
    return {
        "ok": True,
        "task_id": task_id,
        "status": task.status,
        "returncode": task.returncode,
        "logs": "\n".join(lines),
    }


def stop_bg_task(task_id: str) -> dict[str, Any]:
    """终止正在运行的后台任务。"""
    with _BG_LOCK:
        task = _BG_TASKS.get(task_id)
    if not task:
        return {"ok": False, "error": f"后台任务不存在: {task_id}"}
    if task.proc.poll() is None:
        try:
            task.proc.terminate()
            task.proc.wait(timeout=3)
        except Exception:
            try:
                task.proc.kill()
                task.proc.wait(timeout=2)
            except Exception:
                pass
    return {"ok": True, "task_id": task_id, "status": task.status, "returncode": task.returncode}
