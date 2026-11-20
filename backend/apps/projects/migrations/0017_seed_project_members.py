from django.db import migrations


def seed(apps, schema_editor):
    Project = apps.get_model("projects", "Project")
    User = apps.get_model("auth", "User")
    Member = apps.get_model("projects", "ProjectMember")
    users = list(User.objects.all())
    for project in Project.objects.all():
        for user in users:
            Member.objects.get_or_create(
                project=project, user=user,
                defaults={"role": "owner" if user.id == project.owner_id else "tester"})


class Migration(migrations.Migration):
    dependencies = [("projects", "0016_alter_project_db_url")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
