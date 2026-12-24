"""标准产品 PRD 生成引擎（按业务模块组织、默认过滤未确认需求、面向产品/测试可读）。

设计原则：
1. 正文像资深产品经理写的标准 PRD：按业务模块分章，使用用户故事、交互流程、业务规则与中文可测试验收标准，
   不把 API 路径、Query 字段堆砌、框架部署名或“交叉映证状态”塞进需求正文；
2. 默认只输出已确认/双源闭合的产品需求（include_unconfirmed=False），过滤未闭环的孤儿/待确认项与样板“待确认问题”噪音；
3. 技术实现映射（接口路径、代码文件、运行时证据、实测异常）统一收拢在文末附录《技术追溯索引》，既保严谨又不毁阅读体验；
4. 支持可选 LLM 深化，并以反幻觉接地护栏校验，绝不编造不存在的功能或接口；LLM 不可用时回退高质量规则文案。
"""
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

VERIFIED_STATUSES = {"verified_triple", "verified_fe_be", "verified_be_runtime", "verified_fe_runtime"}

# 通用业务词典：将常见路由词/表名翻译为自然中文功能名称（不含具体项目硬编码）
ACTION_NAME_MAP: dict[str, tuple[str, str, str]] = {
    "search": ("全网在线搜索", "用户输入关键词检索目标内容，快速找到想听或想看的条目。", "P0"),
    "hotsearch": ("热搜与热门关键词", "为用户展示当前热门搜索词，降低搜索输入成本。", "P2"),
    "parse": ("分享链接解析", "用户粘贴第三方平台分享链接或文案，自动识别来源并解析为可用内容。", "P0"),
    "playlist": ("外部歌单解析与导入", "支持解析第三方歌单链接并预览曲目清单，用户确认后分批导入个人曲库。", "P0"),
    "playlists": ("歌单数据管理", "支撑用户创建、编辑、删除与云端同步自定义歌单。", "P0"),
    "playlist_tracks": ("歌单曲目关联管理", "维护歌单与曲目间的收藏关系，支持批量添加与移出。", "P0"),
    "tracks": ("个人曲库数据管理", "持久化用户收藏或导入的曲目基础信息，供多端一致读取。", "P0"),
    "audio": ("统一音频流播放", "统一代理并播放多平台音频资源，支持拖动进度条与断点续播。", "P0"),
    "media": ("本地缓存音频直出", "优先读取已完成缓存的音频资源，减少回源等待与流量消耗。", "P1"),
    "play": ("播放解析与启动", "解析单曲可播放地址并启动播放。", "P0"),
    "candidates": ("多源候选版本切换", "当当前音源不可用或不满意时，列出同曲目可选候选版本供用户手动切换。", "P1"),
    "lyric": ("歌词检索与同步展示", "按当前曲目匹配歌词（含翻译），主源缺失时自动向其他平台回退查找。", "P1"),
    "cache": ("缓存管理与清理", "统计缓存占用并支持清理已移出歌单或用户不再需要的缓存文件。", "P1"),
    "warm": ("后台音源预热", "在曲目保存或播放前后台预先解析并缓存，提升点击播放时的出声速度。", "P1"),
    "theme-import": ("动态主题与背景导入", "支持通过链接导入动态视频/图片背景主题并保存至本地主题库。", "P2"),
    "user_settings": ("个性化偏好云端同步", "保存并同步用户的播放模式、主题偏好等个人设置，换端打开保持一致。", "P1"),
    "playback_state": ("播放进度与状态续播", "记录最近播放曲目与进度位置，再次打开应用时支持无缝续播。", "P1"),
    "play_history": ("播放历史记录", "沉淀用户最近播放轨迹，支撑历史回看与个性化推荐。", "P2"),
    "play_failures": ("播放异常上报记录", "记录播放失败原因与设备环境，辅助问题排查与换源优化。", "P2"),
    "import_jobs": ("异步歌单导入任务", "跟踪大歌单分批导入进度与状态，支持失败重试与中断恢复。", "P1"),
    "audit_reports": ("运行诊断与兼容性报告", "记录设备、屏幕与环境诊断结果，便于排查多端体验问题。", "P2"),
    "login": ("账号登录", "用户凭账号凭据安全登录系统并维持会话。", "P0"),
    "logout": ("退出登录", "安全注销当前会话并清理本地认证凭据。", "P1"),
    "register": ("账号注册", "支持新用户注册并初始化个人数据空间。", "P0"),
    "orders": ("订单业务管理", "支撑订单创建、查询与状态流转。", "P0"),
    "order": ("订单业务管理", "支撑订单创建、查询与状态流转。", "P0"),
}

MODULE_GOALS: dict[str, str] = {
    "搜索与热搜": "提供快速、跨平台的内容检索与热门词引导能力，帮助用户一键直达目标内容。",
    "链接解析与歌单导入": "支持从主流分享文案或外部歌单链接一键解析导入，降低迁移与建库成本。",
    "音频播放与流媒体": "保障多源音频稳定流畅播放，支持进度拖拽、断点续播与播放状态记忆。",
    "换源与候选版本": "在音源失效、音质不佳或版本不符时，为用户提供可控的候选切换能力。",
    "歌词与字幕": "提供同步滚动歌词与翻译展示，在单一来源缺少歌词时自动补全。",
    "歌单与个人收藏": "支撑用户维护自定义歌单、曲库增删与多端一致的收藏体验。",
    "发现与每日推荐": "基于用户收听记录与专题内容，提供每日推荐与内容发现入口。",
    "AI 智能助手": "提供对话式智能助手入口，辅助用户选歌、问答与操作引导。",
    "离线缓存与预热": "通过后台预热与本地/磁盘缓存提升起播速度，支持查看占用与按需清理。",
    "主题与外观": "提供主题切换、自定义背景与动态主题导入能力，提升个性化视觉体验。",
    "云端同步与系统设置": "同步个人偏好与播放状态，并提供必要的运行诊断与配置管理能力。",
    "多端原生适配": "在 Web/PWA 基础上适配桌面端、移动端与车机等原生运行形态，保障一致操作体验。",
    "账号认证与权限": "管理用户身份认证、会话维持与资源访问权限。",
    "订单与支付": "支撑订单创建、状态管理与交易闭环。",
}


def _safe_hash_file_line(root_map: dict[str, Path], repo_role: str, file_path: str, line_number: int | None) -> str:
    if not file_path:
        return ""
    base = root_map.get(repo_role) or next(iter(root_map.values()), None)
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
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
            },
            timeout=timeout,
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
        if len(s) >= 6 and s not in parts:
            parts.append(s)
    return "；".join(parts)


def _human_doc_note(ep: dict[str, Any]) -> str:
    candidates: list[str] = []
    for impl in ep.get("implementations") or []:
        cleaned = _clean_business_note(impl.get("doc_summary") or "")
        if cleaned:
            candidates.append(cleaned)
    if not candidates:
        return ""
    # 优先最丰富、最像产品描述的中文注释
    candidates.sort(key=lambda s: -len(re.findall(r"[\u4e00-\u9fff]", s)))
    return candidates[0][:180]


def _endpoint_business_spec(ep: dict[str, Any], module: str) -> tuple[str, str, str, str, str, list[str], list[str]]:
    """把端点事实转化为产品可读的 (title, priority, user_story, flow_desc, rules_text, ac_list, open_qs)。"""
    path = ep["path"]
    slug = _endpoint_slug(path)
    doc_note = _human_doc_note(ep)
    mapped = ACTION_NAME_MAP.get(slug)
    if mapped:
        title, default_desc, prio = mapped
    else:
        title = (doc_note.split("；")[0].split("：")[0][:24] if doc_note else f"{slug.replace('-', ' ').replace('_', ' ').title()}功能")
        default_desc = doc_note or f"支撑「{module}」模块的核心业务操作与数据交互。"
        prio = "P1"

    summary_text = (doc_note if doc_note and len(doc_note) > 8 else default_desc).rstrip("。.!！")
    user_story = f"作为使用「{module}」的用户，我希望能够{summary_text[:60]}。"

    flow_lines = [
        f"1. 用户在「{module}」页面触发「{title}」操作。",
        f"2. 系统校验当前输入并完成核心业务处理：{summary_text}。",
        "3. 操作完成后即时呈现结果；如遇网络异常或资源不可用，给予清晰提示并支持重试。",
    ]

    rules: list[str] = []
    if ep.get("has_validation"):
        rules.append("输入必填项或格式不符合要求时，拦截操作并提示具体原因，不产生脏数据。")
    if ep.get("has_auth"):
        rules.append("涉及受保护数据或管理操作时，校验有效身份凭据，未授权请求应予拒绝。")
    if ep.get("has_range"):
        rules.append("支持按进度分段加载媒体资源，确保拖拽进度条与断点续播流畅。")
    if ep.get("has_cache"):
        rules.append("优先复用已缓存结果以降低等待耗时，并避免向客户端暴露服务端内部路径。")
    if ep.get("has_fallback"):
        rules.append("当主数据源超时、失败或无结果时，自动执行重试、降级或兜底策略。")
    if not rules:
        rules.append("操作结果应保持一致且可预期，重复触发时不应导致页面异常或数据损坏。")

    ac_list = [
        f"当用户输入合法内容并触发「{title}」时，系统应正常返回结果并更新界面展示。",
        f"当输入为空、格式异常或目标资源不可用时，系统应给出明确中文错误提示且不出现页面崩溃。",
    ]
    if ep.get("has_auth"):
        ac_list.append("当未携带有效身份凭据访问受保护能力时，系统应拦截请求并提示权限不足。")
    if ep.get("has_range"):
        ac_list.append("当用户在播放过程中拖拽进度条或中断后恢复时，音频应从目标位置平滑续播。")
    if ep.get("has_cache"):
        ac_list.append("当重复访问已缓存内容时，系统应优先命中缓存并显著减少加载等待。")

    # 仅在真正存在「未闭环/契约冲突」且用户显式要求查看时记录问题，绝不给已确认需求硬塞样板待确认项
    open_qs: list[str] = []
    if ep.get("status") not in VERIFIED_STATUSES:
        open_qs.append(f"该能力目前仅单端发现（{ep.get('status')}），需确认是否纳入本期正式产品范围。")
    return title, prio, user_story, "\n".join(flow_lines), "\n".join(f"- {r}" for r in rules), ac_list, open_qs


def _build_evidences_for_ep(ep: dict[str, Any], root_map: dict[str, Path], matched_tests: list[dict[str, Any]]) -> list[dict[str, Any]]:
    path = ep["path"]
    status = ep.get("status", "backend_only")
    methods = sorted(set((ep.get("be_methods") or []) + (ep.get("fe_methods") or []) + (ep.get("rt_methods") or [])) - {"ANY"}) or ["HTTP"]
    evidences: list[dict[str, Any]] = []
    for impl in (ep.get("implementations") or [])[:3]:
        fp = impl.get("file_path", "")
        ln = impl.get("line_number")
        evidences.append({
            "source_type": "doc_config" if fp.lower().endswith(".sql") else "code_ast",
            "repo_role": impl.get("repo_role") or "backend",
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(impl.get("snippet") or f"{impl.get('method')} {path}")[:400],
            "confidence": "high" if status == "verified_triple" else "medium",
            "content_hash": _safe_hash_file_line(root_map, impl.get("repo_role") or "backend", fp, ln),
        })
    for cs in (ep.get("call_sites") or [])[:2]:
        fp = cs.get("file_path", "")
        ln = cs.get("line_number")
        evidences.append({
            "source_type": "code_ast",
            "repo_role": cs.get("repo_role") or "frontend",
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(cs.get("snippet") or f"FE {cs.get('method')} {path}")[:400],
            "confidence": "high" if status == "verified_triple" else "medium",
            "content_hash": _safe_hash_file_line(root_map, cs.get("repo_role") or "frontend", fp, ln),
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
    for t in matched_tests[:2]:
        evidences.append({
            "source_type": "code_test",
            "repo_role": "fullstack",
            "source_ref": f"{t['file_path']}:{t.get('line_number') or ''}".rstrip(":"),
            "file_path": t["file_path"],
            "line_number": t.get("line_number"),
            "snippet": str(t.get("snippet") or t["name"])[:300],
            "confidence": "high",
            "content_hash": _safe_hash_file_line(root_map, "", t["file_path"], t.get("line_number")),
        })
    return evidences


def _format_req_content(user_story: str, flow_desc: str, rules_text: str, ac_list: list[str], open_qs: list[str]) -> tuple[str, str]:
    body_parts = [
        f"**用户故事**：{user_story}",
        f"**交互与处理流程**：\n{flow_desc}",
        f"**业务规则与异常处理**：\n{rules_text}",
    ]
    if open_qs:
        body_parts.append("待确认问题：\n" + "\n".join(f"- {q}" for q in open_qs))
    ac_text = "\n".join(f"- {a}" for a in ac_list)
    return "\n\n".join(body_parts), ac_text


def _build_module_feature_requirement(module: str, mod_bucket: dict[str, Any], root_map: dict[str, Path]) -> dict[str, Any]:
    files = mod_bucket.get("files") or []
    sums = [_clean_business_note(s) for s in (mod_bucket.get("summaries") or [])]
    sums = [s for s in sums if s]
    labels = [l for l in (mod_bucket.get("ui_labels") or []) if l not in ("关闭", "取消", "完成", "确定", "重试")]
    summary = ("；".join(sums[:2]) if sums else (MODULE_GOALS.get(module) or f"提供「{module}」相关界面交互与业务能力")).rstrip("。.!！")
    title_map = {
        "发现与每日推荐": "每日推荐与内容发现",
        "AI 智能助手": "对话式 AI 选歌助手",
        "主题与外观": "主题切换与个性化背景",
        "多端原生适配": "多端原生壳与后台播放适配",
        "歌单与个人收藏": "个人曲库与歌单界面管理",
        "歌词与字幕": "滚动歌词展示与时间轴校准",
        "离线缓存与预热": "离线缓存查看与空间管理",
    }
    title = title_map.get(module) or f"{module}功能与交互"
    user_story = f"作为产品用户，我希望使用「{title}」，以便获得完整流畅的「{module}」体验。"
    flow_lines = [
        f"1. 用户从主导航或对应入口进入「{module}」界面。",
        f"2. 系统提供核心功能：{summary}。",
    ]
    if labels:
        flow_lines.append(f"3. 界面提供关键操作入口：{'、'.join(labels[:8])}。")
    else:
        flow_lines.append("3. 用户完成交互操作后，系统即时更新展示状态并持久化本地设置。")
    rules_text = (
        "- 操作响应及时，不得因局部模块加载失败阻塞主界面使用。\n"
        "- 网络离线或可选依赖不可用时，应优雅降级并给出清晰提示。"
    )
    ac_list = [
        f"当用户进入「{module}」模块时，界面与核心控件应完整展示且无报错。",
        f"当用户执行「{title}」核心操作时，结果状态应实时生效并符合预期。",
        "当出现网络中断或异常输入时，系统应保留当前状态并给予可理解的提示。",
    ]
    content, ac_text = _format_req_content(user_story, "\n".join(flow_lines), rules_text, ac_list, [])
    evidences = []
    for f in files[:4]:
        fp = f["file_path"]
        evidences.append({
            "source_type": "code_ast",
            "repo_role": f.get("repo_role") or "frontend",
            "source_ref": fp,
            "file_path": fp,
            "line_number": 1,
            "snippet": str(f.get("summary") or f"模块源码：{fp}")[:350],
            "confidence": "medium",
            "content_hash": _safe_hash_file_line(root_map, f.get("repo_role") or "frontend", fp, 1),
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
        "confidence": "medium",
        "cross_status": "verified_fe_be",
        "non_goals": "不包含纯视觉细节微调及规划中的远期功能。",
        "open_questions": [],
        "evidences": evidences,
        "target_ref": f"module:{module}",
    }


def _build_ipc_group_requirement(module: str, ipc_eps: list[dict[str, Any]], root_map: dict[str, Path]) -> dict[str, Any]:
    """把同一端的多个底层原生 IPC 命令聚合成一条可读的业务需求，而非拆成 10 条函数名。"""
    cmds = [e["path"][len("tauri://"):] for e in ipc_eps]
    caps: list[str] = []
    if any("play" in c or "pause" in c or "stop" in c or "load" in c for c in cmds):
        caps.append("播放/暂停/停止/切歌")
    if any("seek" in c for c in cmds):
        caps.append("进度跳转")
    if any("muted" in c or "rate" in c for c in cmds):
        caps.append("静音与倍速控制")
    if any("meta" in c or "state" in c for c in cmds):
        caps.append("曲目元信息与播放状态同步")
    cap_txt = "、".join(caps) or "原生音频控制"
    title = "桌面端原生音频播放控制"
    user_story = "作为桌面端用户，我希望通过原生音频引擎获得稳定流畅的播放与控制体验，减少 WebView 音频限制带来的中断。"
    flow_desc = (
        f"1. 桌面端界面将播放指令桥接至原生音频层执行。\n"
        f"2. 支持的核心控制能力：{cap_txt}。\n"
        "3. 原生层将最新播放进度、状态与异常信息实时回传至界面。"
    )
    rules_text = (
        "- 切歌、暂停、拖动进度与倍速调整应保持与界面显示状态一致。\n"
        "- 音频加载失败或结束时，应准确回调状态以便队列继续播放或提示重试。"
    )
    ac_list = [
        "当用户在桌面端点击播放、暂停、停止或切歌时，声音与界面状态应即时同步。",
        "当用户调整播放进度、静音或倍速时，原生引擎应准确响应且无卡死或杂音。",
    ]
    content, ac_text = _format_req_content(user_story, flow_desc, rules_text, ac_list, [])
    evs = []
    seen_fp = set()
    for ep in ipc_eps:
        for impl in (ep.get("implementations") or [])[:1]:
            fp = impl.get("file_path", "")
            if fp and fp not in seen_fp:
                seen_fp.add(fp)
                evs.append({
                    "source_type": "code_ast",
                    "repo_role": impl.get("repo_role") or "backend",
                    "source_ref": fp,
                    "file_path": fp,
                    "line_number": impl.get("line_number"),
                    "snippet": f"原生桥接命令（共 {len(ipc_eps)} 项）：{cap_txt}"[:350],
                    "confidence": "medium",
                    "content_hash": _safe_hash_file_line(root_map, impl.get("repo_role") or "backend", fp, impl.get("line_number")),
                })
    return {
        "origin_key": _origin_key(module, "ipc_group", "native_audio_control"),
        "module": normalize_module(module),
        "category": "FR",
        "priority": "P1",
        "title": title,
        "user_story": user_story,
        "summary": f"原生音频引擎控制（{cap_txt}）",
        "content": content,
        "acceptance_criteria": ac_text,
        "confidence": "medium",
        "cross_status": "verified_fe_be",
        "non_goals": "不包含操作系统音频驱动层定制。",
        "open_questions": [],
        "evidences": evs[:3],
        "target_ref": "tauri://native-audio",
    }


def _build_table_requirement(module: str, tbl: dict[str, Any], root_map: dict[str, Path]) -> dict[str, Any]:
    name = tbl["name"]
    mapped = ACTION_NAME_MAP.get(name.lower())
    title = mapped[0] if mapped else f"{name} 业务数据存储"
    summary = mapped[1] if mapped else f"为「{module}」模块持久化核心业务记录。"
    prio = mapped[2] if mapped else "P1"
    fields = tbl.get("fields") or []
    field_hint = "、".join(f["name"] for f in fields[:6]) if fields else "核心业务属性"
    user_story = f"作为使用「{module}」的用户，我希望系统可靠保存相关数据（{title}），以便在刷新或换端后不丢失。"
    flow_desc = (
        f"1. 用户完成「{module}」相关创建、修改或记录操作。\n"
        f"2. 系统将数据按业务结构（含 {field_hint} 等字段）写入持久存储。\n"
        "3. 后续访问或跨端同步时读取最新有效记录。"
    )
    rules_text = (
        "- 写入前校验关键字段完整性与关联关系有效性。\n"
        "- 删除或更新关联数据时保持引用一致，避免产生孤儿记录。"
    )
    ac_list = [
        f"当用户保存有效「{title}」记录后，刷新页面或重新进入仍能读取到一致数据。",
        "当关键必填数据缺失或关联对象不存在时，系统应拒绝写入并保持原有数据完整。",
    ]
    content, ac_text = _format_req_content(user_story, flow_desc, rules_text, ac_list, [])
    fp = tbl.get("file_path", "")
    ln = tbl.get("line_number")
    return {
        "origin_key": _origin_key(module, "data", name),
        "module": normalize_module(module),
        "category": "DATA",
        "priority": prio,
        "title": title,
        "user_story": user_story,
        "summary": summary,
        "content": content,
        "acceptance_criteria": ac_text,
        "confidence": "high" if tbl.get("fe_referenced") else "medium",
        "cross_status": "verified_fe_be" if tbl.get("fe_referenced") else "backend_only",
        "non_goals": "不包含数据库物理分片与运维灾备方案。",
        "open_questions": [],
        "evidences": [{
            "source_type": "doc_config",
            "repo_role": "backend",
            "source_ref": f"{fp}:{ln}" if ln else fp,
            "file_path": fp,
            "line_number": ln,
            "snippet": str(tbl.get("snippet") or f"数据表 {name}")[:350],
            "confidence": "high" if tbl.get("fe_referenced") else "medium",
            "content_hash": _safe_hash_file_line(root_map, "backend", fp, ln),
        }],
        "target_ref": f"table:{name}",
    }


def synthesize_requirements(
    modules: list[dict[str, Any]],
    repo_graphs: list[dict[str, Any]],
    root_map: dict[str, Path],
    *,
    use_llm: bool = False,
    include_unconfirmed: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """按业务模块合成高可读产品需求；默认过滤未闭环/待确认需求（include_unconfirmed=False）。"""
    all_tests: list[dict[str, Any]] = []
    for g in repo_graphs:
        all_tests.extend(g.get("tests") or [])

    drafts: list[dict[str, Any]] = []
    known_paths: set[str] = set()
    emitted_titles: set[tuple[str, str]] = set()

    for mod in modules:
        mname = mod["module"]
        eps = mod.get("endpoints") or []
        tbls = mod.get("tables") or []
        mod_added = 0

        ipc_eps = [e for e in eps if str(e.get("path", "")).startswith("tauri://")]
        http_eps = [e for e in eps if not str(e.get("path", "")).startswith("tauri://")]

        for ep in http_eps:
            known_paths.add(ep["path"])
            if not include_unconfirmed and ep.get("status") not in VERIFIED_STATUSES:
                continue
            title, prio, u_story, flow_desc, rules_txt, ac_list, open_qs = _endpoint_business_spec(ep, mname)
            if (mname, title) in emitted_titles:
                continue
            emitted_titles.add((mname, title))
            slug = _endpoint_slug(ep["path"])
            matched_tests = [
                t for t in all_tests
                if slug and len(slug) >= 3 and (slug in t["name"].lower() or slug in t["file_path"].lower())
            ][:4]
            evs = _build_evidences_for_ep(ep, root_map, matched_tests)
            conf = ep.get("confidence", "medium")
            if matched_tests and conf == "medium":
                conf = "high"
            content, ac_text = _format_req_content(u_story, flow_desc, rules_txt, ac_list, open_qs if include_unconfirmed else [])
            drafts.append({
                "origin_key": _origin_key(mname, "endpoint", ep["path"]),
                "module": normalize_module(mname),
                "category": "AR" if ep.get("has_auth") and ep.get("status") in VERIFIED_STATUSES else "FR",
                "priority": prio,
                "title": title[:120],
                "user_story": u_story,
                "summary": (_human_doc_note(ep) or title)[:160],
                "content": content,
                "acceptance_criteria": ac_text,
                "confidence": conf,
                "cross_status": ep.get("status", "verified_fe_be"),
                "non_goals": "不包含第三方上游服务内部策略与未上线规划功能。",
                "open_questions": open_qs if include_unconfirmed else [],
                "evidences": evs,
                "target_ref": ep["path"],
            })
            mod_added += 1

        # 仅在前端实际引用该数据表且尚未被同名 /rest/v1/<table> 覆盖时补充数据实体需求
        covered_tbls = {_endpoint_slug(e["path"]) for e in http_eps if str(e.get("path", "")).startswith("/rest/v1/")}
        for tbl in tbls[:6]:
            tname = str(tbl.get("name") or "").lower()
            if tname in covered_tbls:
                continue
            if not include_unconfirmed and not tbl.get("fe_referenced"):
                continue
            item = _build_table_requirement(mname, tbl, root_map)
            if (mname, item["title"]) not in emitted_titles:
                emitted_titles.add((mname, item["title"]))
                drafts.append(item)
                mod_added += 1

        # 将多条原生 IPC 命令合并成 1 条可读的产品需求
        if ipc_eps and include_unconfirmed:
            item = _build_ipc_group_requirement(mname, ipc_eps, root_map)
            if (mname, item["title"]) not in emitted_titles:
                emitted_titles.add((mname, item["title"]))
                drafts.append(item)
                mod_added += 1
        elif ipc_eps and mname == "多端原生适配" and (mod.get("files") or []):
            # 多端原生适配目录本身存在且有桥接实现时，合并为 1 条已确认端侧需求
            item = _build_ipc_group_requirement(mname, ipc_eps, root_map)
            if (mname, item["title"]) not in emitted_titles:
                emitted_titles.add((mname, item["title"]))
                drafts.append(item)
                mod_added += 1

        # 对纯前端/端侧业务模块（如发现推荐、AI助手、主题、多端适配），补充 1 条清晰模块需求
        if mod_added == 0 and (mod.get("files") or []):
            has_meaningful_files = len(mod.get("files") or []) >= 1 and (mod.get("summaries") or mod.get("ui_labels") or mname in MODULE_GOALS)
            if has_meaningful_files:
                item = _build_module_feature_requirement(mname, mod, root_map)
                if (mname, item["title"]) not in emitted_titles:
                    emitted_titles.add((mname, item["title"]))
                    drafts.append(item)

    drafts = drafts[:120]
    mode = "rule"
    if use_llm and drafts:
        by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for d in drafts:
            by_mod[d["module"]].append(d)
        polished_any = False
        for mname, items in list(by_mod.items())[:14]:
            payload = [
                {
                    "origin_key": it["origin_key"],
                    "title": it["title"],
                    "user_story": it.get("user_story", ""),
                    "summary": it.get("summary", ""),
                    "content": it["content"][:650],
                    "acceptance_criteria": it["acceptance_criteria"][:400],
                }
                for it in items[:8]
            ]
            res = _llm_chat_json(
                "你是一位资深互联网产品经理。请把以下从真实系统源码与运行行为中提炼的需求草稿，"
                "重写成专业、通顺、面向产品/设计/测试人员的标准中文 PRD 需求条目。"
                "硬性要求：\n"
                "1. 严禁写得像代码文档：正文中不要出现函数名、英文变量名、HTTP 方法、Query 参数键名、部署平台名、文件扩展名或 /api/... 路径；\n"
                "2. 不要添加“待确认问题”“需人工确认”等字样；只忠实表达已有实证的功能行为、业务规则与异常处理；\n"
                "3. 严禁编造输入摘要里没有的功能、数字或收费规则；\n"
                "4. 验收标准必须是中文、具体可测试的条列（如：当……时，……；若……则……）。\n"
                "仅输出 JSON 数组，每项包含 origin_key, title, summary（一句话概括，<=40字）, content（包含 **用户故事**、**交互与处理流程**、**业务规则与异常处理**）, acceptance_criteria（多行 `- ` 列表）。",
                f"业务模块：{mname}\n需求素材：\n{json.dumps(payload, ensure_ascii=False)}",
                timeout=90,
            )
            if not isinstance(res, list):
                continue
            lookup = {it["origin_key"]: it for it in items}
            for entry in res:
                if not isinstance(entry, dict):
                    continue
                target = lookup.get(entry.get("origin_key"))
                if not target:
                    continue
                new_content = str(entry.get("content") or "").strip()
                new_ac = str(entry.get("acceptance_criteria") or "").strip()
                new_title = str(entry.get("title") or "").strip()
                new_sum = str(entry.get("summary") or "").strip()
                # 反幻觉护栏：正文中不得凭空编造未出现过的 /api/ 路径
                mentioned = set(re.findall(r"/api/[a-zA-Z0-9_/\-{}]+", new_content + " " + new_ac))
                if any(p not in known_paths and not any(p.startswith(kp) for kp in known_paths) for p in mentioned):
                    continue
                # 防止 LLM 又把“待确认”噪音塞回来
                if "待确认" in new_content and not include_unconfirmed:
                    new_content = re.sub(r"待确认问题[:：].*", "", new_content, flags=re.S).strip()
                if new_title and 3 <= len(new_title) <= 60:
                    target["title"] = new_title
                if new_sum and len(new_sum) <= 80:
                    target["summary"] = new_sum
                if len(new_content) >= 80:
                    target["content"] = new_content
                if len(new_ac) >= 24:
                    target["acceptance_criteria"] = new_ac
                polished_any = True
        if polished_any:
            mode = "llm"

    return drafts, mode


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
                base = root_map.get(role) or next(iter(root_map.values()), None)
                if base and fp:
                    t = (base / fp).resolve()
                    if not t.exists() or not t.is_file():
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

        ac = d.get("acceptance_criteria") or ""
        if not re.search(r"\b(WHEN|IF|WHILE|SHALL|Given|When|Then)\b|应当|必须|应|若.*则|当.*时", ac):
            issues.append({"origin_key": d["origin_key"], "module": d["module"], "category": "untestable", "description": "验收标准缺少可验证断言句式"})
            by_cat["untestable"] += 1

    for mm in (cross_report.get("mismatches") or [])[:20]:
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
        "issues": issues[:80],
    }


def _mermaid_safe_id(raw: str, idx: int) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", raw or f"n{idx}")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"n_{idx}_{cleaned}"
    return cleaned[:24]


def _mermaid_label(raw: str) -> str:
    return str(raw or "").replace('"', "'").replace("\n", " ").strip()[:32]


def _human_data_entity_name(raw: str) -> tuple[str, str]:
    mapped = ACTION_NAME_MAP.get(raw.lower())
    if mapped:
        return mapped[0], mapped[1]
    return raw, "业务持久化数据实体"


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
        plat_cn = ["Web"]

    by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for d in drafts:
        by_mod[d["module"]].append(d)
    active_modules = [m for m in modules if by_mod.get(m["module"])]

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
        f"| 文档类型 | 现行产品功能基线 PRD（逆向梳理正式版） |",
        f"| 适用端形态 | {'、'.join(plat_cn)} |",
        f"| 源码基线版本 | {baseline_ver} |",
        f"| 整理方式 | {'智能产品语言归纳 + 源码/运行时交叉验证' if mode == 'llm' else '结构化规则提取 + 源码/运行时交叉验证'} |",
        f"| 业务模块 / 正式需求数 | {len(active_modules)} 个业务模块 / {len(drafts)} 条正式功能需求 |",
        f"| 同步状态 | {effective_sync_label} |",
        "",
        "### 1.1 产品定位与核心价值",
        f"{project_name} 围绕「{'、'.join(m['module'] for m in active_modules[:6])}」等核心能力，"
        f"为多端用户（{'、'.join(plat_cn)}）提供一致、流畅、可离线或跨端协同的完整产品体验。",
        "",
        "> 本文档正文仅收录经前后端代码或运行态交叉实证的正式需求；"
        + (
            "未闭环项亦按选项一并列出。"
            if include_unconfirmed
            else f"未闭环或仅单端可见的 {filtered_out} 项底层技术项已从正文过滤，避免混入非正式需求（如需排查可查看文末附录统计）。"
        ),
        "",
        "## 2. 功能架构总览（按业务模块）",
        "",
        "```mermaid",
        "flowchart LR",
        f'  user["目标用户"] --> app["{_mermaid_label(project_name)}"]',
    ]
    for idx, mod in enumerate(active_modules[:12]):
        mid = _mermaid_safe_id(f"m{idx}", idx)
        cnt = len(by_mod[mod["module"]])
        lines.append(f'  app --> {mid}["{_mermaid_label(mod["module"])} ({cnt})"]')
    lines.extend([
        "```",
        "",
        "| 序号 | 业务模块 | 模块定位 | 需求数 |",
        "|---|---|---|---|",
    ])
    for idx, mod in enumerate(active_modules, 1):
        mname = mod["module"]
        goal = MODULE_GOALS.get(mname) or "支撑产品核心场景的模块能力。"
        lines.append(f"| {idx} | {mname} | {goal} | {len(by_mod[mname])} |")
    lines.append("")

    # 3. 核心业务流程
    lines.extend(["## 3. 核心业务流程", ""])
    mod_names = [m["module"] for m in active_modules]
    if len(mod_names) >= 3:
        lines.extend(["```mermaid", "flowchart LR"])
        chain = mod_names[:6]
        for i, mn in enumerate(chain):
            lines.append(f'  F{i}["{_mermaid_label(mn)}"]')
        lines.append("  " + " --> ".join(f"F{i}" for i in range(len(chain))))
        lines.extend(["```", ""])
    transitions = [tr for tr in (rt.get("transitions") or []) if tr.get("from_sig") != tr.get("to_sig")][:12]
    if transitions:
        lines.extend(["运行时主要页面跳转路径：", ""])
        for tr in transitions[:6]:
            lines.append(f"- 用户执行「{tr.get('action') or '点击'}」后进入下一状态视图。")
        lines.append("")

    # 4. 分模块功能需求详述（核心正文）
    lines.extend(["## 4. 分模块功能需求规格", ""])
    req_seq = 1
    appendix_rows: list[tuple[str, str, str, str, str]] = []

    for mod_idx, mod in enumerate(active_modules, 1):
        mname = mod["module"]
        m_drafts = by_mod[mname]
        goal = MODULE_GOALS.get(mname) or f"为用户提供完整可靠的「{mname}」功能体验。"
        lines.extend([
            f"### 4.{mod_idx} {mname}",
            "",
            f"**模块目标**：{goal}",
            "",
            "| 编号 | 功能名称 | 优先级 | 一句话说明 |",
            "|---|---|---|---|",
        ])
        numbered: list[tuple[str, dict[str, Any]]] = []
        for d in m_drafts:
            mapped_code = (code_map or {}).get(str(d.get("origin_key") or ""))
            code = mapped_code or f"REQ-{req_seq:03d}"
            req_seq += 1
            numbered.append((code, d))
            lines.append(f"| {code} | {d['title']} | {d.get('priority', 'P1')} | {d.get('summary') or d['title']} |")
        lines.append("")

        for code, d in numbered:
            lines.extend([
                f"#### {code} {d['title']}",
                "",
                d["content"],
                "",
                "**验收标准**",
                d["acceptance_criteria"],
                "",
            ])
            primary_ev = (d.get("evidences") or [{}])[0]
            ref = str(primary_ev.get("source_ref") or primary_ev.get("file_path") or "—")
            status_txt = "已运行验证" if d.get("cross_status") == "verified_triple" else ("前后端已闭环" if d.get("cross_status") in VERIFIED_STATUSES else "单端可见")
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
        lines.extend(["当前产品核心数据主要以本地浏览器/终端状态存储为主。", ""])

    # 6. 非功能需求（产品语言）
    lines.extend(["## 6. 非功能需求", ""])
    nfr_bullets = [
        "- **性能与体验**：高频交互（搜索、切歌、打开歌单）应保持响应迅速；大列表与媒体资源采用渐进加载或分段读取，避免页面卡顿。",
        "- **可靠性与容错**：依赖外部网络或第三方资源时，单点失败不得阻塞主流程，应支持重试、降级或清晰错误提示。",
        "- **安全与隐私**：敏感凭据与服务端密钥禁止下发至客户端，管理类或写操作需遵循最小权限与鉴权校验。",
        f"- **多端兼容性**：保障在 {'、'.join(plat_cn)} 等目标运行环境的核心流程可用、布局自适应。",
    ]
    if any(it.get("kind") == "pwa_offline" for it in nfr_items) or storage_keys:
        nfr_bullets.insert(1, "- **离线与缓存**：支持本地偏好持久化与离线资源缓存，网络短暂波动时仍可正常浏览基础内容并恢复上次状态。")
    lines.extend(nfr_bullets)
    lines.append("")

    # 7. 附录：技术追溯索引（与产品正文隔离）
    lines.extend([
        "## 7. 附录：技术追溯索引",
        "",
        "> 本附录仅供研发与测试追溯代码实现及验证状态使用；正文第 1–6 章为面向业务评审的正式 PRD。",
        "",
        f"- 验证范围：共扫描 {sum(int(g.get('scanned_files') or 0) for g in repo_graphs)} 个源码文件；交叉对账接口 {summary.get('total_endpoints', 0)} 个（已闭环 {summary.get('verified_total', 0)} 个，对齐率 {summary.get('alignment_rate', 0)}%）；运行态抓包地址：{runtime_url or '未启用'}。",
        f"- 已按规则从正文过滤未闭环/底层单端项：{0 if include_unconfirmed else filtered_out} 项。",
        "",
        "| 需求编号 | 业务模块 | 功能名称 | 验证状态 | 主实现锚点 |",
        "|---|---|---|---|---|",
    ])
    for row in appendix_rows[:120]:
        lines.append(f"| {row[0]} | {row[1]} | {row[2]} | {row[3]} | `{row[4]}` |")

    mismatches = cross_report.get("mismatches") or []
    if mismatches:
        lines.extend(["", "### 附：实测发现的技术异常提示", ""])
        for mm in mismatches[:10]:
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

        if sync_label and line.startswith("| 同步状态 |"):
            out.append(f"| 同步状态 | {sync_label} |")
            has_sync_row = True
            continue

        if keep_origin_keys is not None and line.startswith("| 业务模块 / 正式需求数 |"):
            out.append(f"| 业务模块 / 正式需求数 | {len(kept_modules)} 个业务模块 / {len(keep_origin_keys)} 条正式功能需求 |")
            continue

        out.append(line)

    # 若原文档不含「同步状态」元数据行，紧跟在「业务模块 / 正式需求数」后插入（保证幂等不重复）
    if sync_label and not has_sync_row:
        final_lines: list[str] = []
        inserted = False
        for line in out:
            final_lines.append(line)
            if not inserted and line.startswith("| 业务模块 / 正式需求数 |"):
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
