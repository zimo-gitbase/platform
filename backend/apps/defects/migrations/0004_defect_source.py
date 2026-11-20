"""Defect.source：缺陷来源结构化字段 + 历史数据按标题前缀回填。

回填映射（与 benchmark 旧标题正则在语义上对齐）：
- `用例 ... 执行失败` -> execution
- `[接口Fuzz]`       -> fuzz
- `[探索式]`         -> exploratory
- `[安全]`           -> security
- `[性能]`           -> perf
- 其余               -> manual
"""
import re

from django.db import migrations, models

# 标题前缀 -> source（按顺序匹配，先命中先得）
TITLE_SOURCE_RULES = [
    ("execution", re.compile(r"^用例 .*执行失败$")),
    ("fuzz", re.compile(r"^\[接口Fuzz\]")),
    ("exploratory", re.compile(r"^\[探索式\]")),
    ("security", re.compile(r"^\[安全\]")),
    ("perf", re.compile(r"^\[性能\]")),
]


def infer_source(title: str) -> str:
    for source, pattern in TITLE_SOURCE_RULES:
        if pattern.match(title or ""):
            return source
    return "manual"


def backfill_source(apps, schema_editor):
    Defect = apps.get_model("defects", "Defect")
    for defect in Defect.objects.all().only("id", "title").iterator(chunk_size=500):
        source = infer_source(defect.title)
        if source != "manual":
            Defect.objects.filter(pk=defect.pk).update(source=source)


def noop_reverse(apps, schema_editor):
    """回退只删字段，不需要反向数据迁移。"""


class Migration(migrations.Migration):

    dependencies = [
        ('defects', '0003_defect_ai_triage'),
    ]

    operations = [
        migrations.AddField(
            model_name='defect',
            name='source',
            field=models.CharField(default='manual', max_length=20),
        ),
        migrations.RunPython(backfill_source, noop_reverse),
    ]
