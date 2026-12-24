"""自动爬取编排（任务化 + 流式进度）。

POST 只负责校验并创建 CrawlJob、立即返回 job_id；真正的抓取在后台线程里跑：
逐页读取爬取进程的输出，每抓完一页就立刻入库并把进度事件写入任务记录，
前端通过 SSE 流（或轮询快照）实时看到「当前正在抓哪个页面、已抓几页、入库多少元素」。
支持总超时（到点杀进程、已抓部分保留）与手动停止。

执行体有两种（绞杀者迁移第二步）：优先经 runner 的 TS 爬虫（/crawl 端点，
crawl.ts 与本地 crawl_runner.py 同一 JSONL 事件协议、同一入库契约）；
runner 未配置/不可达时自动回退本地 Python 爬虫子进程，行为不变。
"""
from __future__ import annotations
import json, queue, subprocess, sys, tempfile, threading, time
from pathlib import Path

from django.utils import timezone

from apps.projects.security_scan import host_allowed
from . import services as element_services
from . import ts_crawl
from .models import CrawlJob

HERE = Path(__file__).resolve().parent
TERMINAL = ("done", "error", "timeout", "cancelled")


def job_snapshot(job: CrawlJob) -> dict:
    return {"job_id": job.id, "status": job.status, "start_url": job.start_url,
            "current_url": job.current_url, "pages_done": job.pages_done,
            "elements_done": job.elements_done, "login_performed": job.login_performed,
            "errors": job.errors or [], "message": job.message,
            "timeout_seconds": job.timeout_seconds, "events": job.events or [],
            "created_at": job.created_at.isoformat() if job.created_at else "",
            "finished_at": job.finished_at.isoformat() if job.finished_at else ""}


def start_crawl(project, start_url: str, max_pages: int = 30, max_depth: int = 3,
                username: str = "", password: str = "",
                timeout_seconds: int = 300, background: bool = True) -> dict:
    if not start_url:
        return {"ok": False, "error": "start_url 必填：被测系统的入口地址"}
    if not host_allowed(project, start_url):
        return {"ok": False,
                "error": "目标不在授权白名单内：本机/内网地址可直接抓，公网域名请先加到项目白名单（allowed_hosts）"}
    timeout_seconds = max(5, min(int(timeout_seconds or 300), 1800))
    job = CrawlJob.objects.create(
        project=project, start_url=start_url,
        max_pages=max(1, min(int(max_pages or 30), 100)),
        timeout_seconds=timeout_seconds)
    cfg = {"start_url": start_url, "max_pages": job.max_pages,
           "max_depth": max(0, min(int(max_depth or 3), 5)),
           "extract_js": str(HERE / "extract.js"),
           "clickables_js": str(HERE / "clickables.js"),
           "username": username, "password": password}
    try:  # TS 爬虫直接吃源码（不依赖两端文件路径一致）；本地爬虫仍走路径字段
        cfg["extract_js_source"] = (HERE / "extract.js").read_text(encoding="utf-8")
        cfg["clickables_js_source"] = (HERE / "clickables.js").read_text(encoding="utf-8")
    except OSError:
        pass
    if background:
        _start_thread(job.id, cfg, use_ts=ts_crawl.available())
    else:
        _run_job(job.id, cfg)
    return {"ok": True, "job_id": job.id, "status": job.status}


def _start_thread(job_id: int, cfg: dict, use_ts: bool) -> None:
    try:
        from apps.core.resource_isolation import _get_redis_client
        from apps.elements.tasks import run_crawl_task

        if _get_redis_client() is not None and hasattr(run_crawl_task, "delay"):
            run_crawl_task.delay(job_id, cfg, use_ts)
            return
    except Exception:
        pass
    target = _run_job_ts if use_ts else _run_job
    threading.Thread(target=target, args=(job_id, cfg), daemon=True).start()


def _save_with_retry(job: CrawlJob, **kwargs) -> None:
    """SQLite 单写者锁：并发保存偶发 'database table is locked'，短退避重试几次再放弃。"""
    from django.db import OperationalError
    for attempt in range(6):
        try:
            job.save(**kwargs)
            return
        except OperationalError as exc:
            if "locked" not in str(exc) or attempt == 5:
                raise
            time.sleep(0.25 * (attempt + 1))


def _db_call(fn):
    """抓取入库用的数据库调用：与前端轮询等并发请求偶发撞 SQLite 锁，退避重试。"""
    from django.db import OperationalError
    for attempt in range(8):
        try:
            return fn()
        except OperationalError as exc:
            if "locked" not in str(exc) or attempt == 7:
                raise
            time.sleep(0.3 * (attempt + 1))


def cancel_crawl(job: CrawlJob) -> dict:
    if job.status != "running":
        return {"ok": False, "error": f"任务已结束（{job.status}），无需停止"}
    job.cancel_requested = True
    _save_with_retry(job, update_fields=["cancel_requested"])
    return {"ok": True, "job_id": job.id, "status": "cancelling"}


def _append_event(job: CrawlJob, event: dict) -> None:
    events = list(job.events or [])
    events.append(event)
    job.events = events[-1000:]


def _save(job: CrawlJob) -> None:
    """保存前先回读 cancel_requested，避免用内存里的旧值覆盖掉用户的停止请求。"""
    try:
        job.refresh_from_db(fields=["cancel_requested"])
    except Exception:
        pass
    _save_with_retry(job)


def _stage(job: CrawlJob, text: str) -> None:
    _append_event(job, {"type": "stage", "text": text})
    _save(job)


def _finish(job: CrawlJob, status: str, message: str) -> None:
    job.status = status
    job.message = message[:500]
    job.finished_at = timezone.now()
    _append_event(job, {"type": status, "message": job.message,
                        "pages": job.pages_done, "elements": job.elements_done})
    _save_with_retry(job)


def _ingest_runtime_api(project, payload: dict) -> None:
    """将爬虫运行时抓包事件幂等写入 DiscoveredApi(source='runtime')，供前后端交叉映证。"""
    import hashlib
    from apps.projects.models import DiscoveredApi
    method = str(payload.get("method") or "GET").upper()[:10]
    path = str(payload.get("path") or "").strip()[:500]
    if not path or not path.startswith("/"):
        return
    fp = hashlib.sha256(f"runtime|{method}|{path}".encode("utf-8")).hexdigest()[:32]
    req_params = {
        "query_keys": payload.get("query_keys") or [],
        "body_keys": payload.get("body_keys") or [],
        "action_label": str(payload.get("action_label") or "")[:120],
        "status": payload.get("status"),
    }
    resp_fields = {k: "observed" for k in (payload.get("response_keys") or [])[:20] if isinstance(k, str)}
    DiscoveredApi.objects.update_or_create(
        project=project,
        fingerprint=fp,
        defaults={
            "method": method,
            "path": path,
            "summary": f"运行时触发（{payload.get('action_label') or 'page'} -> HTTP {payload.get('status')}）"[:300],
            "request_params": req_params,
            "response_fields": resp_fields,
            "source": "runtime",
        },
    )


def _handle_payload(job: CrawlJob, project, payload: dict, state: dict) -> None:
    """处理一条爬虫事件（本地子进程与 TS 服务共用同一套入库逻辑）。
    state: {pending_shot, summary, final_error}，由调用方持有。"""
    if "__visiting__" in payload:
        state["pending_shot"] = None  # 新视图开始访问，上一张未挂载的截图作废
        job.current_url = payload["__visiting__"]
        _append_event(job, {"type": "visiting", "url": job.current_url,
                            "view": payload.get("__view__", "")})
        _save(job)
    elif "__shot__" in payload:
        state["pending_shot"] = payload  # 挂到紧随其后的视图 payload 上
    elif "__action__" in payload:
        _append_event(job, {"type": "action", "view": payload["__action__"],
                            "api_calls": payload.get("api_calls") or []})
        _save(job)
    elif "__network__" in payload:
        try:
            _db_call(lambda: _ingest_runtime_api(project, payload))
        except Exception:
            pass
        _append_event(job, {"type": "network", **{k: v for k, v in payload.items() if k != "__network__"}})
        _save(job)
    elif "__transition__" in payload:
        _append_event(job, {"type": "transition", **{k: v for k, v in payload.items() if k != "__transition__"}})
        _save(job)
    elif "__ax__" in payload:
        _append_event(job, {"type": "ax", **{k: v for k, v in payload.items() if k != "__ax__"}})
        _save(job)
    elif "__runtime_error__" in payload:
        _append_event(job, {"type": "runtime_error", **{k: v for k, v in payload.items() if k != "__runtime_error__"}})
        _save(job)
    elif "__probe__" in payload:
        _append_event(job, {"type": "probe", **{k: v for k, v in payload.items() if k != "__probe__"}})
        _save(job)
    elif "__stage__" in payload:
        _stage(job, payload["__stage__"])
    elif "__summary__" in payload:
        state["summary"] = payload["__summary__"]
    elif "error" in payload:
        state["final_error"] = str(payload["error"])
    else:
        # 存储身份用「网址 + 点击路径」（结构身份）：内容小改动时重抓是原地更新同一视图，
        # 不会因正文签名变化不断生出新页面；签名只用于单次探索内的去重。
        structural_key = (payload.get("url", "") + "|" +
                          json.dumps(payload.get("click_path") or [],
                                     ensure_ascii=False, sort_keys=True))
        try:
            count = _db_call(lambda: element_services.upsert_page_elements(
                project, payload.get("url", ""), payload.get("title", ""),
                payload.get("elements", []),
                name=payload.get("view_name", ""),
                page_key=structural_key,
                click_path=payload.get("click_path"),
                source="crawl"))
            if state["pending_shot"]:
                shot = state["pending_shot"]
                _db_call(lambda: element_services.set_page_shot(
                    project, structural_key, shot.get("image", ""),
                    shot.get("vp") or []))
                state["pending_shot"] = None
        except Exception as exc:
            # 单页入库失败（多为 SQLite 锁）只记下这一页，继续抓后面的，不整单报废
            job.errors = list(job.errors or []) + [
                f"入库失败（{payload.get('view_name', '')}）：{exc}"]
            _append_event(job, {"type": "error",
                                "message": f"入库失败：{exc}"})
            _save(job)
            return
        job.pages_done += 1
        job.elements_done += count
        job.current_url = payload.get("url", "")
        _append_event(job, {"type": "page", "url": job.current_url,
                            "view": payload.get("view_name", ""),
                            "title": payload.get("title", ""), "count": count,
                            "controls": [str(e.get("name", ""))[:40] for e in payload.get("elements", [])[:60]],
                            "api_calls": payload.get("api_calls") or [],
                            "pages_done": job.pages_done,
                            "elements_done": job.elements_done})
        _save(job)


def _finish_from_outcome(job: CrawlJob, state: dict, *, cancelled: bool = False,
                         timed_out: bool = False, extra_error: str = "") -> None:
    """两种执行体共用的收尾判定：取消 > 超时 > 零页报错 > 完成。"""
    summary = state.get("summary") or {}
    job.login_performed = bool(summary.get("login_performed"))
    job.errors = summary.get("errors", [])
    if cancelled:
        _finish(job, "cancelled",
                f"已停止：保留已抓到的 {job.pages_done} 页 / {job.elements_done} 个元素")
    elif timed_out:
        _finish(job, "timeout",
                f"抓取超时（{job.timeout_seconds} 秒）：已保存 {job.pages_done} 页 / "
                f"{job.elements_done} 个元素，可缩小页数或加大超时后重试")
    elif job.pages_done == 0 and job.errors:
        _finish(job, "error", f"抓取失败：{job.errors[0]}")
    elif job.pages_done == 0 and (state.get("final_error") or extra_error):
        _finish(job, "error",
                f"抓取失败：{state.get('final_error') or extra_error}")
    else:
        _finish(job, "done",
                f"抓取完成：共 {job.pages_done} 页，入库 {job.elements_done} 个元素"
                + ("（已自动登录）" if job.login_performed else ""))


def _run_job(job_id: int, cfg: dict) -> None:
    from django.db import connection, close_old_connections
    close_old_connections()
    proc = None
    cfg_path = None
    err_path = None
    try:
        job = CrawlJob.objects.get(id=job_id)
        project = job.project
        _stage(job, "任务已启动，正在检查浏览器环境…")
        # 超时是整个任务的总时长上限：从任务启动算起，环境补齐与抓取共用同一个截止时间
        job_deadline = time.monotonic() + job.timeout_seconds
        from apps.executions.provision import status as prov_status, provision
        st = prov_status()
        if not (st["playwright"] and st["chromium"]):
            _stage(job, "浏览器环境不完整，正在自动补齐（首次需下载约 300MB，请耐心等待）…")
            prov_box: dict = {}

            def _do_provision() -> None:
                try:
                    prov_box["result"] = provision()
                except Exception as exc:  # noqa: BLE001
                    prov_box["result"] = {"all_ok": False, "error": str(exc)}

            prov_thread = threading.Thread(target=_do_provision, daemon=True)
            prov_thread.start()
            while prov_thread.is_alive():
                prov_thread.join(timeout=1)
                job.refresh_from_db(fields=["cancel_requested"])
                if job.cancel_requested:
                    _finish(job, "cancelled",
                            "已停止（环境补齐可能仍在后台进行，装好后下次抓取直接开始）")
                    return
                if time.monotonic() > job_deadline:
                    _finish(job, "timeout",
                            f"环境补齐超过设定超时（{job.timeout_seconds} 秒）：已终止。"
                            "浏览器可能仍在后台下载，装好后再抓；或调大超时、"
                            "或按直链手动下载浏览器后重试")
                    return
            result = prov_box.get("result") or {"all_ok": False}
            if not result.get("all_ok"):
                _finish(job, "error", "浏览器环境自动补齐失败，请到接口发现页查看补齐日志")
                return
            _stage(job, "浏览器环境已就绪")
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                         encoding="utf-8") as fh:
            json.dump(cfg, fh)
            cfg_path = fh.name
        err_file = tempfile.NamedTemporaryFile("w", suffix=".log", delete=False)
        err_path = err_file.name
        proc = subprocess.Popen(
            [sys.executable, str(HERE / "crawl_runner.py"), cfg_path],
            stdout=subprocess.PIPE, stderr=err_file, text=True, bufsize=1)
        err_file.close()
        lines: queue.Queue = queue.Queue()

        def _reader() -> None:
            try:
                for raw in proc.stdout:
                    lines.put(raw)
            except Exception:
                pass
            lines.put(None)  # EOF 哨兵

        threading.Thread(target=_reader, daemon=True).start()
        _stage(job, f"浏览器已启动，开始抓取：{cfg['start_url']}")
        deadline = job_deadline  # 与环境补齐共用总超时，补齐耗时会占用抓取预算
        state: dict = {"pending_shot": None, "summary": {}, "final_error": ""}
        timed_out = False
        cancelled = False
        eof = False
        while not eof:
            try:
                raw = lines.get(timeout=0.5)
            except queue.Empty:
                raw = "__tick__"
            if raw is None:
                eof = True
                break
            if raw == "__tick__":
                job.refresh_from_db(fields=["cancel_requested"])
                if job.cancel_requested:
                    cancelled = True
                    proc.kill()
                    break
                if time.monotonic() > deadline:
                    timed_out = True
                    proc.kill()
                    break
                continue
            line = raw.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except ValueError:
                continue
            _handle_payload(job, project, payload, state)
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        try:
            job.refresh_from_db(fields=["cancel_requested"])
        except Exception:
            pass
        extra_error = ""
        if (proc.returncode or 0) != 0:
            tail = ""
            try:
                tail = Path(err_path).read_text(encoding="utf-8", errors="ignore")[-300:]
            except Exception:
                pass
            extra_error = tail or "未知错误"
        _finish_from_outcome(job, state,
                             cancelled=cancelled or job.cancel_requested,
                             timed_out=timed_out, extra_error=extra_error)
    except Exception as exc:  # 编排层兜底：任务不能永远停在 running
        try:
            job = CrawlJob.objects.get(id=job_id)
            if job.status == "running":
                _finish(job, "error", f"抓取异常：{str(exc)[:200]}")
        except Exception:
            pass
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        for p in (cfg_path, err_path):
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except Exception:
                    pass
        connection.close()


def _run_job_ts(job_id: int, cfg: dict) -> None:
    """经 runner 的 TS 爬虫执行抓取：轮询 /crawl 快照，把事件流喂给同一套入库逻辑。
    总超时与取消语义与本地路径一致（到点/取消时通知 runner 杀进程，已入库部分保留）。"""
    from django.db import connection, close_old_connections
    close_old_connections()
    try:
        job = CrawlJob.objects.get(id=job_id)
        project = job.project
        _stage(job, "经 TS 爬虫服务抓取（迁移第二步：爬虫已移植 TypeScript）")
        crawl_id = ts_crawl.start(cfg)
        if not crawl_id:
            _finish(job, "error", "TS 爬虫服务启动抓取失败，请确认 runner 正在运行")
            return
        deadline = time.monotonic() + job.timeout_seconds
        state: dict = {"pending_shot": None, "summary": {}, "final_error": ""}
        offset = 0
        outcome = ""
        while True:
            snap = ts_crawl.snapshot(crawl_id)
            if snap is None:
                state["final_error"] = state["final_error"] or "TS 爬虫服务连接中断"
                break
            events = snap.get("events") or []
            for payload in events[offset:]:
                if isinstance(payload, dict):
                    _handle_payload(job, project, payload, state)
            offset = len(events)
            try:
                job.refresh_from_db(fields=["cancel_requested"])
            except Exception:
                pass
            if job.cancel_requested:
                ts_crawl.cancel(crawl_id)
                outcome = "cancelled"
                break
            if time.monotonic() > deadline:
                ts_crawl.cancel(crawl_id)
                outcome = "timeout"
                break
            status = snap.get("status")
            if status in ("done", "error", "cancelled"):
                if status == "cancelled":
                    outcome = "cancelled"
                elif status == "error" and not state["final_error"]:
                    state["final_error"] = str(snap.get("error")
                                               or "TS 爬虫进程异常退出")
                break
            time.sleep(1)
        try:
            job.refresh_from_db(fields=["cancel_requested"])
        except Exception:
            pass
        _finish_from_outcome(job, state,
                             cancelled=(outcome == "cancelled"
                                        or job.cancel_requested),
                             timed_out=(outcome == "timeout"))
    except Exception as exc:  # 编排层兜底：任务不能永远停在 running
        try:
            job = CrawlJob.objects.get(id=job_id)
            if job.status == "running":
                _finish(job, "error", f"抓取异常：{str(exc)[:200]}")
        except Exception:
            pass
    finally:
        connection.close()
