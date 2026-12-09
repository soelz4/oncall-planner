from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("app", "0004_monitoring_groups_and_schedule_drafts")]

    operations = [
        migrations.AddField(
            model_name="scheduledraft",
            name="distribution_notes",
            field=models.JSONField(default=dict),
        ),
    ]
