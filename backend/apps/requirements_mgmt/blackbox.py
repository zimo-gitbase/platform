"""纯黑盒站点逆向发掘需求服务。

适用场景：没有被测源码仓库（仅提供运行中的站点 URL 或 OpenAPI），
基于平台已采集的元素库（PageObject / UiElement）与已发现接口（DiscoveredApi），
自动按功能模块聚合提炼结构化需求、验收标准与黑盒证据链。

规则：
- 支持 dry_run 预览（不落库）；
- 支持 use_llm 可选深化（LLM 未配置或失败时自动回退规则提炼，不抛错）；
- 证据链明确标注 blackbox:page:<id> / blackbox:api:<id> 且 confidence='medium'，与源码证据区分；
- 幂等去重：同项目 + 同模块 + 同标题重复执行不会堆积重复需求；
- 无任何页面与接口资产时返回 ok=False 并给出明确引导，不编造空需求。
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any
from urllib.parse import urlparse

from django.db import transaction

from apps.core.module_views import normalize_module

NOISE_LABELS = {
    "button", "btn", "a", "div", "span", "input", "link", "icon",
    "元素", "按钮", "首页", "home", "index", "main", "ok", "cancel", "关闭", "取消",
}
SKIP_API_PATHS = {"/__health", "/health", "/healthz", "/api/health", "/api/health/", "/api/metrics", "/api/metrics/"}
API_PREFIX_RE = re.compile(r"^/(?:api/)?(?:v\d+/)?", re.IGNORECASE)


def _clean_segment(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())[:60]


def infer_page_module(page) -> str:
    """从页面面包屑名（如 `墨栈 › AI 引擎`）或 URL hash/path 推断功能模块。"""
    raw_name = str(getattr(page, "name", "") or "")
    parts = [_clean_segment(p) for p in re.split(r"[›>/|]+", raw_name) if _clean_segment(p)]
    # 去掉最顶层应用标题（通常所有页面都以站点名开头）
    candidates = parts[1:] if len(parts) >= 2 else parts
    for seg in candidates:
        if seg.lower() not in NOISE_LABELS and not seg.isdigit():
            return normalize_module(seg)

    url = str(getattr(page, "url_template", "") or "")
    parsed = urlparse(url)
    if parsed.fragment:
        frag = parsed.fragment.strip("/").split("?")[0].split("/")[0]
        if frag and frag.lower() not in NOISE_LABELS and not frag.isdigit():
            return normalize_module(frag)

    path_parts = [p for p in parsed.path.split("/") if p and p.lower() not in ("api", "app", "web", "index.html")]
    for seg in path_parts:
        if seg.lower() not in NOISE_LABELS and not seg.isdigit() and not re.match(r"^v\d+$", seg, re.I):
            return normalize_module(seg)

    return "首页概览"


def infer_api_module(api_obj) -> str | None:
    """从 DiscoveredApi.path 推断业务模块；健康检查等基础探针返回 None 跳过。"""
    path = str(getattr(api_obj, "path", "") or "").strip()
    if not path or path.lower() in SKIP_API_PATHS:
        return None
    stripped = API_PREFIX_RE.sub("", path).strip("/")
    if not stripped:
        return "基础接口"
    first = stripped.split("/")[0].strip("{}")
    if not first or first.startswith(":") or first.startswith("__"):
        return None if first.startswith("__") else "基础接口"
    return normalize_module(first)


def _collect_groups(project, sources: list[str]) -> tuple[dict[str, dict[str, Any]], int, int]:
    from apps.elements.models import PageObject
    from apps.projects.models import DiscoveredApi

    groups: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"pages": [], "apis": [], "actions": [], "action_set": set(), "urls": []}
    )
    total_pages = 0
    total_apis = 0

    if "pages" in sources:
        pages = list(
            PageObject.objects.filter(project=project).prefetch_related("elements").order_by("id")[:200]
        )
        total_pages = len(pages)
        for pg in pages:
            mod = infer_page_module(pg) or "首页概览"
            g = groups[mod]
            g["pages"].append(pg)
            if pg.url_template and pg.url_template not in g["urls"]:
                g["urls"].append(pg.url_template)
            for el in pg.elements.all():
                label = _clean_segment(el.semantic or el.name)
                if not label or len(label) < 2 or label.lower() in NOISE_LABELS:
                    continue
                if label not in g["action_set"] and len(g["actions"]) < 16:
                    g["action_set"].add(label)
                    g["actions"].append(label)

    if "apis" in sources:
        apis = list(DiscoveredApi.objects.filter(project=project).order_by("path", "method")[:300])
        total_apis = len(apis)
        for api_obj in apis:
            mod = infer_api_module(api_obj)
            if not mod:
                continue
            g = groups[mod]
            g["apis"].append(api_obj)

    return dict(groups), total_pages, total_apis


def _build_rule_draft(module: str, bucket: dict[str, Any]) -> dict[str, Any]:
    pages = bucket["pages"]
    apis = bucket["apis"]
    actions = bucket["actions"]
    urls = bucket["urls"][:6]

    has_ui = bool(pages)
    has_api = bool(apis)
    kind_desc = "页面与接口" if (has_ui and has_api) else ("页面交互" if has_ui else "接口能力")
    title = f"{module}模块{kind_desc}功能需求"

    lines = [
        f"本需求由平台基于黑盒采集资产自动逆向提炼（模块：{module}，含 {len(pages)} 个页面视图、{len(apis)} 个接口）。",
    ]
    if urls:
        lines.append("\n### 入口视图")
        for u in urls:
            lines.append(f"- {u}")
    if actions:
        lines.append("\n### 识别到的关键交互能力")
        lines.append("、".join(actions[:12]))
    if apis:
        lines.append("\n### 识别到的后端接口")
        for a in apis[:12]:
            summary = f" — {a.summary}" if a.summary else ""
            lines.append(f"- `{a.method.upper()} {a.path}`{summary}")

    lines.append("\n### 待人工确认项（黑盒边界）")
    lines.append("- 黑盒采集无法直接观测服务端内部权限规则、数据一致性约束与隐藏异常分支，建议人工评审补充。")

    ac_lines = []
    if has_ui:
        sample_actions = "、".join(actions[:5]) if actions else "主要交互控件"
        ac_lines.append(f"- WHEN 用户进入「{module}」视图 THEN 页面应完整渲染且无未捕获 JS 异常/5xx 错误，关键控件（{sample_actions}）可正常交互。")
    if has_api:
        sample_apis = "、".join(f"{a.method.upper()} {a.path}" for a in apis[:4])
        ac_lines.append(f"- WHEN 调用接口（{sample_apis}）且参数合法 THEN 应返回符合预期的成功状态码与结构化响应；参数缺失/非法时应返回明确错误且不出现 500。")
    ac_lines.append("- IF 未登录或无权限访问受保护资源 THEN 系统应正确拦截并返回 401/403 或跳转登录页。")

    evidences = []
    for pg in pages[:5]:
        evidences.append({
            "file_path": f"blackbox:page:{pg.id}",
            "line_number": None,
            "snippet": f"{pg.name or pg.title or pg.url_template} ({pg.url_template})"[:500],
            "confidence": "medium",
        })
    for a in apis[:5]:
        evidences.append({
            "file_path": f"blackbox:api:{a.id}",
            "line_number": None,
            "snippet": f"{a.method.upper()} {a.path} {a.summary or ''}".strip()[:500],
            "confidence": "medium",
        })

    return {
        "module": module,
        "title": title[:300],
        "content": "\n".join(lines),
        "acceptance_criteria": "\n".join(ac_lines),
        "page_count": len(pages),
        "api_count": len(apis),
        "action_count": len(actions),
        "evidences": evidences,
    }


def _maybe_polish_with_llm(drafts: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    from apps.core import llm
    if not llm.configured() or not drafts:
        return drafts, "rule"
    summary_payload = [
        {
            "module": d["module"],
            "page_count": d["page_count"],
            "api_count": d["api_count"],
            "outline": d["content"][:800],
        }
        for d in drafts[:20]
    ]
    import json
    result = llm.chat_json(
        "你是资深测试架构师。以下是从无源码站点黑盒采集到的功能模块摘要。"
        "请为每个模块提炼简洁专业的中文需求标题、业务需求说明（至少100字，区分已观测事实与待确认项）"
        "及 EARS 句式可测试验收标准（至少30字）。严禁编造摘要中不存在的接口或页面。"
        "只输出 JSON 数组，每项包含 module, title, content, acceptance_criteria。",
        json.dumps(summary_payload, ensure_ascii=False),
    )
    if not isinstance(result, list) or not result:
        return drafts, "rule"
    by_mod = {d["module"]: d for d in drafts}
    for item in result:
        if not isinstance(item, dict):
            continue
        mod = normalize_module(item.get("module"))
        if mod in by_mod:
            target = by_mod[mod]
            if item.get("title"):
                target["title"] = str(item["title"]).strip()[:300]
            if item.get("content") and len(str(item["content"]).strip()) >= 60:
                target["content"] = str(item["content"]).strip()
            if item.get("acceptance_criteria") and len(str(item["acceptance_criteria"]).strip()) >= 20:
                target["acceptance_criteria"] = str(item["acceptance_criteria"]).strip()
    return drafts, "llm"


def discover_blackbox_requirements(
    project,
    *,
    user=None,
    sources: list[str] | None = None,
    use_llm: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """从已采集页面与接口黑盒逆向提炼模块化需求。"""
    from apps.requirements_mgmt.models import Requirement, RequirementDocument, RequirementEvidence, RequirementVersion
    from apps.requirements_mgmt.services import _next_code

    valid_sources = [s for s in (sources or ["pages", "apis"]) if s in ("pages", "apis")]
    if not valid_sources:
        valid_sources = ["pages", "apis"]

    groups, total_pages, total_apis = _collect_groups(project, valid_sources)
    if not groups:
        return {
            "ok": False,
            "error": "当前项目暂无可用于黑盒发掘的页面元素或接口资产。请先在「元素库」抓取站点或「接口发现」导入接口。",
            "total_pages": total_pages,
            "total_apis": total_apis,
        }

    drafts = [_build_rule_draft(mod, groups[mod]) for mod in sorted(groups.keys(), key=lambda x: x)]
    mode = "rule"
    if use_llm and not dry_run:
        drafts, mode = _maybe_polish_with_llm(drafts)

    existing_keys = set(
        Requirement.objects.filter(project=project).values_list("module", "title")
    )
    for d in drafts:
        d["exists"] = (d["module"], d["title"]) in existing_keys

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "mode": mode,
            "total_pages": total_pages,
            "total_apis": total_apis,
            "modules_count": len(drafts),
            "preview": [
                {
                    "module": d["module"],
                    "title": d["title"],
                    "page_count": d["page_count"],
                    "api_count": d["api_count"],
                    "action_count": d["action_count"],
                    "evidence_count": len(d["evidences"]),
                    "exists": d["exists"],
                }
                for d in drafts
            ],
        }

    created: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    md_sections = [f"# {project.name} 黑盒逆向需求规格书\n\n来源：已采集页面 {total_pages} 个、发现接口 {total_apis} 个。\n"]

    with transaction.atomic():
        for d in drafts:
            md_sections.append(f"## {d['module']}\n\n### {d['title']}\n\n{d['content']}\n\n**验收标准**\n{d['acceptance_criteria']}\n")
            if d["exists"]:
                skipped.append({"module": d["module"], "title": d["title"]})
                continue
            code = _next_code(project)
            req = Requirement.objects.create(
                project=project,
                code=code,
                title=d["title"],
                module=d["module"],
                owner=user,
                current_version=1,
                status="active",
            )
            version = RequirementVersion.objects.create(
                requirement=req,
                version_no=1,
                content=d["content"],
                acceptance_criteria=d["acceptance_criteria"],
                change_note="由平台黑盒站点逆向发掘生成",
                source="import",
                created_by=user,
            )
            for ev in d["evidences"]:
                RequirementEvidence.objects.create(
                    requirement_version=version,
                    file_path=ev["file_path"][:500],
                    line_number=ev.get("line_number"),
                    snippet=ev.get("snippet", "")[:1000],
                    confidence=ev.get("confidence", "medium"),
                )
            created.append({
                "id": req.id,
                "code": req.code,
                "module": req.module,
                "title": req.title,
                "evidence_count": len(d["evidences"]),
            })

        doc = None
        if created:
            doc = RequirementDocument.objects.create(
                project=project,
                title=f"{project.name} · 黑盒逆向需求规格书",
                content="\n".join(md_sections),
                version_label="v1-blackbox",
            )

    return {
        "ok": True,
        "dry_run": False,
        "mode": mode,
        "total_pages": total_pages,
        "total_apis": total_apis,
        "created_count": len(created),
        "skipped_count": len(skipped),
        "created": created,
        "skipped": skipped,
        "document_id": doc.id if doc else None,
    }
