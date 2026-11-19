# Generated for acceptance fix C (2026-11-19): DiscoveredApi.request_params

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('projects', '0006_envrecipe'),
    ]

    operations = [
        migrations.AddField(
            model_name='discoveredapi',
            name='request_params',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
