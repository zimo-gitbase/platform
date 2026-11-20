"""JMeter JMX 导入：解析与命令。"""
import tempfile

from django.core.management import call_command
from django.test import TestCase
from django.contrib.auth import get_user_model

from apps.projects.discovery import parse_jmx
from apps.projects.models import DiscoveredApi, Project

JMX = '''<?xml version="1.0" encoding="UTF-8"?>
<jmeterTestPlan version="1.2"><hashTree><TestPlan testname="p"/><hashTree>
<HTTPSamplerProxy testname="登录"><stringProp name="HTTPSampler.path">/api/login</stringProp>
<stringProp name="HTTPSampler.method">POST</stringProp></HTTPSamplerProxy>
<HTTPSamplerProxy testname="列表"><stringProp name="HTTPSampler.path">/api/items</stringProp>
<stringProp name="HTTPSampler.method">GET</stringProp></HTTPSamplerProxy>
<HTTPSamplerProxy testname="变量"><stringProp name="HTTPSampler.path">/api/${id}</stringProp></HTTPSamplerProxy>
</hashTree></hashTree></jmeterTestPlan>'''


class JMeterTest(TestCase):
    def test_parse_and_command(self):
        rows = parse_jmx(JMX)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["method"], "POST")
        user = get_user_model().objects.create_user("jm", password="x")
        project = Project.objects.create(name="JMX", key="JMX", owner=user)
        with tempfile.NamedTemporaryFile("w", suffix=".jmx", delete=False) as fh:
            fh.write(JMX)
            path = fh.name
        call_command("import_jmeter", "--project", str(project.id), "--file", path)
        self.assertEqual(DiscoveredApi.objects.filter(project=project).count(), 2)

    def test_doctype_rejected(self):
        with self.assertRaises(ValueError):
            parse_jmx('<!DOCTYPE x><jmeterTestPlan/>')
