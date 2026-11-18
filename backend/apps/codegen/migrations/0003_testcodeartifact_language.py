from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('codegen', '0002_alter_testcodeartifact_kind'),
    ]

    operations = [
        migrations.AddField(
            model_name='testcodeartifact',
            name='language',
            field=models.CharField(choices=[('py', 'Python/pytest'), ('ts', 'TypeScript/Playwright Test')], default='py', max_length=5),
        ),
    ]
