from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("app", "0005_scheduledraft_distribution_notes")]

    operations = [
        migrations.AlterField(
            model_name="schedulenote",
            name="schedule",
            field=models.ForeignKey(
                null=True, on_delete=django.db.models.deletion.CASCADE,
                related_name="notes", to="app.schedule",
            ),
        ),
    ]
