"""paginate 分页工具单测：limit/offset/边界/非法参数/QuerySet 与 list。

不起 HTTP 服务：用 QueryDict 构造伪 request，QuerySet 场景走 Django ORM。
"""
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.http import QueryDict
from django.test import TestCase as DjangoTestCase

from apps.core.pagination import MAX_LIMIT, paginate
from apps.projects.models import Project


def req(**params):
    """构造只有 GET 的伪 request；不带参数时等价于“不传 ?limit&offset”。"""
    return SimpleNamespace(GET=QueryDict("&".join(f"{k}={v}" for k, v in params.items())))


ROWS = [{"id": i} for i in range(120)]


class PaginateListTest(DjangoTestCase):
    def test_default_limit_when_no_params(self):
        page = paginate(ROWS, req())
        self.assertEqual(page["total"], 120)
        self.assertEqual(page["limit"], 50)
        self.assertEqual(page["offset"], 0)
        self.assertEqual(len(page["rows"]), 50)
        self.assertTrue(page["has_more"])
        self.assertEqual(page["rows"][0]["id"], 0)

    def test_default_limit_when_request_is_none(self):
        page = paginate(ROWS, None)
        self.assertEqual(page["limit"], 50)
        self.assertEqual(len(page["rows"]), 50)

    def test_custom_default_limit(self):
        page = paginate(ROWS, req(), default_limit=10)
        self.assertEqual(page["limit"], 10)
        self.assertEqual(len(page["rows"]), 10)

    def test_limit_and_offset(self):
        page = paginate(ROWS, req(limit=10, offset=100))
        self.assertEqual(page["limit"], 10)
        self.assertEqual(page["offset"], 100)
        self.assertEqual([r["id"] for r in page["rows"]], list(range(100, 110)))
        self.assertTrue(page["has_more"])

    def test_last_page_has_more_false(self):
        page = paginate(ROWS, req(limit=20, offset=100))
        self.assertEqual(len(page["rows"]), 20)
        self.assertFalse(page["has_more"])

    def test_offset_equal_total(self):
        page = paginate(ROWS, req(offset=120))
        self.assertEqual(page["rows"], [])
        self.assertFalse(page["has_more"])

    def test_offset_beyond_total(self):
        page = paginate(ROWS, req(offset=500))
        self.assertEqual(page["rows"], [])
        self.assertEqual(page["offset"], 500)
        self.assertFalse(page["has_more"])

    def test_limit_exact_boundary(self):
        page = paginate(ROWS, req(limit=120))
        self.assertEqual(len(page["rows"]), 120)
        self.assertFalse(page["has_more"])

    def test_limit_clamped_to_max(self):
        page = paginate(ROWS, req(limit=9999))
        self.assertEqual(page["limit"], MAX_LIMIT)
        # 钳制的是 limit 本身；实际返回行数不超过总数
        self.assertEqual(len(page["rows"]), min(len(ROWS), MAX_LIMIT))

    def test_invalid_params_fall_back_to_default(self):
        for params in ({"limit": "abc"}, {"limit": "0"}, {"limit": "-5"},
                       {"offset": "-3"}, {"limit": ""}, {"limit": "1.5"},
                       {"limit": "abc", "offset": "def"}):
            page = paginate(ROWS, req(**params))
            self.assertEqual(page["limit"], 50, params)
            self.assertEqual(page["offset"], 0, params)
            self.assertEqual(len(page["rows"]), 50, params)

    def test_invalid_limit_keeps_valid_offset(self):
        page = paginate(ROWS, req(limit="oops", offset=100))
        self.assertEqual(page["limit"], 50)
        self.assertEqual(page["offset"], 100)
        self.assertEqual(len(page["rows"]), 20)
        self.assertFalse(page["has_more"])

    def test_empty_input(self):
        page = paginate([], req())
        self.assertEqual(page["total"], 0)
        self.assertEqual(page["rows"], [])
        self.assertFalse(page["has_more"])

    def test_none_input(self):
        page = paginate(None, req())
        self.assertEqual(page["total"], 0)
        self.assertEqual(page["rows"], [])

    def test_rows_are_list_not_queryset(self):
        page = paginate(ROWS, req(limit=5))
        self.assertIsInstance(page["rows"], list)


class PaginateQuerySetTest(DjangoTestCase):
    @classmethod
    def setUpTestData(cls):
        owner = get_user_model().objects.create_user(username="pager", password="x")
        for i in range(7):
            Project.objects.create(name=f"项目{i}", key=f"P{i}", owner=owner)

    def test_queryset_total_and_slice(self):
        qs = Project.objects.order_by("id")
        page = paginate(qs, req(limit=3, offset=0), default_limit=3)
        self.assertEqual(page["total"], 7)
        self.assertEqual(len(page["rows"]), 3)
        self.assertTrue(page["has_more"])
        self.assertIsInstance(page["rows"], list)

    def test_queryset_second_page(self):
        page = paginate(Project.objects.order_by("id"), req(limit=3, offset=3))
        self.assertEqual(page["total"], 7)
        self.assertEqual(len(page["rows"]), 3)
        self.assertTrue(page["has_more"])

    def test_queryset_last_page(self):
        page = paginate(Project.objects.order_by("id"), req(limit=3, offset=6))
        self.assertEqual(len(page["rows"]), 1)
        self.assertFalse(page["has_more"])

    def test_queryset_default_limit_larger_than_total(self):
        page = paginate(Project.objects.order_by("id"), req())
        self.assertEqual(page["limit"], 50)
        self.assertEqual(len(page["rows"]), 7)
        self.assertFalse(page["has_more"])
