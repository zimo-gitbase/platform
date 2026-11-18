from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("executions", "0001_initial")]
    operations = [
        migrations.AddField(model_name="testplan", name="schedule_enabled", field=models.BooleanField(default=False)),
        migrations.AddField(model_name="testplan", name="schedule_type", field=models.CharField(default="daily", max_length=20)),
        migrations.AddField(model_name="testplan", name="schedule_time", field=models.CharField(default="02:00", max_length=5)),
        migrations.AddField(model_name="testplan", name="interval_hours", field=models.PositiveIntegerField(default=24)),
        migrations.AddField(model_name="testplan", name="schedule_base_url", field=models.CharField(blank=True, max_length=500)),
        migrations.AddField(model_name="testplan", name="last_run_at", field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name="testplan", name="next_run_at", field=models.DateTimeField(blank=True, null=True)),
    ]
