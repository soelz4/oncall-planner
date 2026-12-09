from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("app", "0013_monitoring_planning_rules")]
    operations = [migrations.AddField(
        model_name="availabilitynote", name="kind",
        field=models.CharField(db_default="unavailable", default="unavailable", max_length=12),
    )]
