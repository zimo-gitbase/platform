from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('secscan', '0002_alter_securityrun_engine_secbaseline'),
    ]

    operations = [
        migrations.AddField(
            model_name='securityrun',
            name='ai_summary',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='securityrun',
            name='ai_model',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='securityrun',
            name='ai_analyzed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
