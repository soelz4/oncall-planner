from collections import defaultdict
from datetime import timedelta

import jdatetime
from django.db import migrations, models
import django.db.models.deletion


def backfill(apps, schema_editor):
    alias = schema_editor.connection.alias
    for name in ("Schedule", "FinalExport", "OncallRequest"):
        model = apps.get_model("app", name)
        revisions = defaultdict(int)
        current = {}
        fields = ["year", "month", "day", "count", "created_at"]
        if name == "OncallRequest":
            fields += ["team_id", "status"]
        for item in model.objects.using(alias).only(*fields).order_by("created_at", "id"):
            end = jdatetime.date(item.year, item.month, item.day) + timedelta(days=item.count - 1)
            values = {"period_year": end.year, "period_month": end.month}
            if name == "OncallRequest":
                key = (item.team_id, end.year, end.month)
                revisions[key] += 1
                values["revision"] = revisions[key]
                if item.status in ("approved", "completed"):
                    previous = current.get(key)
                    if previous:
                        model.objects.using(alias).filter(pk=previous).update(status="superseded")
                    current[key] = item.pk
            model.objects.using(alias).filter(pk=item.pk).update(**values)
    # Existing exports were overwritten in place. Only link current schedules;
    # older schedules retain their original team workbook as their download.
    schedule = apps.get_model("app", "Schedule")
    for final in apps.get_model("app", "FinalExport").objects.using(alias).only("id", "period_year", "period_month"):
        schedule.objects.using(alias).filter(
            period_year=final.period_year, period_month=final.period_month, status="submitted",
        ).update(final_export_id=final.pk)


class Migration(migrations.Migration):
    dependencies = [("app", "0006_schedulenote_optional_schedule")]

    operations = [
        migrations.RemoveConstraint(model_name="finalexport", name="uq_final_export_period"),
        migrations.RemoveIndex(model_name="finalexport", name="ix_final_export_period"),
        migrations.RemoveIndex(model_name="schedule", name="ix_schedule_period_status"),
        *[
            migrations.AddField(model_name=model, name=field, field=models.IntegerField(editable=False, null=True))
            for model in ("schedule", "finalexport", "oncallrequest")
            for field in ("period_year", "period_month")
        ],
        migrations.AddField(model_name="oncallrequest", name="revision", field=models.IntegerField(default=1)),
        migrations.AddField(model_name="oncallrequest", name="mattermost_sent_at", field=models.DateTimeField(null=True)),
        migrations.AddField(model_name="finalexport", name="request_ids", field=models.JSONField(default=list)),
        migrations.AddField(model_name="schedule", name="final_export", field=models.ForeignKey(
            null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="schedules", to="app.finalexport",
        )),
        migrations.RunPython(backfill, migrations.RunPython.noop),
        *[
            migrations.AlterField(model_name=model, name=field, field=models.IntegerField(editable=False))
            for model in ("schedule", "finalexport", "oncallrequest")
            for field in ("period_year", "period_month")
        ],
        migrations.AddConstraint(model_name="oncallrequest", constraint=models.UniqueConstraint(
            fields=("team_id", "period_year", "period_month", "revision"), name="uq_request_period_revision",
        )),
        migrations.AddConstraint(model_name="finalexport", constraint=models.UniqueConstraint(
            fields=("period_year", "period_month", "revision"), name="uq_final_export_revision",
        )),
        migrations.AddIndex(model_name="schedule", index=models.Index(
            fields=("team_id", "period_year", "period_month", "status"), name="ix_schedule_period_status",
        )),
        migrations.AddIndex(model_name="oncallrequest", index=models.Index(
            fields=("period_year", "period_month", "status"), name="ix_request_period_status",
        )),
    ]
