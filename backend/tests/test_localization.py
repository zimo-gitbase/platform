"""本地化检查：缺键/多键/未翻译。"""
import json
import tempfile
from pathlib import Path

from django.test import TestCase

from apps.executions.localization import check_locales


class LocalizationTest(TestCase):
    def test_missing_extra_untranslated(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "zh.json").write_text(json.dumps({"a": "你好", "b": {"c": "世界"}, "same": "OK"}, ensure_ascii=False), encoding="utf-8")
            (d / "en.json").write_text(json.dumps({"a": "Hello", "b": {"c": "World"}, "same": "OK", "extra": "x"}), encoding="utf-8")
            out = check_locales(tmp)
            self.assertFalse(out["passed"])
            self.assertEqual(out["detail"]["missing"], [])
            self.assertEqual(out["detail"]["extra"], ["extra"])
            self.assertEqual(out["detail"]["untranslated"], ["same"])

    def test_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "zh.json").write_text(json.dumps({"a": "你好"}), encoding="utf-8")
            (d / "en.json").write_text(json.dumps({"a": "Hello"}), encoding="utf-8")
            self.assertTrue(check_locales(tmp)["passed"])

    def test_missing_dir(self):
        with self.assertRaises(ValueError):
            check_locales("/nope/locales")
