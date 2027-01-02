from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("projects", "0024_productmodule_and_more")]
    operations = [
        migrations.AlterField(
            model_name="productmodule",
            name="parent",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.RESTRICT,
                                    related_name="children", to="projects.productmodule"),
        ),
    ]
