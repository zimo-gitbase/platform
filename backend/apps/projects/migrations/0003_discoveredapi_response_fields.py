from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0002_project_allowed_hosts_discoveredapi'),
    ]

    operations = [
        migrations.AddField(
            model_name='discoveredapi',
            name='response_fields',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
