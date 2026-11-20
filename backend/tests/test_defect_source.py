"""缺陷来源结构化：Defect.source 建单写入 + 效果基准按 source 分组（不依赖标题）。"""
from django.test import TestCase as DjangoTestCase
from django.contrib.auth import get_user_model

from apps.defects.models import Defect
from apps.projects.models import Project
from apps.projects.benchmark import historical_defect_recall
from apps.testcases.models import TestCase


class DefectSourceCreateTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("src", password="x")
        self.project = Project.objects.create(name="来源", key="SRC", owner=self.user)

    def test_manual_default(self):
        defect = Defect.objects.create(project=self.project, code="BUG-S1", title="手工提单")
        self.assertEqual(defect.source, "manual")

    def test_create_defect_from_failure_marks_execution(self):
        from apps.defects.services import create_defect_from_failure
        case = TestCase.objects.create(project=self.project, code="TC-S1", title="执行用例",
                                       kind="api", current_version=1)
        defect, created, _fp = create_defect_from_failure(
            project=self.project, testcase=case, execution_result=None,
            title="用例 TC-S1 执行失败", user=self.user)
        self.assertTrue(created)
        self.assertEqual(defect.source, "execution")


class BenchmarkSourceGroupTest(DjangoTestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("bms", password="x")
        self.project = Project.objects.create(name="基准来源", key="BMS", owner=self.user)

    def _make(self, code: str, title: str, source: str, external_id: str = "") -> Defect:
        return Defect.objects.create(project=self.project, code=code, title=title,
                                     severity="major", source=source,
                                     external_id=external_id)

    def _groups(self) -> dict:
        out = historical_defect_recall(self.project)
        return {row["group"]: row["total"] for row in out["groups"]}, out

    def test_group_by_source_not_title(self):
        # 标题完全无特征，靠 source 归组
        self._make("BUG-G1", "随便写", "security")
        self._make("BUG-G2", "随便写", "fuzz")
        self._make("BUG-G3", "随便写", "perf")
        self._make("BUG-G4", "随便写", "taskcheck")
        self._make("BUG-G5", "随便写", "exploratory")
        self._make("BUG-G6", "随便写", "execution")
        groups, out = self._groups()
        self.assertEqual(groups, {"安全扫描": 1, "接口 Fuzz": 1, "性能检查": 1,
                                  "任务检查": 1, "探索式": 1, "执行失败": 1})
        self.assertEqual(out["summary"]["total"], 6)

    def test_source_wins_over_misleading_title(self):
        # 标题带 [安全] 前缀但来源是 perf：必须按 source 归入性能检查
        self._make("BUG-M1", "[安全] 实际是性能问题", "perf")
        groups, out = self._groups()
        self.assertEqual(groups, {"性能检查": 1})
        self.assertEqual(out["rows"][0]["group"], "性能检查")

    def test_manual_without_legacy_title(self):
        self._make("BUG-M2", "顺序错乱", "manual")
        groups, _out = self._groups()
        self.assertEqual(groups, {"手工/导入": 1})

    def test_manual_legacy_title_fallback(self):
        # 历史数据（source=manual）仍可按标题兜底推断一次
        self._make("BUG-L1", "用例 TC-X 执行失败", "manual")
        self._make("BUG-L2", "[安全] 历史漏洞", "manual")
        groups, _out = self._groups()
        self.assertEqual(groups, {"执行失败": 1, "安全扫描": 1})

    def test_unknown_source_kept_verbatim(self):
        self._make("BUG-U1", "随便写", "custom")
        groups, _out = self._groups()
        self.assertEqual(groups, {"custom": 1})
