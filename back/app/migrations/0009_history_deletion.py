from collections import defaultdict

from django.db import migrations, models
import django.db.models.deletion


def repair_detached_history(apps, schema_editor):
    """Repair old SET_NULL deletions only when a saved request matches exactly."""
    alias = schema_editor.connection.alias
    Schedule = apps.get_model("app", "Schedule")
    Request = apps.get_model("app", "OncallRequest")
    Final = apps.get_model("app", "FinalExport")
    remaining = {}
    for final in Final.objects.using(alias).order_by("-revision", "-id").values("id", "request_ids"):
        for request_id in final["request_ids"]:
            remaining.setdefault(request_id, final["id"])

    fields = ("role", "position", "jalali_date", "person_name", "is_holiday")
    def signature(item):
        return tuple(sorted(tuple(getattr(row, field) for field in fields) for row in item.assignments.all()))

    def period_key(item):
        return (item.team_id, item.year, item.month, item.day, item.count)

    candidates = defaultdict(list)
    requests = Request.objects.using(alias).filter(
        events__event_type__in=("finalized", "imported"),
    ).distinct().defer("workbook_bytes").prefetch_related("assignments", "events")
    for request in requests:
        saved = request.status == "completed" or any(event.event_type == "finalized" for event in request.events.all())
        candidates[period_key(request)].append((request.pk, signature(request), saved))

    affected = set()
    affected_requests = set()
    detached = Schedule.objects.using(alias).filter(final_export__isnull=True).defer("workbook_bytes").prefetch_related("assignments")
    for schedule in detached:
        rows = signature(schedule)
        matches = [pk for pk, assignments, saved in candidates[period_key(schedule)]
                   if rows and assignments == rows and (saved or schedule.status == "submitted")]
        if not matches:
            continue  # Preserve standalone history and unfinalized source revisions.
        affected.add((schedule.team_id, schedule.period_year, schedule.period_month))
        affected_requests.update(matches)
        surviving = next((remaining[pk] for pk in matches if pk in remaining), None)
        if surviving:
            Schedule.objects.using(alias).filter(pk=schedule.pk).update(final_export_id=surviving)
        else:
            schedule.delete(using=alias)

    for team_id, year, month in affected:
        history = Schedule.objects.using(alias).filter(team_id=team_id, period_year=year, period_month=month)
        if not history.filter(status="submitted").exists():
            previous = history.filter(final_export__isnull=False).order_by("-created_at", "-revision", "-id").values_list("pk", flat=True).first()
            if previous:
                history.filter(pk=previous).update(status="submitted")
    Request.objects.using(alias).filter(pk__in=affected_requests, status="completed").exclude(pk__in=remaining).update(status="approved")


class Migration(migrations.Migration):
    dependencies = [("app", "0008_notifications")]
    operations = [
        migrations.AlterField(
            model_name="schedule", name="final_export",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.CASCADE, related_name="schedules", to="app.finalexport"),
        ),
        migrations.RunPython(repair_detached_history, migrations.RunPython.noop),
    ]
