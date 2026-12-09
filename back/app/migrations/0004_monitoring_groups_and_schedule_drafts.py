from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("app", "0003_oncallrequest_workbook_bytes")]

    operations = [
        migrations.AlterField(
            model_name="assignment",
            name="role",
            field=models.CharField(max_length=24),
        ),
        migrations.AlterField(
            model_name="requestassignment",
            name="role",
            field=models.CharField(max_length=24),
        ),
        migrations.AlterField(
            model_name="teammember",
            name="role",
            field=models.CharField(max_length=24),
        ),
        migrations.CreateModel(
            name="ScheduleDraft",
            fields=[
                ("id", models.AutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("team_id", models.CharField(max_length=80)),
                ("year", models.IntegerField()),
                ("month", models.IntegerField()),
                ("day", models.IntegerField()),
                ("count", models.IntegerField()),
                ("assignments", models.JSONField(default=dict)),
                ("updated_by_subject", models.CharField(default="", max_length=220)),
                ("updated_by_name", models.CharField(default="", max_length=220)),
                ("updated_at", models.DateTimeField(auto_now=True)),
            ],
            options={
                "db_table": "schedule_drafts",
                "constraints": [models.UniqueConstraint(fields=("team_id", "year", "month", "day"), name="uq_schedule_draft_period")],
            },
        ),
    ]
