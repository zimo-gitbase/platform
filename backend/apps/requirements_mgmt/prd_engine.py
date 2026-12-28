"""从本次采集的证据生成候选需求，保留推断边界和独立复核问题。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import requests

from apps.core.module_views import normalize_module
from .behavior_semantics import SourceReader, condition_checks, endpoint_behavior, field_names, handler_scopes
from .conditions import describe
from .proposition_review import review_claims

VERIFIED_STATUSES = {"verified_triple", "verified_fe_be", "verified_be_runtime", "verified_fe_runtime"}

SOURCE_LABELS = {
    "verified_triple": "前端、后端与运行记录", "verified_fe_be": "静态来源匹配",
    "verified_be_runtime": "后端与运行记录", "verified_fe_runtime": "前端与运行记录",
    "frontend_only": "仅前端", "backend_only": "仅后端", "runtime_only": "仅运行记录",
    "schema_only": "仅数据结构", "conflict": "存在差异", "incomplete": "证据不足",
}


def _safe_hash_file_line(root_map: dict[str, Path], repo_role: str, file_path: str, line_number: int | None) -> str:
    if not file_path:
        return ""
    base = root_map.get(repo_role)
    if base is None and isinstance(repo_role, str) and repo_role in {"frontend", "backend", "fullstack"}:
        roots = set(root_map.values())
        base = next(iter(roots)) if len(roots) == 1 else None
    if not base:
        return ""
    target = (base / file_path).resolve()
    try:
        target.relative_to(base.resolve())
        if not target.exists() or not target.is_file():
            return ""
        text = target.read_text(encoding="utf-8", errors="replace")
        if line_number and 1 <= int(line_number) <= len(text.splitlines()):
            payload = text.splitlines()[int(line_number) - 1].strip()
        else:
            payload = text[:4000]
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
    except Exception:
        return ""


def _llm_chat_json(system: str, user: str, *, use_strong: bool = False, timeout: int = 90) -> dict | list | None:
    """统一 LLM 调用：优先平台全局 .llm_config.json，其次 MAGPIE_* 环境变量（含模型自动发现）；健壮提取 JSON。"""
    api_base = ""
    api_key = ""
    model = ""
    try:
        from apps.core.llm_config import get_global_llm_config
        cfg = get_global_llm_config()
        if cfg.get("api_base") and cfg.get("api_key"):
            api_base = str(cfg["api_base"]).rstrip("/")
            api_key = str(cfg["api_key"])
            model = str((cfg.get("strong_model") if use_strong and cfg.get("strong_model") else cfg.get("model")) or "")
    except Exception:
        pass
    if not (api_base and api_key):
        api_base = os.environ.get("MAGPIE_API_BASE", "").rstrip("/")
        api_key = os.environ.get("MAGPIE_API_KEY", "")
        model = os.environ.get("MAGPIE_MODEL", "")
    if not model and api_base and api_key:
        try:
            from apps.core import llm as core_llm
            model = str(core_llm.resolve_model() or "")
        except Exception:
            model = ""
    if not (api_base and api_key and model):
        return None
    try:
        resp = requests.post(
            f"{api_base}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.2,
                "max_tokens": 1800,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=timeout, allow_redirects=False,
        )
        resp.raise_for_status()
        content = (((resp.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        if not content:
            return None
        if content.startswith("```"):
            content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.I | re.S).strip()
        try:
            return json.loads(content)
        except ValueError:
            # 容忍模型在 JSON 外附带少量说明文字
            m = re.search(r"(\[.*\]|\{.*\})", content, flags=re.S)
            if m:
                return json.loads(m.group(1))
            return None
    except Exception:
        return None


def _origin_key(module: str, kind: str, target: str) -> str:
    raw = f"{module}|{kind}|{target}".lower()
    return f"mine:{kind}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


def _endpoint_slug(path: str) -> str:
    if path.startswith("/rest/v1/"):
        return path[len("/rest/v1/"):].split("/")[0].lower()
    if path.startswith("tauri://"):
        return path[len("tauri://"):].lower()
    clean = re.sub(r"^/(?:api/)?(?:v\d+/)?", "", path).strip("/")
    return clean.split("/")[0].lower() if clean else path.strip("/").lower()


_TECH_NOTE_NOISE = re.compile(
    r"(Vercel\s*Node\s*运行时|Cloudflare\s*(?:Pages|Workers)|标准\s*Request|Node\s*请求|lib/[\w.-]+|functions/api/[\w.-]+|api/[\w.-]+|/api/[\w/\-{}]+|与\s*[\w/.-]+\s*保持一致|适配器|适配层|base64)",
    re.I,
)


def _clean_business_note(raw: str) -> str:
    """剔除源码注释里的运行时/路径/适配层/伪代码片段，保留纯业务语义说明。"""
    parts = []
    for seg in re.split(r"[；;\n]+", str(raw or "")):
        s = seg.strip()
        if not s:
            continue
        if _TECH_NOTE_NOISE.search(s) or s.startswith(">") or "{" in s or "}" in s or "=>" in s:
            continue
        s = re.sub(r"（[^）]*(?:Vercel|Cloudflare|Node|Workers|Pages)[^）]*）", "", s, flags=re.I).strip()
        s = re.sub(r"\s*[（(]?(?:POST|GET|PUT|DELETE|PATCH|HEAD)\s+/\S+[)）]?", "", s, flags=re.I).strip()
        s = re.sub(r"\s*[:：]\s*(?:POST|GET|PUT|DELETE|PATCH)\b.*$", "", s, flags=re.I).strip()
        s = s.rstrip("。.!！")
        if len(s) >= 2 and s not in parts:
            parts.append(s)
    return "；".join(parts)


def _build_evidences_for_ep(ep: dict[str, Any], root_map: dict[str, Path]) -> list[dict[str, Any]]:
    path = ep["path"]
    status = ep.get("status", "backend_only")
    methods = sorted(set((ep.get("be_methods") or []) + (ep.get("fe_methods") or []) + (ep.get("rt_methods") or [])) - {"ANY"}) or ["HTTP"]
    evidences: list[dict[str, Any]] = []
    for impl in (ep.get("implementations") or []):
        fp = impl.get("file_path", "")
        ln = impl.get("line_number")
        evidences.append({
            "source_type": "doc_config" if fp.lower().endswith(".sql") else "code_ast",
            "source_id": impl.get("source_id"),
            "repo_role": impl.get("repo_role") or "backend",
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(impl.get("snippet") or f"{impl.get('method')} {path}")[:400],
            "confidence": "high" if status == "verified_triple" else "medium",
            "content_hash": _safe_hash_file_line(root_map, impl.get("source_id") or impl.get("repo_role") or "backend", fp, ln),
        })
        declaration = impl.get("route_declaration")
        if declaration:
            dfp, dln = declaration["file_path"], declaration["line_number"]
            evidences.append({
                "source_type": "code_ast", "source_id": impl.get("source_id"),
                "repo_role": impl.get("repo_role") or "backend",
                "source_ref": f"{dfp}:{dln}", "file_path": dfp, "line_number": dln,
                "snippet": str(declaration.get("snippet") or "")[:400], "confidence": "medium",
                "content_hash": _safe_hash_file_line(root_map, impl.get("source_id") or impl.get("repo_role") or "backend", dfp, dln),
            })
    for cs in (ep.get("call_sites") or []):
        fp = cs.get("file_path", "")
        ln = cs.get("line_number")
        evidences.append({
            "source_type": "code_ast",
            "source_id": cs.get("source_id"),
            "repo_role": cs.get("repo_role") or "frontend",
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(cs.get("snippet") or f"FE {cs.get('method')} {path}")[:400],
            "confidence": "high" if status == "verified_triple" else "medium",
            "content_hash": _safe_hash_file_line(root_map, cs.get("source_id") or cs.get("repo_role") or "frontend", fp, ln),
        })
    if ep.get("rt_statuses"):
        evidences.append({
            "source_type": "runtime_api",
            "repo_role": "runtime",
            "source_ref": f"runtime:{methods[0]} {path}",
            "file_path": f"runtime:api:{methods[0]} {path}",
            "line_number": None,
            "snippet": f"实测状态码 {ep['rt_statuses']}；动作 {(ep.get('rt_actions') or [])[:3]}"[:400],
            "confidence": "high" if all(c < 400 for c in ep["rt_statuses"]) else "medium",
            "content_hash": "",
        })
    return evidences


def _format_req_content(user_story: str, flow_desc: str, rules_text: str, ac_list: list[str], open_qs: list[str]) -> tuple[str, str]:
    body_parts = [
        f"**候选行为** {user_story}",
        f"**证据摘要**\n{flow_desc}",
        f"**规则与缺口**\n{rules_text}",
    ]
    if open_qs:
        body_parts.append("需复核的事项:\n" + "\n".join(f"- {q}" for q in open_qs))
    ac_text = "\n".join(f"- {a}" for a in ac_list)
    return "\n\n".join(body_parts), ac_text


def _build_module_feature_requirement(module: str, mod_bucket: dict[str, Any], root_map: dict[str, Path]) -> dict[str, Any]:
    files = mod_bucket.get("files") or []
    sums = [_clean_business_note(s) for s in (mod_bucket.get("summaries") or [])]
    sums = [s for s in sums if s]
    labels = list(dict.fromkeys(str(l) for l in mod_bucket.get("ui_labels") or [] if l))
    summary = "、".join(labels[:8]) or "；".join(sums[:2]) or module
    title = f"界面文案线索 · {module}"
    user_story = f"前端源码中存在与「{module}」相关的界面文案；未证明为可点击的操作。"
    anchors = [{"kind":"ui_label_declaration", "detail":label, "file_path":f["file_path"],
                "source_id":f.get("source_id"), "repo_role":f.get("repo_role") or "frontend"}
               for f in files for label in dict.fromkeys(f.get("ui_labels") or []) if label]
    checks = [f"打开授权页面并定位「{label}」，区分标题、提示与可操作控件；若可操作，再分别记录操作前后的页面与数据。"
              for label in labels] or [f"从「{module}」的关联源文件定位真实页面入口；没有可见控件则保持未证实。"]
    questions = [f"「{module}」中的这些文案何时可见，哪一个对应真实操作或状态反馈？"]
    content, ac_text = _format_req_content(
        user_story, summary, "文案可能是标题、占位符或控件。入口的可达性及实际结果尚未采集。", checks, questions)
    evidences = []
    for f in files:
        fp = f["file_path"]
        evidences.append({
            "source_type": "code_ast",
            "repo_role": f.get("repo_role") or "frontend",
            "source_ref": fp,
            "source_id": f.get("source_id"),
            "file_path": fp,
            "line_number": None,  # scanner labels are file-scoped, not necessarily on line one
            "snippet": str(f.get("summary") or f"模块源码：{fp}")[:350],
            "confidence": "medium",
            "content_hash": _safe_hash_file_line(root_map, f.get("source_id") or f.get("repo_role") or "frontend", fp, None),
        })
    return {
        "origin_key": _origin_key(module, "ui_module", ",".join(sorted(f["file_path"] for f in files[:4]))),
        "module": normalize_module(module),
        "category": "FR",
        "priority": "P1",
        "title": title,
        "user_story": user_story,
        "summary": summary[:160],
        "content": content,
        "acceptance_criteria": ac_text,
        "confidence": "low",
        "cross_status": "frontend_only",
        "semantic_kind": "technical_lead", "intent_status": "unconfirmed", "observations": anchors,
        "non_goals": "",
        "open_questions": questions,
        "evidences": evidences,
        "target_ref": f"module:{module}",
    }


def _build_table_requirement(module: str, tbl: dict[str, Any], root_map: dict[str, Path]) -> dict[str, Any]:
    name = tbl["name"]
    title = f"数据结构 · {name}"
    fields = field_names(f.get("name") for f in tbl.get("fields", []))
    summary = "、".join(fields) or "未解析到字段"
    user_story = f"扫描发现 {name} 的结构声明。"
    questions = ["该结构与哪些操作相关，如何确认字段约束和状态变更？"]
    content, ac_text = _format_req_content(
        user_story, summary, "仅凭数据结构无法确认写入行为。",
        [f"从 {name} 的声明追踪" + ("字段 " + "、".join(fields) if fields else "实际字段") + "的读取和写入位置，找到外部入口后用隔离对象核对；不假定这些字段必须外显。"], questions)
    fp = tbl.get("file_path", "")
    ln = tbl.get("line_number")
    return {
        "origin_key": _origin_key(module, "data", name),
        "module": normalize_module(module),
        "category": "DATA",
        "priority": "P1",
        "title": title,
        "user_story": user_story,
        "summary": summary,
        "content": content,
        "acceptance_criteria": ac_text,
        "confidence": "low",
        "cross_status": "schema_only",
        "semantic_kind": "technical_lead", "intent_status": "unconfirmed",
        "observations": [{"kind":"schema", "detail":name, "fields":fields, "file_path":fp, "line_number":ln}],
        "non_goals": "",
        "open_questions": questions,
        "evidences": [{
            "source_type": "doc_config",
            "repo_role": tbl.get("repo_role", "backend"),
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(tbl.get("snippet") or f"数据表 {name}")[:350],
            "confidence": "low",
            "content_hash": _safe_hash_file_line(root_map, tbl.get("repo_role", "backend"), fp, ln),
        }],
        "target_ref": f"table:{name}",
    }


def _rule_drafts(endpoint, base, roots):
    seen = set()
    for impl in endpoint.get("implementations", []):
        for rule in impl.get("conditions", []):
            label, question, procedure = condition_checks(rule)
            observed = describe(rule)
            method = impl["method"]
            ref = f"{method} {endpoint['path']}"
            key = _origin_key(base["module"], "condition", f"{ref}|{observed}")
            if key in seen:
                continue
            seen.add(key)
            file, line = impl["file_path"], rule["line_number"]
            role = impl["repo_role"]
            anchor = {"source_type":"code_ast", "source_id":impl.get("source_id"), "repo_role":role, "source_ref":f"{file}:{line}",
                      "file_path":file, "line_number":line, "snippet":observed, "confidence":"low",
                      "content_hash":_safe_hash_file_line(roots, impl.get("source_id") or role, file, line)}
            evidences = [anchor]
            end = rule.get("outcome_line")
            if type(end) is int and end > 0 and end != line:
                evidences.append({**anchor, "source_ref":f"{file}:{end}", "line_number":end,
                                  "snippet":"与前述条件相连的返回/抛出语句：" + observed,
                                  "content_hash":_safe_hash_file_line(roots, impl.get("source_id") or role, file, end)})
            # A response wrapper's default/status constructor is a separate source fact.
            for status_anchor in rule.get("status_evidence", []):
                sf, sl = status_anchor.get("file_path"), status_anchor.get("line_number")
                if not sf or type(sl) is not int or sl < 1 or any(
                        e["file_path"] == sf and e["line_number"] == sl for e in evidences):
                    continue
                evidences.append({**anchor, "file_path":sf, "line_number":sl, "source_ref":f"{sf}:{sl}",
                                  "snippet":f"HTTP 返回包装的源码依据：{status_anchor.get('kind', '')}",
                                  "content_hash":_safe_hash_file_line(roots, impl.get("source_id") or role, sf, sl)})
            if method == "ANY":
                procedure = "先确定调用方法与此分支是否可达，在此之前不执行请求。" + procedure
            proposed = f"{ref} · {label}待复核"
            title = f"{label} · {observed} · {ref}"
            if len(title)>280:
                title = title[:255]+" · "+key[-12:]
            content, checks = _format_req_content(proposed,
                f"源码分支 {observed}（{file}:{line}），未证明该条件已被执行。",
                "需独立确认规则及适用范围。", [procedure], [question])
            yield {**base, "origin_key":key, "title":title, "user_story":proposed, "summary":observed,
                   "category":"AR" if label=="访问条件" else "FR", "confidence":"low",
                   "cross_status":"backend_only", "rule":rule, "methods":[method],
                   "semantic_kind":"behavior_candidate" if method != "ANY" else "technical_lead",
                   "intent_status":"unconfirmed",
                   "observations":[{"kind":"source_condition", "detail":observed, "method":method,
                                    "path":endpoint["path"], "source_id":impl.get("source_id"),
                                    "repo_role":role, "file_path":file, "line_number":line}],
                   "evidences":evidences, "open_questions":[question],
                   "content":content, "acceptance_criteria":checks}


def _attach_service_context(endpoint, base, roots):
    """Render a bounded, diverse sample of service rules at the business operation.

    A source expression is an implementation hypothesis, not expected behaviour.
    Never treat a method-unknown route or an unexecuted branch as an observed result.
    """
    unique = {}
    for impl in endpoint.get("implementations", []):
        for fact in impl.get("service_facts", []):
            if fact.get("kind") not in ("service_persistence", "service_calculation", "service_raise", "service_return"):
                continue
            flow = fact.get("dataflow") or {}
            if fact.get("kind") == "service_return" and not (fact.get("condition") or flow.get("return_anchors")):
                continue
            file, line = fact.get("file_path"), fact.get("line_number")
            if not file or type(line) is not int or line < 1:
                continue
            key = (impl.get("source_id"), impl.get("method"), file, line, fact.get("kind"),
                   fact.get("condition"), fact.get("detail"))
            unique.setdefault(key, (impl, fact))
    if not unique:
        return
    priority = {"service_persistence":0, "service_raise":1, "service_return":2, "service_calculation":3}
    ordered = sorted(unique.values(), key=lambda row: (
        priority.get(row[1]["kind"], 9),
        not bool((row[1].get("dataflow") or {}).get("return_anchors")),
        not bool(row[1].get("condition")), row[1]["file_path"], row[1]["line_number"]))
    # A single write-heavy service must not crowd every other distinct kind or
    # method out of the preview. The complete fact index remains authoritative.
    groups = defaultdict(list)
    for impl, fact in ordered:
        groups[(impl.get("method"), fact["kind"])].append((impl, fact))
    preview = []
    while groups and len(preview) < 12:
        for key in list(groups):
            preview.append(groups[key].pop(0))
            if not groups[key]:
                del groups[key]
            if len(preview) == 12:
                break
    anchors = {(e.get("source_id"), e.get("file_path"), e.get("line_number")) for e in base["evidences"]}
    lines, checks = [], []
    for impl, fact in preview:
        sid, role = impl.get("source_id"), impl.get("repo_role") or "backend"
        method = impl.get("method", "ANY")
        fp, line, detail = fact["file_path"], fact["line_number"], fact.get("detail", "")
        condition = fact.get("condition") or "前置条件待确认"
        ref = f"{fp}:{line}"
        lines.append(f"- {ref} · {method} · 条件：{condition} · {detail}")

        def anchor(file, number, snippet):
            key = (sid,file,number)
            if not file or type(number) is not int or number < 1 or key in anchors:
                return
            fingerprint = _safe_hash_file_line(roots,sid if sid is not None else role,file,number)
            if not fingerprint:
                return
            anchors.add(key)
            base["evidences"].append({"source_type":"code_ast","source_id":sid,"repo_role":role,
                "source_ref":f"{file}:{number}","file_path":file,"line_number":number,
                "snippet":str(snippet)[:350],"confidence":"low","content_hash":fingerprint})

        anchor(fp,line,detail)
        base["observations"].append({"kind":"service_source","detail":detail,"condition":condition,
            "method":method,"path":endpoint["path"],"source_id":sid,"repo_role":role,
            "file_path":fp,"line_number":line,"execution_state":"unknown"})
        # These are data origins, not values at runtime. Preserve the exact
        # supporting condition and return/assignment locations, if resolved.
        flow = fact.get("dataflow") or {}
        supporting = list(flow.get("source_anchors") or []) + list(flow.get("return_anchors") or [])
        supporting += list(fact.get("condition_sources") or [])
        for origin in (fact.get("field_origins") or {}).values():
            if isinstance(origin, dict):
                supporting.extend(origin.get("source_anchors") or [])
                supporting.extend(origin.get("return_anchors") or [])
        for item in supporting[:8]:
            if isinstance(item, dict):
                anchor(item.get("file_path"),item.get("line_number"),"静态数据/条件来源（非实际执行）")

        if fact["kind"] == "service_persistence":
            question = "分别记录操作前、条件满足及不满足后的独立对象状态，复查写入、影响范围及失败时是否保留原状态"
        elif fact["kind"] == "service_calculation":
            question = "用可独立计算的不同输入（含边界与空值）对照输出，核查单位、舍入和计算来源"
        elif fact["kind"] == "service_raise":
            question = "分别触发和解除该条件，检查实际异常提示、事务状态及恢复路径"
        else:
            question = "分别构造条件成立及不成立的输入，核对调用方实际返回字段和值及可见状态"
        gate = "先确认调用方法、入口与可达性；" if method == "ANY" else ""
        checks.append(f"- 〔{ref}〕{gate}{question}；预期由独立业务规则确定，未授权不执行副作用操作。")
    base["service_observation_count"] = len(unique)
    base["content"] += ("\n\n**关联服务源码（未执行）**\n" + "\n".join(lines) +
        f"\n\n共 {len(unique)} 个不同服务源码位置/条件线索，以上分类交替预览 {len(lines)} 项；完整链路和未定位调用在证据索引中。")
    base["acceptance_criteria"] += "\n\n**服务链独立核对建议（不是已确认的验收标准）**\n" + "\n".join(checks)
    if base.get("semantic_kind") == "technical_lead":
        base.setdefault("open_questions", []).append("确认关联服务的业务目的、适用前置条件和预期数据变化；不因静态调用启用需求。")


def synthesize_requirements(
    modules: list[dict[str, Any]],
    repo_graphs: list[dict[str, Any]],
    root_map: dict[str, Path],
    *,
    use_llm: bool = False,
    include_unconfirmed: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """按业务模块合成高可读产品需求；默认过滤未闭环/待确认需求（include_unconfirmed=False）。"""
    drafts: list[dict[str, Any]] = []
    emitted_titles: set[tuple[str, str]] = set()
    reader, scopes = SourceReader(root_map), handler_scopes(modules)

    for mod in modules:
        mname = mod["module"]
        eps = mod.get("endpoints") or []
        tbls = mod.get("tables") or []

        http_eps = eps
        for ep in http_eps:
            if not include_unconfirmed and ep.get("status") not in VERIFIED_STATUSES:
                continue
            spec = endpoint_behavior(ep, reader, scopes)
            title, u_story, open_qs = spec["title"], spec["story"], spec["questions"]
            if (mname, title) in emitted_titles:
                continue
            emitted_titles.add((mname, title))
            methods = sorted(set(ep.get("be_methods", []) + ep.get("fe_methods", []) + ep.get("rt_methods", [])))
            evs = _build_evidences_for_ep(ep, root_map)
            conf = ep.get("confidence", "medium")
            # Keep concrete semantic anchors selectable in evidence drill-down, not only in a prose summary.
            seen_refs = {(e.get("source_id"), e.get("file_path"), e.get("line_number")) for e in evs}
            for item in spec["observations"]:
                fp, ln = item.get("file_path"), item.get("line_number")
                key = (item.get("source_id"), fp, ln)
                if not fp or not ln or key in seen_refs:
                    continue
                seen_refs.add(key)
                role = item.get("repo_role") or "backend"
                evs.append({"source_type":"code_ast", "source_id":item.get("source_id"), "repo_role":role,
                            "source_ref":f"{fp}:{ln}", "file_path":fp, "line_number":ln,
                            "snippet":item["detail"], "confidence":"medium",
                            "content_hash":_safe_hash_file_line(root_map, item.get("source_id") or role, fp, ln)})
            content, ac_text = _format_req_content(u_story, spec["flow"], spec["rules"], spec["checks"], open_qs)
            drafts.append({
                "origin_key": _origin_key(mname, "endpoint", ",".join(methods)+" "+ep["path"]),
                "module": normalize_module(mname),
                "category": "AR" if ep.get("has_auth") and ep.get("status") in VERIFIED_STATUSES else "FR",
                "priority": "P1",  # historical API default, not a business priority decision
                "title": title[:280],
                "user_story": u_story,
                "summary": spec["summary"],
                "semantic_kind": spec["semantic_kind"], "intent_status": spec["intent_status"],
                "observations": spec["observations"],
                "content": content,
                "acceptance_criteria": ac_text,
                "confidence": conf,
                "cross_status": ep.get("status", "incomplete"),
                "non_goals": "",
                "open_questions": open_qs,
                "evidences": evs,
                "target_ref": ep["path"], "methods": methods,
            })
            if include_unconfirmed:
                endpoint_base = drafts[-1]
                drafts.extend(_rule_drafts(ep, endpoint_base, root_map))
                _attach_service_context(ep, endpoint_base, root_map)

        # 仅在前端实际引用该数据表且尚未被同名 /rest/v1/<table> 覆盖时补充数据实体需求
        covered_tbls = {_endpoint_slug(e["path"]) for e in http_eps if str(e.get("path", "")).startswith("/rest/v1/")}
        for tbl in tbls:
            tname = str(tbl.get("name") or "").lower()
            if tname in covered_tbls:
                continue
            if not include_unconfirmed and not tbl.get("fe_referenced"):
                continue
            item = _build_table_requirement(mname, tbl, root_map)
            if (mname, item["title"]) not in emitted_titles:
                emitted_titles.add((mname, item["title"]))
                drafts.append(item)

        if include_unconfirmed and mod.get("files") and mod.get("ui_labels"):
            drafts.append(_build_module_feature_requirement(mname, mod, root_map))

    # Compatibility for direct callers. Only linked candidates may leave the process.
    if use_llm and drafts:
        from .model_suggestions import suggest_next
        from .product_facts import build_index
        build_index(repo_graphs, {}, drafts, {}, None)
        suggest_next(drafts)
    return drafts, "rule"


def verify_and_review_drafts(
    drafts: list[dict[str, Any]],
    cross_report: dict[str, Any],
    root_map: dict[str, Path],
) -> dict[str, Any]:
    """确定性证据核验与质量复核（不误报运行时/黑盒证据）。"""
    issues: list[dict[str, Any]] = []
    by_cat: Counter[str] = Counter()
    non_file_types = {"runtime_state", "runtime_api", "openapi", "legacy_blackbox"}

    for d in drafts:
        evs = d.get("evidences") or []
        if not evs:
            issues.append({"origin_key": d["origin_key"], "module": d["module"], "category": "no_evidence", "description": "缺少源码或运行时证据"})
            by_cat["no_evidence"] += 1
        else:
            for ev in evs:
                if ev.get("source_type") in non_file_types:
                    continue
                fp = ev.get("file_path", "")
                role = ev.get("repo_role", "")
                base = root_map.get(ev.get("source_id")) or root_map.get(role) or next(iter(root_map.values()), None)
                if base and fp:
                    t = (base / fp).resolve()
                    if not t.is_relative_to(base.resolve()) or not t.is_file():
                        issues.append({"origin_key": d["origin_key"], "module": d["module"], "category": "no_evidence", "description": f"证据文件不存在：{fp}"})
                        by_cat["no_evidence"] += 1
                    elif ev.get("line_number"):
                        try:
                            max_ln = len(t.read_text(encoding="utf-8", errors="replace").splitlines())
                            if int(ev["line_number"]) > max_ln:
                                issues.append({"origin_key": d["origin_key"], "module": d["module"], "category": "no_evidence", "description": f"证据行号越界：{fp}:{ev['line_number']} > {max_ln}"})
                                by_cat["no_evidence"] += 1
                        except OSError:
                            pass

        if not str(d.get("acceptance_criteria") or "").strip():
            issues.append({"origin_key": d["origin_key"], "module": d["module"], "category": "untestable",
                           "description": "缺少对照步骤和预期结果的确认方式"})
            by_cat["untestable"] += 1

    if cross_report.get("fact_index"):
        findings = review_claims(drafts, cross_report["fact_index"])
        issues.extend(findings)
        by_cat.update(item["category"] for item in findings)

    for mm in (cross_report.get("mismatches") or []):
        issues.append({
            "origin_key": "",
            "module": "技术对账",
            "category": "contradiction",
            "description": f"[{mm.get('kind')}] {mm.get('path')} — {mm.get('detail')}",
        })
        by_cat["contradiction"] += 1

    return {
        "total_issues": len(issues),
        "by_category": dict(by_cat),
        "issues": issues,
    }


def _mermaid_safe_id(raw: str, idx: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", raw or f"n{idx}")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"n_{idx}_{cleaned}"
    return cleaned[:24]


def _mermaid_label(raw: str) -> str:
    return str(raw or "").replace('"', "'").replace("\n", " ").strip()[:32]


def _human_data_entity_name(raw: str) -> tuple[str, str]:
    return raw, "用途待确认"


def assemble_prd_markdown(
    project_name: str,
    sources_meta: list[dict[str, Any]],
    runtime_url: str,
    repo_graphs: list[dict[str, Any]],
    cross_report: dict[str, Any],
    modules: list[dict[str, Any]],
    drafts: list[dict[str, Any]],
    review_summary: dict[str, Any],
    git_insights: list[dict[str, Any]],
    runtime_data: dict[str, Any] | None = None,
    mode: str = "rule",
    include_unconfirmed: bool = False,
    code_map: dict[str, str] | None = None,
    sync_label: str = "",
) -> str:
    """组装标准、可读、按业务模块组织的正式 PRD（技术追溯细节统一收敛至附录）。"""
    rt = runtime_data or {}
    summary = cross_report.get("summary") or {}
    platforms: set[str] = set()
    nfr_items: list[dict[str, Any]] = []
    storage_keys: set[str] = set()
    for g in repo_graphs:
        platforms.update(g.get("platforms") or [])
        nfr_items.extend(g.get("nfr_items") or [])
        storage_keys.update(g.get("storage_keys") or [])

    # 将平台技术标签转成产品语言
    plat_cn = []
    for p in sorted(platforms):
        if p in ("Cloudflare Functions", "Serverless API", "Supabase SQL"):
            continue
        plat_cn.append(p)
    if not plat_cn:
        plat_cn = ["未识别"]

    by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in drafts:
        by_mod[d["module"]].append(d)
    active_modules = [{"module": name} for name in by_mod]
    lead_count = sum(d.get("semantic_kind") == "technical_lead" for d in drafts)

    commit_refs = [f"`{s.get('commit_sha')}`" for s in sources_meta if s.get("commit_sha")]
    baseline_ver = " / ".join(commit_refs) if commit_refs else "当前版本"
    filtered_out = max(0, int(summary.get("backend_only", 0)) + int(summary.get("frontend_only", 0)))

    effective_sync_label = sync_label or (
        f"已与需求列表同步（{len(code_map)} 条绑定真实编号）"
        if code_map
        else "草稿预览（尚未入库，编号将在入库时与需求列表统一绑定）"
    )
    lines: list[str] = [
        f"# {project_name} · 产品需求文档（PRD）",
        "",
        "## 1. 文档信息与产品概览",
        "",
        "| 项目 | 内容 |",
        "|---|---|",
        f"| 产品名称 | {project_name} |",
        f"| 文档类型 | 候选需求草案（需业务复核） |",
        f"| 适用端形态 | {'、'.join(plat_cn)} |",
        f"| 源码基线版本 | {baseline_ver} |",
        f"| 整理方式 | {'智能产品语言归纳 + 多源线索对照' if mode == 'llm' else '结构化规则提取 + 多源线索对照'} |",
        f"| 业务模块 / 候选需求数 | {len(active_modules)} 个模块 / {len(drafts)} 条待复核条目（含技术线索） |",
        f"| 线索分类 | 技术线索 {lead_count} 条，不等于业务功能；其余条目仍待独立复核 |",
        f"| 同步状态 | {effective_sync_label} |",
        "",
        "### 1.1 发现范围",
        "本次输出为待复核的候选需求。多源匹配仅说明来源关联，业务目标、优先级和验收预期需单独确认。",
        "包含单源与差异线索。" if include_unconfirmed else "只展示存在多源关联的候选项。单源与差异线索可在来源对照中查看。",
        "",
        "## 2. 功能架构总览（按业务模块）",
        "",
        "```mermaid",
        "flowchart LR",
        f'  user["目标用户"] --> app["{_mermaid_label(project_name)}"]',
    ]
    for idx, mod in enumerate(active_modules):
        mid = _mermaid_safe_id(f"m{idx}", idx)
        cnt = len(by_mod[mod["module"]])
        lines.append(f'  app --> {mid}["{_mermaid_label(mod["module"])} ({cnt})"]')
    lines.extend([
        "```",
        "",
        "| 序号 | 模块 | 代表线索 | 待复核条目数 |",
        "|---|---|---|---|",
    ])
    for idx, mod in enumerate(active_modules, 1):
        mname = mod["module"]
        goal = by_mod[mname][0]["title"]
        lines.append(f"| {idx} | {mname} | {goal} | {len(by_mod[mname])} |")
    lines.append("")

    # 3. 核心业务流程
    lines.extend(["## 3. 核心业务流程", ""])
    transitions = [tr for tr in (rt.get("transitions") or []) if tr.get("from_sig") != tr.get("to_sig")][:12]
    if not transitions:
        lines.extend(["未采集到页面状态转换，流程顺序待确认。", ""])
    if transitions:
        lines.extend(["运行时主要页面跳转路径：", ""])
        for tr in transitions[:6]:
            lines.append(f"- {tr.get('from_sig')} → {tr.get('to_sig')} · {tr.get('action') or '触发条件未知'}")
        lines.append("")

    # 4. 分模块功能需求详述（核心正文）
    lines.extend(["## 4. 分模块功能需求规格", ""])
    req_seq = 1
    appendix_rows: list[tuple[str, str, str, str, str]] = []

    for mod_idx, mod in enumerate(active_modules, 1):
        mname = mod["module"]
        m_drafts = by_mod[mname]
        goal = m_drafts[0]["title"]
        lines.extend([
            f"### 4.{mod_idx} {mname}",
            "",
            f"**代表线索**：{goal}",
            "",
            "| 编号 | 线索/行为名称 | 分类 | 一句话说明 |",
            "|---|---|---|---|",
        ])
        numbered: list[tuple[str, dict[str, Any]]] = []
        for d in m_drafts:
            mapped_code = (code_map or {}).get(str(d.get("origin_key") or ""))
            code = mapped_code or f"REQ-{req_seq:03d}"
            req_seq += 1
            numbered.append((code, d))
            kind_label = "技术线索" if d.get("semantic_kind") == "technical_lead" else "待复核行为"
            lines.append(f"| {code} | {d['title']} | {kind_label} | {d.get('summary') or d['title']} |")
        lines.append("")

        for code, d in numbered:
            lines.extend([
                f"#### {code} {d['title']}",
                "",
                d["content"],
                "",
                "**建议核对方式（预期待确认）**",
                d["acceptance_criteria"],
                *["- 复核提示 " + n["message"] + " · " + "、".join(n["fact_ids"]) for n in d.get("review_notes", [])],
                "证据编号 " + "、".join(d.get("fact_ids", [])) if d.get("fact_ids") else "尚无直接证据关联",
                "",
            ])
            primary_ev = (d.get("evidences") or [{}])[0]
            ref = str(primary_ev.get("source_ref") or primary_ev.get("file_path") or "—")
            status_txt = SOURCE_LABELS.get(d.get("cross_status"), "未知")
            appendix_rows.append((code, mname, d["title"], status_txt, ref[:60]))

    # 5. 核心数据说明（业务视角）
    tables = [t for t in (cross_report.get("db_tables") or []) if include_unconfirmed or t.get("fe_referenced")][:14]
    lines.extend(["## 5. 核心数据对象（业务视角）", ""])
    if tables:
        lines.extend(["| 业务对象 | 数据用途 | 主要信息项 |", "|---|---|---|"])
        for t in tables:
            cn_name, cn_desc = _human_data_entity_name(t["name"])
            f_names = "、".join(f.get("name", "") for f in (t.get("fields") or [])[:6] if f.get("name")) or "基础属性"
            lines.append(f"| {cn_name}（`{t['name']}`） | {cn_desc} | {f_names} |")
        lines.extend(["", "```mermaid", "erDiagram"])
        tbl_names = {t["name"] for t in tables}
        for t in tables:
            safe_t = re.sub(r"[^a-zA-Z0-9_]", "_", t["name"])
            lines.append(f"  {safe_t} {{")
            for f in (t.get("fields") or [])[:5]:
                ft = re.sub(r"[^a-zA-Z0-9_]", "", f.get("type") or "text") or "text"
                fn = re.sub(r"[^a-zA-Z0-9_]", "_", f.get("name") or "col")
                lines.append(f"    {ft} {fn}")
            lines.append("  }")
            for rel_t in t.get("relations") or []:
                if rel_t in tbl_names:
                    lines.append(f"  {safe_t} }}o--|| {re.sub(r'[^a-zA-Z0-9_]', '_', rel_t)} : 关联")
        lines.extend(["```", ""])
    else:
        lines.extend(["本次没有可展示的数据结构，存储方式待确认。", ""])

    # 6. 非功能需求（产品语言）
    lines.extend(["## 6. 非功能需求", ""])
    lines.append("性能目标、可用性与兼容范围尚待独立确认。")
    for item in nfr_items:
        lines.append(f"- 源码线索 {item.get('kind')} · {item.get('file_path')} · {item.get('detail', '')}")
    lines.append("")

    # 7. 附录：技术追溯索引（与产品正文隔离）
    lines.extend([
        "## 7. 附录：技术追溯索引",
        "",
        "> 本附录列出来源关联，不能证明业务正确性。",
        "",
        f"- 验证范围：共扫描 {sum(int(g.get('scanned_files') or 0) for g in repo_graphs)} 个源码文件；交叉对账接口 {summary.get('total_endpoints', 0)} 个（多源匹配 {summary.get('verified_total', 0)} 个，对齐率 {summary.get('alignment_rate', 0)}%）；运行态抓包地址：{runtime_url or '未启用'}。",
        "本次包含单源线索。" if include_unconfirmed else f"单源接口线索中有 {filtered_out} 项仅来自前端或后端。",
        "",
        "| 需求编号 | 业务模块 | 功能名称 | 来源范围 | 证据位置 |",
        "|---|---|---|---|---|",
    ])
    for row in appendix_rows:
        lines.append(f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | `{row[4]}` |")

    mismatches = cross_report.get("mismatches") or []
    if mismatches:
        lines.extend(["", "### 附：需核对的技术差异", ""])
        for mm in mismatches:
            lines.append(f"- `{mm.get('path')}`：{mm.get('detail')}")

    lines.append("")
    return "\n".join(lines)


def apply_code_map_to_prd(
    prd_markdown: str,
    drafts: list[dict[str, Any]],
    code_map: dict[str, str],
    *,
    keep_origin_keys: set[str] | None = None,
    sync_label: str = "",
) -> str:
    """将入库分配的真实 Requirement.code 幂等回填到 PRD Markdown（按标题精确映射，单遍替换防撞号）。

    若传入 keep_origin_keys，则同步裁剪未入库的条目（表格行、#### 详情块、空模块与附录行），
    并更新第 1 章的模块/需求统计与同步状态，保证 PRD 与数据库启用列表 1:1 对齐。
    """
    if not prd_markdown or not prd_markdown.strip():
        return prd_markdown

    by_mod_title: dict[tuple[str, str], dict[str, Any]] = {}
    by_title: dict[str, dict[str, Any]] = {}
    for d in drafts:
        okey = str(d.get("origin_key") or "")
        if not okey:
            continue
        mod = normalize_module(d.get("module"))
        title = str(d.get("title") or "").strip()
        if title:
            by_mod_title[(mod, title)] = d
            by_title.setdefault(title, d)

    lines = prd_markdown.splitlines()
    # 第一遍：识别 Markdown 里每个 #### REQ-xxx 标题对应的 draft 与新编号
    old_to_new: dict[str, str] = {}
    dropped_codes: set[str] = set()
    kept_modules: set[str] = set()
    cur_mod = ""
    for line in lines:
        m_mod = re.match(r"^###\s+4\.\d+\s+(.+?)\s*$", line)
        if m_mod:
            cur_mod = normalize_module(m_mod.group(1))
            continue
        m_req = re.match(r"^####\s+(REQ-\d+)\s+(.+?)\s*$", line)
        if not m_req:
            continue
        old_code, raw_title = m_req.group(1), m_req.group(2).strip()
        draft = by_mod_title.get((cur_mod, raw_title)) or by_title.get(raw_title)
        if not draft:
            continue
        okey = str(draft.get("origin_key") or "")
        if keep_origin_keys is not None and okey not in keep_origin_keys:
            dropped_codes.add(old_code)
            continue
        new_code = code_map.get(okey)
        if new_code:
            old_to_new[old_code] = new_code
        if cur_mod:
            kept_modules.add(cur_mod)

    code_re = re.compile(r"\bREQ-\d+\b")

    def _swap_code_in_prefix(text: str) -> str:
        return code_re.sub(lambda m: old_to_new.get(m.group(0), m.group(0)), text, count=1)

    # 第二遍：过滤已排除条目 & 单遍替换编号（避免 REQ-001→REQ-273 与 REQ-002→REQ-001 级联覆盖）
    out: list[str] = []
    skip_req_block = False
    has_sync_row = False
    for line in lines:
        if skip_req_block:
            if line.startswith(("#### ", "### ", "## ")):
                skip_req_block = False
            else:
                continue

        m_req = re.match(r"^####\s+(REQ-\d+)\s+(.+?)\s*$", line)
        if m_req:
            old_code = m_req.group(1)
            if old_code in dropped_codes:
                skip_req_block = True
                continue
            out.append(_swap_code_in_prefix(line))
            continue

        m_row = re.match(r"^\|\s*(REQ-\d+)\s*\|", line)
        if m_row:
            old_code = m_row.group(1)
            if old_code in dropped_codes:
                continue
            out.append(_swap_code_in_prefix(line))
            continue

        if keep_origin_keys is not None and line.startswith("| 线索分类 |"):
            leads = sum(d.get("semantic_kind") == "technical_lead" and d.get("origin_key") in keep_origin_keys for d in drafts)
            out.append(f"| 线索分类 | 技术线索 {leads} 条，不等于业务功能；其余条目仍待独立复核 |")
            continue

        if sync_label and line.startswith("| 同步状态 |"):
            out.append(f"| 同步状态 | {sync_label} |")
            has_sync_row = True
            continue

        if keep_origin_keys is not None and line.startswith(("| 业务模块 / 候选需求数 |","| 业务模块 / 正式需求数 |")):
            out.append(f"| 业务模块 / 候选需求数 | {len(kept_modules)} 个模块 / {len(keep_origin_keys)} 条待复核条目（含技术线索） |")
            continue

        out.append(line)

    # 若原文档不含「同步状态」元数据行，紧跟在「业务模块 / 候选需求数」后插入（保证幂等不重复）
    if sync_label and not has_sync_row:
        final_lines: list[str] = []
        inserted = False
        for line in out:
            final_lines.append(line)
            if not inserted and line.startswith(("| 业务模块 / 候选需求数 |","| 业务模块 / 正式需求数 |")):
                final_lines.append(f"| 同步状态 | {sync_label} |")
                inserted = True
        out = final_lines

    # 若有裁剪导致的空模块章节，移除并重编 4.x 序号
    if dropped_codes:
        cleaned: list[str] = []
        i = 0
        mod_seq = 0
        while i < len(out):
            m_mod = re.match(r"^###\s+4\.\d+\s+(.+?)\s*$", out[i])
            if not m_mod:
                cleaned.append(out[i])
                i += 1
                continue
            j = i + 1
            while j < len(out) and not out[j].startswith(("### ", "## ")):
                j += 1
            block = out[i:j]
            if any(b.startswith("#### REQ-") for b in block):
                mod_seq += 1
                cleaned.append(f"### 4.{mod_seq} {m_mod.group(1).strip()}")
                cleaned.extend(block[1:])
            i = j
        out = cleaned

    return "\n".join(out) + ("\n" if prd_markdown.endswith("\n") else "")
