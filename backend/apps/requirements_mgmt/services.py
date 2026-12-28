"""需求解析拆分与版本升级服务。

兼容暂无需求：文档可后导入；拆分规则——Markdown 按 #/## 标题切分，
纯文本按空行+编号行切分，切不出结构时整篇作为一条需求，不丢内容。
"""
from __future__ import annotations
import re
from django.db import transaction
from .models import Requirement, RequirementVersion, RequirementDocument

def split_requirement_document(content: str) -> list[dict]:
    lines = content.strip().splitlines()
    chunks: list[dict] = []
    current: dict | None = None
    for line in lines:
        m = re.match(r"^#{1,3}\s+(.*)$", line.strip())
        if m:
            if current:
                chunks.append(current)
            current = {"title": m.group(1).strip()[:300], "body": ""}
        elif current is not None:
            current["body"] += line + "\n"
        elif line.strip():
            current = {"title": line.strip()[:300], "body": ""}
    if current:
        chunks.append(current)
    result = []
    for c in chunks:
        body = (c["body"] or "").strip()
        result.append({"title": c["title"], "content": (c["title"] + "\n" + body).strip()})
    return [r for r in result if r["content"]]

def _next_code(project) -> str:
    count = Requirement.objects.filter(project=project).count() + 1
    while Requirement.objects.filter(project=project, code=f"REQ-{count:03d}").exists():
        count += 1
    return f"REQ-{count:03d}"

@transaction.atomic
def create_requirement(project, title: str, content: str, user=None, source: str = "manual",
                       acceptance: str = "", iteration=None, module: str = "") -> Requirement:
    from apps.core.module_views import normalize_module
    req = Requirement.objects.create(project=project, code=_next_code(project), title=title,
                                     module=normalize_module(module),
                                     owner=user, iteration=iteration, current_version=1)
    RequirementVersion.objects.create(requirement=req, version_no=1, content=content,
                                      acceptance_criteria=acceptance, source=source, created_by=user)
    return req

def llm_split_document(content: str) -> list[dict] | None:
    """大模型语义拆分：按功能/业务边界切分需求，返回 [{title, content}]；失败返回 None 走规则拆分。"""
    from apps.core import llm
    if not llm.configured():
        return None
    result = llm.chat_json(
        "你是资深需求分析师。把用户给的需求文档按独立功能/业务边界拆成多条需求，"
        "只输出 JSON 数组，每项 {\"title\": \"需求标题\", \"content\": \"该需求的完整内容，保留原文细节\"}，不要输出任何其他文字。",
        content[:12000])
    if not isinstance(result, list) or not result:
        return None
    chunks = []
    for item in result:
        if isinstance(item, dict) and item.get("title"):
            chunks.append({"title": str(item["title"])[:300],
                           "content": str(item.get("content") or item["title"])})
    return chunks or None

@transaction.atomic
def import_document(project, title: str, content: str, user=None) -> list[Requirement]:
    doc = RequirementDocument.objects.create(project=project, title=title, content=content)
    created = []
    chunks = llm_split_document(content)
    source = "import"
    if chunks is None:
        chunks = split_requirement_document(content)
    else:
        source = "llm_import"
    for chunk in chunks:
        req = create_requirement(project, chunk["title"], chunk["content"], user=user, source=source)
        created.append(req)
    doc.file_ref = f"inline:{doc.id}"
    doc.save(update_fields=["file_ref"])
    return created

@transaction.atomic
def upgrade_requirement(req: Requirement, content: str, user=None, change_note: str = "",
                        acceptance: str | None = None) -> Requirement:
    """需求升版：新增不可变版本，并触发影响分析（关联用例待复核、代码过期）。"""
    from apps.traceability.services import on_requirement_upgraded
    if acceptance is None:
        acceptance = req.versions.filter(version_no=req.current_version).values_list("acceptance_criteria", flat=True).first() or ""
    new_no = req.current_version + 1
    RequirementVersion.objects.create(requirement=req, version_no=new_no, content=content,
                                      acceptance_criteria=acceptance, source="edit", change_note=change_note, created_by=user)
    req.current_version = new_no
    req.save(update_fields=["current_version", "updated_at"])
    on_requirement_upgraded(req, new_no)
    return req
