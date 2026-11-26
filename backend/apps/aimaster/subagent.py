import concurrent.futures
import time
from typing import Any, Callable


def run_with_self_correction(
    fn: Callable[[dict[str, Any]], dict[str, Any]],
    args: dict[str, Any],
    max_retries: int = 2,
    fix_args_fn: Callable[[dict[str, Any], str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """
    带自我纠错的重试执行器：
    当工具调用失败或抛出异常时，尝试通过 fix_args_fn 修正参数并退避重试。
    """
    cur_args = dict(args)
    last_error = ""
    for attempt in range(max_retries + 1):
        try:
            res = fn(cur_args)
            if isinstance(res, dict) and res.get("ok", True):
                return {"ok": True, "attempts": attempt + 1, "result": res}
            last_error = str(res.get("error") or "执行返回失败")
        except Exception as exc:
            last_error = str(exc)

        if attempt < max_retries:
            if fix_args_fn is not None:
                cur_args = fix_args_fn(cur_args, last_error)
            time.sleep(0.1 * (attempt + 1))

    return {"ok": False, "attempts": max_retries + 1, "error": last_error}


def run_subagents_parallel(
    subtasks: list[dict[str, Any]],
    max_workers: int = 4,
) -> dict[str, Any]:
    """
    Sub-Agent 并发调度器：
    并发执行多个子代理任务，单个子代理失败隔离，不影响其他子代理结果汇总。
    """
    if not subtasks:
        return {"total": 0, "passed": 0, "failed": 0, "results": []}

    workers = max(1, min(max_workers, len(subtasks)))
    results: list[dict[str, Any]] = []

    def _run_one(task: dict[str, Any]) -> dict[str, Any]:
        name = task.get("name", "subagent")
        fn = task["fn"]
        args = task.get("args") or {}
        max_retries = int(task.get("max_retries", 1))
        fix_fn = task.get("fix_args_fn")
        out = run_with_self_correction(fn, args, max_retries=max_retries, fix_args_fn=fix_fn)
        return {"name": name, **out}

    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_run_one, t) for t in subtasks]
        for fut in concurrent.futures.as_completed(futures):
            results.append(fut.result())

    passed = sum(1 for r in results if r["ok"])
    return {"total": len(subtasks), "passed": passed, "failed": len(subtasks) - passed, "results": results}
