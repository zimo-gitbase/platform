from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("elements", "0005_pageobject_shot_data_pageobject_shot_vp_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="uielement",
            name="covered",
            field=models.BooleanField(default=False),
        ),
    ]
