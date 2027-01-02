from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


def backfill_active_keys(apps, schema_editor):
    Project = apps.get_model("projects", "Project")
    Project.objects.using(schema_editor.connection.alias).update(active_key=models.F("key"))


class Migration(migrations.Migration):
    dependencies = [("projects", "0025_productmodule_parent_restrict"),
                    migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [
        migrations.AddField(model_name="project", name="active_key",
            field=models.CharField(max_length=32, null=True, blank=True, unique=True, editable=False)),
        migrations.AddField(model_name="project", name="deleted_at",
            field=models.DateTimeField(null=True, blank=True, db_index=True)),
        migrations.AddField(model_name="project", name="deleted_by",
            field=models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                    on_delete=django.db.models.deletion.SET_NULL, related_name="archived_projects")),
        migrations.RunPython(backfill_active_keys, migrations.RunPython.noop),
        migrations.AlterField(model_name="project", name="key", field=models.CharField(max_length=32)),
        migrations.AddConstraint(model_name="project",
            constraint=models.CheckConstraint(
                check=(models.Q(deleted_at__isnull=True, active_key__isnull=False, active_key=models.F("key")) |
                       models.Q(deleted_at__isnull=False, active_key__isnull=True)),
                name="project_active_key_matches_visibility")),
    ]
