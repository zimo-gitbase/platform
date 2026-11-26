import shutil
import subprocess
from typing import Any


def _docker_usable(docker_bin: str | None) -> bool:
    if not docker_bin:
        return False
    try:
        probe = subprocess.run([docker_bin, "info"], capture_output=True, text=True, timeout=3)
        return probe.returncode == 0
    except Exception:
        return False


def run_in_container_sandbox(
    command: str,
    image: str = "python:3.12-alpine",
    timeout: int = 30,
    network_disabled: bool = True,
) -> dict[str, Any]:
    """
    强隔离容器执行沙箱：
    优先使用 Docker 临时容器（--rm + 内存/CPU 限额 + 断网）执行命令；
    若宿主机未安装 Docker 或 Docker daemon 未运行，则明确标记 isolated=False 并以受限子进程降级执行。
    """
    docker_bin = shutil.which("docker")
    if _docker_usable(docker_bin):
        cmd = [
            docker_bin,
            "run",
            "--rm",
            "--memory=256m",
            "--cpus=0.5",
        ]
        if network_disabled:
            cmd.append("--network=none")
        cmd.extend([image, "sh", "-c", command])
        isolated = True
    else:
        cmd = ["sh", "-c", command]
        isolated = False

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return {
            "ok": proc.returncode == 0,
            "isolated": isolated,
            "returncode": proc.returncode,
            "stdout": proc.stdout[-3000:],
            "stderr": proc.stderr[-1500:],
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "isolated": isolated,
            "returncode": -1,
            "stdout": "",
            "stderr": f"命令执行超时（>{timeout}s）",
        }
    except Exception as exc:
        return {
            "ok": False,
            "isolated": isolated,
            "returncode": -1,
            "stdout": "",
            "stderr": str(exc),
        }
