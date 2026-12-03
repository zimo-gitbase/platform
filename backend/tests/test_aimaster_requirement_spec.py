"""AI Master 阶段 1：需求规格书必须按模块写全，不能落库一句话摘要。"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from apps.aimaster.harness import TOOL_SCHEMAS, _build_master_system_prompt
from apps.aimaster.platform_tools import create_requirements_batch
from apps.projects.models import Project
from apps.requirements_mgmt.models import Requirement, RequirementDocument
from apps.requirements_mgmt.services import import_document


def _shallow_requirements() -> list[dict]:
    return [
        {
            "module": f"模块{i}",
            "title": f"模块{i}功能",
            "content": f"模块{i}的一句话摘要",
            "acceptance_criteria": "",
        }
        for i in range(12)
    ]


def _module_section(module: str) -> str:
    return (
        f"## {module}\n\n"
        f"模块目标：支撑{module}相关的完整用户流程，覆盖正常、异常与边界场景。\n\n"
        "功能点：\n"
        "- 入口与触发：用户从主导航或分享入口进入，系统校验参数并给出明确反馈。\n"
        "- 主流程：完成输入、提交、结果展示与状态回写，失败时保留现场并提示重试。\n"
        "- 异常与边界：空值、超长、重复、超时、权限不足均需有确定行为。\n\n"
        "业务规则：数据写入前必须校验归属与配额，重复请求按幂等处理。\n\n"
        "验收标准：每个功能点都能通过接口或 UI 操作复现，并有可观察的结果。\n"
    )


def _valid_spec() -> tuple[str, list[dict]]:
    modules = ["解析", "播放"]
    document = "# 华利乐境需求规格书\n\n" + "\n".join(_module_section(m) for m in modules)
    requirements = [
        {
            "module": "解析",
            "title": "链接与分享文案解析",
            "content": (
                "触发条件：用户提交合法链接或分享文案。输入：各平台 URL、分享文本。"
                "处理：识别平台并调用解析接口，校验返回的曲目元数据。输出：歌名、歌手、"
                "时长、音质与音频直链。异常：不支持平台给出明确提示，接口超时允许重试，"
                "重复提交按幂等处理。解析结果需与平台标识、原始链接一起落库，保留来源"
                "以便换源和审计；任何字段缺失时不得写入曲目表。"
            ),
            "acceptance_criteria": (
                "WHEN 用户提交合法链接 THE SYSTEM SHALL 返回完整曲目元数据并入库；"
                "IF 不支持平台 THEN THE SYSTEM SHALL 明确提示不产生脏数据；"
                "WHEN 重复提交 THE SYSTEM SHALL 按幂等处理不产生重复曲目。"
            ),
            "evidences": [
                {"file_path": "backend/apps/music/services.py", "line_number": 45, "snippet": "def parse_share_link(url):"},
                {"file_path": "backend/apps/music/models.py", "line_number": 12, "snippet": "class Track(models.Model):"},
            ],
            "confidence": "high",
            "non_goals": "不支持本地文件上传解析",
            "open_questions": "需确认各平台 API 密钥管理方式",
        },
        {
            "module": "播放",
            "title": "音频流播放与断点续播",
            "content": (
                "触发条件：用户点击播放或恢复上次进度。输入：曲目 id、Range 头、播放位置。"
                "处理：优先读磁盘缓存，未命中时流式代理并后台预热；记录播放进度。输出："
                "可播放的音频流与当前进度。异常：源不可用时触发换源，网络中断后可续播。"
                "播放失败必须保留当前队列与进度，换源成功后更新曲目地址并覆盖缓存，避免"
                "下次重复回源；后台预热与前台播放相互隔离，不得阻塞首帧出声。"
            ),
            "acceptance_criteria": (
                "WHEN 用户请求播放 THE SYSTEM SHALL 支持 Range 请求并返回正确分片；"
                "WHEN 缓存命中 THE SYSTEM SHALL 不重复回源；"
                "IF 网络中断 THEN THE SYSTEM SHALL 保留队列与进度允许从上次位置继续播放。"
            ),
            "evidences": [
                {"file_path": "backend/apps/music/views.py", "line_number": 78, "snippet": "def stream_audio(request, track_id):"},
                {"file_path": "backend/apps/music/cache.py", "line_number": 22, "snippet": "def get_cached_stream(track_id):"},
            ],
            "confidence": "medium",
            "non_goals": "不实现离线下载功能",
            "open_questions": "缓存策略需确认 LRU 还是 LFU",
        },
    ]
    return document, requirements


class RequirementSpecQualityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("spec-user", password="x")
        self.project = Project.objects.create(name="需求规格测试", key="SPEC", owner=self.user)

    def test_shallow_one_line_batch_is_rejected(self):
        out = create_requirements_batch(
            self.project.id, _shallow_requirements(), doc_title="一句话需求规格书"
        )
        self.assertFalse(out["ok"], out)
        self.assertEqual(Requirement.objects.filter(project=self.project).count(), 0)
        self.assertEqual(RequirementDocument.objects.filter(project=self.project).count(), 0)
        self.assertTrue(out.get("issues"))

    def test_module_spec_with_detail_is_persisted(self):
        document, requirements = _valid_spec()
        out = create_requirements_batch(
            self.project.id,
            requirements,
            doc_title="华利乐境需求规格书",
            document_content=document,
        )
        self.assertTrue(out["ok"], out)
        doc = RequirementDocument.objects.get(project=self.project)
        self.assertEqual(doc.content, document)
        self.assertEqual(Requirement.objects.filter(project=self.project).count(), 2)
        self.assertTrue(
            Requirement.objects.filter(project=self.project, title__startswith="[解析]").exists()
        )

    def test_short_requirement_content_is_rejected_even_with_good_document(self):
        document, requirements = _valid_spec()
        requirements[0]["content"] = "一句话摘要"
        out = create_requirements_batch(
            self.project.id,
            requirements,
            doc_title="正文过短",
            document_content=document,
        )
        self.assertFalse(out["ok"], out)
        self.assertTrue(any(i.get("field") == "content" for i in out["issues"]), out)
        self.assertEqual(Requirement.objects.filter(project=self.project).count(), 0)

    def test_imported_document_keeps_source_content(self):
        content = "# 解析\n\n解析模块的源文档正文。"
        with patch("apps.requirements_mgmt.services.llm_split_document", return_value=None):
            import_document(self.project, "源文档", content)
        doc = RequirementDocument.objects.get(project=self.project)
        self.assertEqual(doc.content, content)

    def test_missing_module_section_is_rejected(self):
        document, requirements = _valid_spec()
        document = document.replace("## 播放", "## 其他")
        out = create_requirements_batch(
            self.project.id,
            requirements,
            doc_title="缺模块章节",
            document_content=document,
        )
        self.assertFalse(out["ok"], out)
        self.assertEqual(Requirement.objects.filter(project=self.project).count(), 0)

    def test_tool_schema_requires_document_and_detail_fields(self):
        schema = next(
            s for s in TOOL_SCHEMAS
            if s["function"]["name"] == "create_requirements_batch"
        )
        params = schema["function"]["parameters"]
        self.assertIn("document_content", params["required"])
        item_required = set(params["properties"]["requirements"]["items"]["required"])
        self.assertEqual(
            item_required, {"module", "title", "content", "acceptance_criteria", "evidences", "confidence"}
        )

    def test_system_prompt_contains_spec_quality_gate(self):
        prompt = _build_master_system_prompt(8, "当前项目：测试")
        self.assertIn("document_content", prompt)
        self.assertIn("功能点", prompt)
        self.assertIn("验收标准", prompt)
        self.assertIn("不得", prompt)
