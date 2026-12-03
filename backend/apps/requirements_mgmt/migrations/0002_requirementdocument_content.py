from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("requirements_mgmt", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="requirementdocument",
            name="content",
            field=models.TextField(blank=True),
        ),
    ]
