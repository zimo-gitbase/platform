"""给已有的 bili-music 验收项目（key=BMUSIC）补 3 条真实复现用例。

来源只认缺陷描述里已经写明的接口与期望状态码（curl 命令 / 用例源码片段 / 断言期望值），
且路径必须命中该项目的已发现接口（DiscoveredApi）。这里只取描述能推出明确步骤的 3 个缺陷：
- BUG-108：TRACE /api/lyric 应返回 405（当时 500 崩溃）
- BUG-109：GET  /api/search（当时 400，用例断言 200）
- BUG-112：GET  /api/candidates（当时 400，用例断言 200）
派生逻辑在 apps.projects.benchmarks.derive_cases_from_defects；种子是幂等的（同缺陷同名不重复）。
"""
from django.db import migrations

SEED_CODES = ["BUG-108", "BUG-109", "BUG-112"]


def seed(apps, schema_editor):
    # Always query the migration-era schema. Live Project fields/managers may
    # require columns introduced by migrations that have not run yet.
    Project = apps.get_model("projects", "Project")
    project = Project.objects.using(schema_editor.connection.alias).filter(key="BMUSIC").first()
    if project is None:
        return
    try:
        from apps.projects import benchmarks
        benchmarks.seed_reproduction_cases(project, defect_codes=SEED_CODES)
    except Exception:  # 种子失败不阻断迁移；页面会提示“需人工补充复现步骤”
        pass


def unseed(apps, schema_editor):
    ReproductionCase = apps.get_model("projects", "ReproductionCase")
    Project = apps.get_model("projects", "Project")
    project = Project.objects.filter(key="BMUSIC").first()
    if project is None:
        return
    ReproductionCase.objects.filter(project=project).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("projects", "0019_reproductioncase_benchmarkrun"),
        ("defects", "0004_defect_source"),
    ]

    operations = [migrations.RunPython(seed, unseed)]
