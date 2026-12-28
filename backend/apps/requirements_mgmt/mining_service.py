"""双源需求深度挖掘任务编排服务：仓库物化 → 白盒图谱 → 可选运行时 Playwright 双源抓取 → 交叉映证 → Louvain 聚类 → 原子需求/PRD → 幂等落库。

安全与稳定性不变量：
- 登录密码仅在当前内存调用子进程期间传递，绝不写入 RequirementMiningRun.options 或事件日志；
- SQLite 并发写入全部走退避重试，避免后台任务与前端轮询互相锁死；
- 幂等落库基于 (project, origin_key)，重复执行 N 次不会堆积重复需求，也不会覆盖人工编辑过的 v2+ 需求；
- 取消标志每次关键节点回读数据库，避免内存旧值覆盖取消指令。
"""
from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import OperationalError, close_old_connections, connection, transaction
from django.utils import timezone

from apps.core.module_views import normalize_module
from apps.projects.models import Project
from .product_facts import build_index
from .cross_verify import build_cross_verification, cluster_modules
from .models import (
    CodebaseScanResult,
    ProjectCodeSource,
    Requirement,
    RequirementClarification,
    RequirementDocument,
    RequirementEvidence,
    RequirementMiningRun,
    RequirementReviewIssue,
    RequirementVersion,
)
from .prd_engine import (
    VERIFIED_STATUSES,
    apply_code_map_to_prd,
    assemble_prd_markdown,
    synthesize_requirements,
    verify_and_review_drafts,
)
from .repo_sources import extract_git_insights, materialize_source
from .static_scanner import scan_repository

RUNNER_DIST_CRAWL = Path(settings.BASE_DIR).parent / "runner" / "dist" / "crawl.js"
ELEMENTS_DIR = Path(settings.BASE_DIR) / "apps" / "elements"


def _save_run(run: RequirementMiningRun, update_fields: list[str] | None = None) -> None:
    for attempt in range(6):
        try:
            if update_fields:
                run.save(update_fields=[*update_fields, "updated_at"])
            else:
                run.save()
            return
        except OperationalError as exc:
            if "locked" not in str(exc) or attempt == 5:
                raise
            time.sleep(0.25 * (attempt + 1))


def _record_stage(run: RequirementMiningRun, stage: str, progress: int) -> None:
    run.refresh_from_db(fields=["cancel_requested"])
    events = list(run.events or [])
    events.append({"ts": timezone.now().isoformat(), "stage": stage, "progress": progress})
    run.stage = stage[:200]
    run.progress = max(0, min(100, int(progress)))
    run.events = events[-120:]
    _save_run(run, ["stage", "progress", "events"])


def _is_cancelled(run: RequirementMiningRun) -> bool:
    try:
        run.refresh_from_db(fields=["cancel_requested"])
    except Exception:
        return False
    return bool(run.cancel_requested)


def _run_runtime_crawl_inline(
    project,
    runtime_url: str,
    *,
    max_pages: int = 12,
    max_depth: int = 2,
    username: str = "",
    password: str = "",
    probe_auth: bool = False,
    timeout_seconds: int = 120,
    cancel_check=None,
) -> dict[str, Any]:
    """直接调用 runner/dist/crawl.js 进行一次受控、无残留的运行时双源探索。"""
    from .runtime_scope import entry_error
    from apps.elements.services import upsert_page_elements, set_page_shot
    from apps.elements.crawler import _ingest_runtime_api

    out: dict[str, Any] = {
        "ok": False,
        "pages_done": 0,
        "network": [],
        "transitions": [],
        "ax": [],
        "runtime_errors": [],
        "runtime_gaps": [],
        "blocked_events": [],
        "probes": [],
        "error": "",
    }
    if not runtime_url:
        return out
    out["error"] = entry_error(project, runtime_url)
    if out["error"]:
        return out
    if not RUNNER_DIST_CRAWL.exists():
        out["error"] = "runner/dist/crawl.js 尚未构建，请先在 runner/ 执行 npm run build"
        return out

    if "runtime_observation_v2" not in RUNNER_DIST_CRAWL.read_text(encoding="utf-8"):
        out["error"] = "runner 缺少新版只读采集协议，请在 runner/ 执行 npm run build；本次没有发出运行请求"
        return out
    cfg = {
        "discovery_read_only": True,
        "start_url": runtime_url,
        "max_pages": max(1, min(int(max_pages or 12), 40)),
        "max_depth": max(0, min(int(max_depth), 4)),
        # Read-only discovery never submits login forms or stores access data in the runner config.
        "auth_requested": bool(username or password or probe_auth),
        "probe_auth": False,
        "extract_js_source": (ELEMENTS_DIR / "extract.js").read_text(encoding="utf-8"),
        "clickables_js_source": (ELEMENTS_DIR / "clickables.js").read_text(encoding="utf-8"),
    }
    cfg_path = None
    proc = None
    pending_shot = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as fh:
            json.dump(cfg, fh, ensure_ascii=False)
            cfg_path = fh.name
        proc = subprocess.Popen(
            ["node", str(RUNNER_DIST_CRAWL), cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
            cwd=str(RUNNER_DIST_CRAWL.parent.parent),
        )
        deadline = time.monotonic() + max(15, min(int(timeout_seconds or 120), 300))
        while True:
            if cancel_check and cancel_check():
                proc.terminate()
                out["error"] = "任务已取消"
                break
            if time.monotonic() > deadline:
                proc.terminate()
                out["error"] = f"运行时探索超时（{timeout_seconds}s），保留已采集数据"
                break
            raw = proc.stdout.readline() if proc.stdout else ""
            if not raw:
                if proc.poll() is not None:
                    break
                time.sleep(0.1)
                continue
            line = raw.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if not isinstance(ev, dict):
                continue
            if "__blocked__" in ev:
                out["blocked"] = out.get("blocked", 0) + 1
                if len(out["blocked_events"]) < 80:
                    out["blocked_events"].append({k: v for k, v in ev.items() if k != "__blocked__"})
            elif "__runtime_gap__" in ev:
                if ev.get("from_sig"):
                    ev["from_sig"] = str(ev["from_sig"]).rsplit("#", 1)[-1][:32]
                if len(out["runtime_gaps"]) < 80:
                    out["runtime_gaps"].append({k: v for k, v in ev.items() if k != "__runtime_gap__"})
            elif "__network__" in ev:
                rec = {k: v for k, v in ev.items() if k != "__network__"}
                out["network"].append(rec)
                try:
                    # Failed transport is an observation, not a discovered responding API.
                    if rec.get("outcome") != "transport_failure":
                        _ingest_runtime_api(project, ev)
                except Exception:
                    pass
            elif "__transition__" in ev:
                for k in ("from_sig", "to_sig"):
                    ev[k] = str(ev.get(k, "")).rsplit("#", 1)[-1][:32]
                out["transitions"].append({k: v for k, v in ev.items() if k != "__transition__"})
            elif "__ax__" in ev:
                ev["signature"] = str(ev.get("signature", "")).rsplit("#", 1)[-1][:32]
                out["ax"].append({k: v for k, v in ev.items() if k != "__ax__"})
            elif "__runtime_error__" in ev:
                out["runtime_errors"].append({k: v for k, v in ev.items() if k != "__runtime_error__"})
            elif "__probe__" in ev:
                out["probes"].append({k: v for k, v in ev.items() if k != "__probe__"})
            elif "__shot__" in ev:
                pending_shot = ev
            elif "__visiting__" in ev:
                pending_shot = None
            elif "__summary__" in ev:
                out["summary"] = ev["__summary__"]
            elif "error" in ev:
                out["error"] = str(ev["error"])[:240]
            elif "url" in ev and "elements" in ev:
                structural_key = ev.get("url", "") + "|" + json.dumps(ev.get("click_path") or [], ensure_ascii=False, sort_keys=True)
                try:
                    upsert_page_elements(
                        project, ev.get("url", ""), ev.get("title", ""), ev.get("elements", []),
                        name=ev.get("view_name", ""), page_key=structural_key,
                        click_path=ev.get("click_path"), source="crawl",
                    )
                    if pending_shot:
                        set_page_shot(project, structural_key, pending_shot.get("image", ""), pending_shot.get("vp") or [])
                        pending_shot = None
                except Exception:
                    pass
                out["pages_done"] += 1
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        out["ok"] = out["pages_done"] > 0 or bool(out["network"])
    except Exception as exc:
        out["error"] = str(exc)[:240]
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
    finally:
        if cfg_path:
            try:
                Path(cfg_path).unlink(missing_ok=True)
            except Exception:
                pass
    return out


def execute_mining_pipeline(
    project,
    run: RequirementMiningRun,
    *,
    runtime_url: str = "",
    crawl_opts: dict[str, Any] | None = None,
    use_llm: bool = False,
    use_semantic_llm: bool = False,
    include_unconfirmed: bool = False,
    force_refresh_repos: bool = False,
    login_username: str = "",
    login_password: str = "",
) -> RequirementMiningRun:
    """同步执行整条双源挖掘流水线（供后台线程或单元测试直接调用）。"""
    c_opts = crawl_opts or {}
    run.status = "running"
    _save_run(run, ["status"])

    try:
        sources = list(ProjectCodeSource.objects.filter(project=project, enabled=True).order_by("id"))
        if not sources and not runtime_url:
            raise ValueError("请至少配置一个代码仓库（本地目录或 GitHub）或填写运行界面地址")

        sources_meta: list[dict[str, Any]] = []
        repo_graphs: list[dict[str, Any]] = []
        git_insights: list[dict[str, Any]] = []
        root_map: dict[str, Path] = {}

        if sources:
            _record_stage(run, f"阶段 1/5：正在同步并校验 {len(sources)} 个代码仓库…", 10)
        for idx, src in enumerate(sources):
            if _is_cancelled(run):
                run.status = "cancelled"
                run.finished_at = timezone.now()
                _save_run(run, ["status", "finished_at"])
                return run
            root, meta = materialize_source(src, force_refresh=force_refresh_repos)
            sources_meta.append(meta)
            if root is None:
                continue
            root_map[src.pk] = root
            root_map[src.role] = root
            root_map.setdefault("fullstack", root)
            _record_stage(
                run,
                f"阶段 1/5：正在用 Tree-sitter 解析 {src.name or src.role}（{src.role}）…",
                15 + int(20 * (idx + 1) / max(1, len(sources))),
            )
            graph = scan_repository(root, role=src.role, source_name=src.name or src.role)
            graph.update(source_id=src.pk, commit=meta.get("commit_sha") or "")
            for row in graph.get("files", []):
                row["source_id"] = src.pk
            repo_graphs.append(graph)
            git_root = Path(meta["git_root"]) if meta.get("git_root") else root
            git_insights.append(extract_git_insights(root, git_root=git_root))

            CodebaseScanResult.objects.create(
                project=project,
                scan_type="route",
                inventory={r["file_path"]: [f"{r['method']} {r['path']}"] for r in graph["backend_routes"][:200]},
                summary=(
                    f"[{src.role}] 多栈静态图谱：{graph['scanned_files']} 文件，"
                    f"{len(graph['backend_routes'])} 后端路由，{len(graph['frontend_calls'])} 前端调用，"
                    f"{len(graph['db_models'])} 数据模型"
                ),
            )

        if sources and not repo_graphs and not runtime_url:
            errs = "; ".join(m.get("error", "") for m in sources_meta if m.get("error"))
            raise ValueError(f"所有配置的代码仓库均不可访问：{errs}")

        runtime_data: dict[str, Any] = {
            "ok": False, "pages_done": 0, "network": [], "transitions": [], "ax": [],
            "runtime_errors": [], "probes": [], "error": "",
        }
        if runtime_url:
            if _is_cancelled(run):
                run.status = "cancelled"
                run.finished_at = timezone.now()
                _save_run(run, ["status", "finished_at"])
                return run
            _record_stage(run, "阶段 2/5：正在用受管 Chromium 采集授权页面…", 42)
            runtime_data = _run_runtime_crawl_inline(
                project,
                runtime_url,
                max_pages=int(c_opts.get("max_pages") or 12),
                max_depth=int(c_opts.get("max_depth", 2)),
                username=login_username,
                password=login_password,
                probe_auth=bool(c_opts.get("probe_auth", False)),
                timeout_seconds=int(c_opts.get("timeout_seconds") or 120),
                cancel_check=lambda: _is_cancelled(run),
            )

        if _is_cancelled(run):
            run.status = "cancelled"
            run.finished_at = timezone.now()
            _save_run(run, ["status", "finished_at"])
            return run

        _record_stage(run, "阶段 3/5：正在执行前后端与运行时交叉映证…", 62)
        cross_report = build_cross_verification(repo_graphs, runtime_data)

        _record_stage(run, "阶段 3/5：正在执行 NetworkX Louvain 功能模块聚类…", 72)
        modules = cluster_modules(repo_graphs, cross_report, runtime_data, git_insights)

        _record_stage(run, "阶段 4/5：正在按业务模块生成标准产品需求并执行接地核验…", 82)
        drafts, mode = synthesize_requirements(
            modules, repo_graphs, root_map, use_llm=False, include_unconfirmed=include_unconfirmed,
        )
        index = build_index(repo_graphs, runtime_data, drafts, cross_report, run.pk)
        index["gaps"].extend(f"数据源 {m.get('source_id')} 无法读取" for m in sources_meta if m.get("error"))
        cross_report["fact_index"] = index
        semantic_stats = None
        if use_semantic_llm is True and not _is_cancelled(run):
            from .semantic_discovery import generate_semantic_candidates
            _record_stage(run, "阶段 4/5：按已授权的脱敏事实生成业务假设并独立质疑…", 85)
            semantic_stats = generate_semantic_candidates(
                drafts, index, enabled=True, allow_fact_transfer=True,
                cancel_check=lambda: _is_cancelled(run),
            )
        review_summary = verify_and_review_drafts(drafts, cross_report, root_map)
        # A model hypothesis cannot become an admitted requirement or an actual
        # business assertion by matching provenance or surviving an AI review.
        for draft in drafts:
            if draft.get("candidate_origin") == "model_hypothesis":
                draft["semantic_kind"] = "technical_lead"
                if draft.get("review_state") != "conflict":
                    draft["review_state"] = "unknown"
                draft["confidence"] = "low"
                draft["intent_status"] = "unconfirmed"

        suggestions = None
        if use_llm and not _is_cancelled(run):
            from .model_suggestions import suggest_next
            _record_stage(run, "阶段 4/5：仅为有证据的候选申请一批复核问题…", 87)
            suggestions = suggest_next(drafts)
        if _is_cancelled(run):
            run.status = "cancelled"
            run.finished_at = timezone.now()
            _save_run(run, ["status", "finished_at"])
            return run

        _record_stage(run, "阶段 5/5：正在组装标准产品 PRD 文档…", 92)
        prd_md = assemble_prd_markdown(
            project.name,
            sources_meta,
            runtime_url,
            repo_graphs,
            cross_report,
            modules,
            drafts,
            review_summary,
            git_insights,
            runtime_data=runtime_data,
            mode=mode,
            include_unconfirmed=include_unconfirmed,
        )

        langs: dict[str, int] = {}
        fws: set[str] = set()
        plats: set[str] = set()
        for g in repo_graphs:
            for k, v in (g.get("languages") or {}).items():
                langs[k] = langs.get(k, 0) + v
            fws.update(g.get("frameworks") or [])
            plats.update(g.get("platforms") or [])

        run.source_snapshot = sources_meta
        run.stack_profile = {
            "languages": dict(sorted(langs.items(), key=lambda x: -x[1])[:12]),
            "frameworks": sorted(fws),
            "platforms": sorted(plats),
            "mode": mode,
        }
        run.stats = {
            "scanned_files": sum(int(g.get("scanned_files") or 0) for g in repo_graphs),
            "backend_routes": sum(len(g.get("backend_routes") or []) for g in repo_graphs),
            "frontend_calls": sum(len(g.get("frontend_calls") or []) for g in repo_graphs),
            "db_models": sum(len(g.get("db_models") or []) for g in repo_graphs),
            "tests": sum(len(g.get("tests") or []) for g in repo_graphs),
            "facts_count": len(index["facts"]), "unlinked_count": index["unlinked"],
            "runtime_pages": runtime_data.get("pages_done", 0),
            "blocked_requests": runtime_data.get("blocked", 0),
            "runtime_network": len(runtime_data.get("network") or []),
            "runtime_transitions": len(runtime_data.get("transitions") or []),
            "runtime_errors": len(runtime_data.get("runtime_errors") or []),
            "runtime_note": runtime_data.get("error") or "",
            "modules_count": len(modules),
            "draft_requirements_count": len(drafts),
            "review_issues_count": review_summary.get("total_issues", 0),
            "alignment_rate": (cross_report.get("summary") or {}).get("alignment_rate", 0.0),
            "prd_chars": len(prd_md),
        }
        if suggestions:
            run.stats["suggestions"] = suggestions
        if semantic_stats is not None:
            run.stats["semantic_discovery"] = semantic_stats
        # The fact index is the canonical service record. Do not serialize it
        # again in every implementation (large projects otherwise duplicate
        # the full chain into every API response).
        for endpoint in cross_report.get("endpoints", []):
            for impl in endpoint.get("implementations", []):
                if "service_facts" in impl:
                    impl["service_fact_count"] = len(impl.pop("service_facts"))
                if "service_gaps" in impl:
                    impl["service_gap_count"] = len(impl.pop("service_gaps"))
        run.cross_verify_report = cross_report
        run.module_tree = [
            {
                "module": m["module"],
                "file_count": m["file_count"],
                "endpoint_count": m["endpoint_count"],
                "table_count": m["table_count"],
                "ui_labels": m.get("ui_labels") or [],
            }
            for m in modules
        ]
        run.draft_requirements = drafts
        run.review_summary = review_summary
        run.prd_markdown = prd_md
        run.status = "done"
        run.stage = "挖掘完成，可预览交叉映证矩阵、下载 PRD 或一键幂等入库"
        run.progress = 100
        run.finished_at = timezone.now()
        _save_run(run)
        return run
    except Exception as exc:
        run.status = "error"
        run.error = str(exc)[:600]
        run.stage = f"挖掘失败：{str(exc)[:120]}"
        run.finished_at = timezone.now()
        _save_run(run, ["status", "error", "stage", "finished_at"])
        return run


def start_mining_run_async(
    project,
    *,
    user=None,
    runtime_url: str = "",
    crawl_opts: dict[str, Any] | None = None,
    use_llm: bool = False,
    use_semantic_llm: bool = False,
    include_unconfirmed: bool = False,
    force_refresh_repos: bool = False,
    login_username: str = "",
    login_password: str = "",
) -> RequirementMiningRun:
    """创建挖掘任务并在后台线程执行（密码绝不落库）。"""
    safe_opts = {
        "runtime_url": (runtime_url or "").strip(),
        "use_llm": bool(use_llm),
        # Separate, per-run authorization: old question-only opt-in is not consent.
        "use_semantic_llm": use_semantic_llm is True,
        "include_unconfirmed": bool(include_unconfirmed),
        "force_refresh_repos": bool(force_refresh_repos),
        "max_pages": int((crawl_opts or {}).get("max_pages") or 12),
        "max_depth": int((crawl_opts or {}).get("max_depth", 2)),
        "probe_auth": bool((crawl_opts or {}).get("probe_auth", False)),
        "timeout_seconds": int((crawl_opts or {}).get("timeout_seconds") or 120),
        "has_login": bool(login_username),
    }
    run = RequirementMiningRun.objects.create(
        project=project,
        status="pending",
        stage="任务已创建，准备启动…",
        progress=2,
        options=safe_opts,
        created_by=user,
    )

    def _worker() -> None:
        close_old_connections()
        try:
            fresh = RequirementMiningRun.objects.get(id=run.id)
            execute_mining_pipeline(
                fresh.project,
                fresh,
                runtime_url=safe_opts["runtime_url"],
                crawl_opts=safe_opts,
                use_llm=safe_opts["use_llm"],
                use_semantic_llm=safe_opts["use_semantic_llm"],
                include_unconfirmed=safe_opts["include_unconfirmed"],
                force_refresh_repos=safe_opts["force_refresh_repos"],
                login_username=login_username,
                login_password=login_password,
            )
        finally:
            connection.close()

    threading.Thread(target=_worker, daemon=True).start()
    return run


@transaction.atomic
def apply_mining_run(
    run: RequirementMiningRun,
    *,
    user=None,
    selected_origin_keys: list[str] | None = None,
    only_confirmed: bool = False,
    archive_previous: bool = False,
) -> dict[str, Any]:
    """将一次挖掘产出的需求、证据、复核问题、澄清卡片与 PRD 文档幂等写入平台业务表。

    不变量：
    - 写入/匹配到的真实 Requirement.code 会通过 apply_code_map_to_prd 从原始草稿回填至 RequirementDocument，保留完整快照用于下一批；
    - 重复执行 N 次不会堆积重复需求或文档，也不会覆盖人工编辑过的 v2+ 需求；
    - 挖掘任务无权改变历史记录的启用状态，旧版批量归档参数必须显式拒绝。
    """

    if archive_previous:
        return {"ok": False, "error": "已停用批量归档。请在单条需求详情中提供依据并确认。"}
    run = RequirementMiningRun.objects.select_for_update().get(pk=run.pk)
    Project.objects.select_for_update().get(pk=run.project_id)
    if run.status != "done":
        return {"ok": False, "error": f"任务当前状态为 {run.status}，仅已完成任务可入库"}

    project = run.project
    all_drafts = list(run.draft_requirements or [])
    model_hypotheses = {d.get("origin_key") for d in all_drafts
                        if d.get("candidate_origin") == "model_hypothesis"}
    if isinstance(selected_origin_keys, list) and any(
        isinstance(key, str) and key in model_hypotheses for key in selected_origin_keys
    ):
        return {"ok": False, "error": "模型业务假设只能复核，不能直接入库。请核对真实业务预期及证据后手动创建需求。"}
    drafts = [d for d in all_drafts if d.get("candidate_origin") != "model_hypothesis"]
    if only_confirmed:
        drafts = [d for d in drafts if d.get("cross_status") in VERIFIED_STATUSES
                  and d.get("review_state", "inference") == "inference"]
    # No implicit promotion of technical leads to active requirements. Old snapshots
    # lack semantic_kind; preserve their previous API behaviour without rewriting them.
    deferred_technical = 0
    if selected_origin_keys is None:
        eligible = [d for d in drafts if d.get("semantic_kind") != "technical_lead"]
        deferred_technical = len(drafts) - len(eligible)
        drafts = eligible
    if selected_origin_keys is not None:
        if (not isinstance(selected_origin_keys, list) or not selected_origin_keys
                or not all(isinstance(key, str) and key for key in selected_origin_keys)
                or not set(selected_origin_keys).issubset({d.get("origin_key") for d in all_drafts})):
            return {"ok": False, "error": "选择为空或不属于当前挖掘任务，请重新选择"}
        allow = set(selected_origin_keys)
        drafts = [d for d in drafts if d.get("origin_key") in allow]


    if not drafts:
        if deferred_technical:
            return {"ok": False, "error": "本次只有技术线索，不会自动入库。请在预览中复核并明确选择需要保存的条目。",
                    "deferred_technical_count": deferred_technical}
        return {"ok": False, "error": "该任务无可入库需求"}

    created: list[dict[str, Any]] = []
    updated: list[dict[str, Any]] = []
    skipped_manual: list[dict[str, Any]] = []
    skipped_unchanged: list[dict[str, Any]] = []
    questions = []
    known_questions = set(RequirementClarification.objects.filter(requirement__project=project).values_list("requirement_id","question"))
    pending_issues = []

    skipped_archived = []
    existing = list(Requirement.objects.select_for_update().filter(project=project))
    old_ids = {r.pk for r in existing}
    incoming = {d.get("origin_key") for d in drafts}
    previous_keys = [r.origin_key for r in existing if r.origin_key in incoming]
    if len(previous_keys) != len(set(previous_keys)):
        return {"ok": False, "error": "历史需求包含重复来源，需人工核对归属"}
    existing_by_key = {r.origin_key: r for r in existing if r.origin_key}
    unkeyed = {(r.module, r.title): r for r in existing if not r.origin_key}
    used_codes = {r.code for r in existing}
    next_number = len(used_codes) + 1
    all_keys = {d.get("origin_key") for d in all_drafts}
    if not all(all_keys) or len(all_keys) != len(all_drafts):
        return {"ok": False, "error": "候选标识缺失或重复，无法安全入库，请重新挖掘"}
    previous = (run.stats or {}).get("code_map", {})
    code_map = {k:v for k,v in previous.items() if k in all_keys and k in existing_by_key
                and existing_by_key[k].status == "active" and existing_by_key[k].code == v}
    new_evidence = []
    req_by_origin: dict[str, Requirement] = {}
    applied_req_ids: set[int] = set()
    for d in drafts:
        okey = str(d.get("origin_key") or "")
        module = normalize_module(d.get("module"))
        title = str(d.get("title") or "").strip()[:300]
        content = str(d.get("content") or title).strip()
        ac = str(d.get("acceptance_criteria") or "").strip()
        conf = d.get("confidence") if d.get("confidence") in ("high", "medium", "low") else "medium"
        if not title:
            continue

        req = existing_by_key.get(okey)
        if not req and (module, title) in unkeyed:
            # A title alone cannot establish identity or authorize a version upgrade.
            old = unkeyed[module, title]
            skipped_manual.append({"code": old.code, "title": old.title})
            continue

        if req is not None:
            if req.status != "active":
                skipped_archived.append(req.code)
                continue
            latest_ver = req.versions.filter(version_no=req.current_version).first()
            if not latest_ver or latest_ver.source != "mined":
                skipped_manual.append({"code": req.code, "title": req.title})
                code_map.pop(okey, None)
                continue
            if latest_ver.content == content and latest_ver.acceptance_criteria == ac:
                skipped_unchanged.append({"code": req.code, "title": req.title})
                ver = latest_ver
            elif latest_ver.created_at > run.created_at:
                skipped_manual.append({"code": req.code, "title": req.title})
                code_map.pop(okey, None)
                continue
            else:
                new_no = req.current_version + 1
                ver = RequirementVersion.objects.create(
                    requirement=req,
                    version_no=new_no,
                    content=content,
                    acceptance_criteria=ac,
                    change_note=f"由双源挖掘任务 #{run.id} 增量更新",
                    source="mined",
                    created_by=user,
                )
                req.current_version = new_no
                req.confidence = conf
                req.title, req.module = title, module
                req.save(update_fields=["current_version", "confidence", "title", "module", "updated_at"])
                from apps.traceability.services import on_requirement_upgraded
                on_requirement_upgraded(req, new_no)
                updated.append({"id": req.id, "code": req.code, "title": req.title, "module": req.module})
        else:
            while f"REQ-{next_number:03d}" in used_codes:
                next_number += 1
            code = f"REQ-{next_number:03d}"
            next_number += 1
            req = Requirement.objects.create(
                project=project,
                code=code,
                title=title,
                module=module,
                origin_key=okey,
                confidence=conf,
                owner=user,
                current_version=1,
                status="active",
            )
            ver = RequirementVersion.objects.create(
                requirement=req,
                version_no=1,
                content=content,
                acceptance_criteria=ac,
                change_note=f"由双源需求挖掘任务 #{run.id} 生成",
                source="mined",
                created_by=user,
            )
            existing_by_key[okey] = req
            created.append({"id": req.id, "code": req.code, "title": req.title, "module": req.module})

        req_by_origin[okey] = req
        if okey:
            code_map[okey] = req.code
        applied_req_ids.add(req.id)
        fields = ("source_type","repo_role","source_ref","file_path","line_number","snippet","content_hash")
        seen = set(ver.evidences.values_list(*fields)) if req.pk in old_ids else set()
        for ev in d.get("evidences") or []:
            item = RequirementEvidence(
                requirement_version=ver,
                source_type=ev.get("source_type") or "code_ast",
                repo_role=str(ev.get("repo_role") or "")[:20],
                source_ref=str(ev.get("source_ref") or ev.get("file_path") or "")[:500],
                file_path=str(ev.get("file_path") or "")[:500],
                line_number=ev.get("line_number"),
                snippet=str(ev.get("snippet") or "")[:1000],
                confidence=ev.get("confidence") if ev.get("confidence") in ("high", "medium", "low") else conf,
                content_hash=str(ev.get("content_hash") or "")[:64],
            )
            identity = tuple(getattr(item,field) for field in fields)
            if identity not in seen:
                seen.add(identity)
                new_evidence.append(item)
        for q in d.get("open_questions") or []:
            q_text = str(q).strip()[:500]
            if q_text and (req.pk, q_text) not in known_questions:
                known_questions.add((req.pk, q_text))
                questions.append(RequirementClarification(requirement=req, question=q_text, status="pending", asked_by=user))
    if new_evidence:
        RequirementEvidence.objects.bulk_create(new_evidence)
    if questions:
        RequirementClarification.objects.bulk_create(questions)

    if not applied_req_ids and skipped_manual:
        return {"ok": True, "run_id":run.id, "created_count":0, "updated_count":0,
                "skipped_manual_count":len(skipped_manual), "skipped_unchanged_count":0,
                "deferred_technical_count":deferred_technical,
                "archived_count":0, "skipped_archived_count":len(skipped_archived),
                "synced_req_count":len(code_map), "code_map":code_map, "evidence_added":0, "created":[]}
    if not applied_req_ids:
        return {"ok": False, "error": "所选需求均已归档或无有效标题，本次未写入"}
    filtered_subset = len(code_map) < len(all_drafts)

    # Replaying the same version must respect an earlier human resolution.
    updated_ids = {item["id"] for item in updated}
    known_issues = {
        (pk, category, description)
        for pk, category, description, status in RequirementReviewIssue.objects.filter(
            requirement_id__in=applied_req_ids).values_list("requirement_id", "category", "description", "status")
        if status == "open" or pk not in updated_ids
    }
    for iss in ((run.review_summary or {}).get("issues") or []):
        ok_key = iss.get("origin_key") or ""
        target_req = req_by_origin.get(ok_key)
        if not target_req:
            continue
        desc = str(iss.get("description") or "")[:500]
        cat = iss.get("category") if iss.get("category") in {c[0] for c in RequirementReviewIssue.CATEGORY_CHOICES} else "scenario_gap"
        identity = (target_req.pk, cat, desc)
        if identity not in known_issues:
            known_issues.add(identity)
            pending_issues.append(RequirementReviewIssue(
                requirement=target_req, category=cat, description=desc,
                code_location="、".join(iss.get("fact_ids") or [])[:500],
                fix_suggestion="请核对来源及可观察结果，再确认验收条件",
            ))
    if pending_issues:
        RequirementReviewIssue.objects.bulk_create(pending_issues)

    sync_label = f"本任务累计关联 {len(code_map)} 条启用需求，未改变历史需求状态"
    synced_prd = apply_code_map_to_prd(
        run.prd_markdown or "",
        all_drafts,
        code_map,
        keep_origin_keys=set(code_map.keys()) if filtered_subset else None,
        sync_label=sync_label,
    )
    run_updates: list[str] = []

    new_stats = dict(run.stats or {})
    new_stats["code_map"] = code_map
    new_stats["synced_req_count"] = len(code_map)
    new_stats["synced_prd_chars"] = len(synced_prd or "")
    if new_stats != (run.stats or {}):
        run.stats = new_stats
        run_updates.append("stats")

    doc = run.prd_document
    if not doc and (synced_prd or run.prd_markdown):
        doc_count = RequirementDocument.objects.filter(project=project).count() + 1
        doc = RequirementDocument.objects.create(
            project=project,
            title=f"{project.name} · 双源逆向 PRD（挖掘 #{run.id}）"[:300],
            content=synced_prd or run.prd_markdown,
            file_ref=f"mining:{run.id}",
            version_label=f"v{doc_count}-mined",
        )
        run.prd_document = doc
        run_updates.append("prd_document")
    elif doc and synced_prd and doc.content != synced_prd:
        doc.content = synced_prd
        doc.save(update_fields=["content", "updated_at"])

    if run_updates:
        run.save(update_fields=[*run_updates, "updated_at"])

    return {
        "ok": True,
        "run_id": run.id,
        "created_count": len(created),
        "deferred_technical_count": deferred_technical,
        "updated_count": len(updated),
        "skipped_manual_count": len(skipped_manual),
        "skipped_unchanged_count": len(skipped_unchanged),
        "archived_count": 0,
        "skipped_archived_count": len(skipped_archived),
        "synced_req_count": len(code_map),
        "evidence_added": len(new_evidence),
        "code_map": code_map,
        "clarifications_created": len(questions),
        "review_issues_created": len(pending_issues),
        "document_id": doc.id if doc else None,
        "document_version": doc.version_label if doc else "",
        "created": created[:50],
    }
