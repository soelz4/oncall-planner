"""Delete a saved package without leaving history behind or losing shared snapshots."""

from app.models import FinalExport, OncallRequest, RequestEvent, Schedule
from app.data_updates import mark_changed


def delete_final_history(item: FinalExport, principal) -> None:
    # The caller holds the reporting-period lock inside a transaction.
    period = {"period_year": item.period_year, "period_month": item.period_month}
    remaining = {}
    for final in FinalExport.objects.filter(**period).exclude(pk=item.pk).order_by("-revision", "-id").values("id", "request_ids"):
        for request_id in final["request_ids"]:
            remaining.setdefault(request_id, final["id"])
    requests = dict(OncallRequest.objects.filter(pk__in=item.request_ids).values_list("team_id", "id"))
    schedules = list(item.schedules.values("id", "team_id"))
    for schedule in schedules:
        surviving_export = remaining.get(requests.get(schedule["team_id"]))
        if surviving_export:
            # Unchanged teams can be included in several packages with one snapshot.
            Schedule.objects.filter(pk=schedule["id"]).update(final_export_id=surviving_export)

    revision = item.revision
    item.delete()  # Cascades to unshared schedules, assignments, notes and files.
    for team_id in {schedule["team_id"] for schedule in schedules}:
        history = Schedule.objects.filter(team_id=team_id, **period)
        if not history.filter(status="submitted").exists():
            previous = history.filter(final_export__isnull=False).order_by("-created_at", "-revision", "-id").values_list("pk", flat=True).first()
            if previous:
                history.filter(pk=previous).update(status="submitted")

    OncallRequest.objects.filter(pk__in=requests.values(), status="completed").exclude(pk__in=remaining).update(status="approved")
    RequestEvent.objects.bulk_create([
        RequestEvent(request_id=request_id, event_type="history_deleted", actor_subject=principal.subject,
                     actor_name=principal.name, note=f"نسخه {revision} تاریخچه ماه حذف شد.")
        for request_id in requests.values()
    ])
    mark_changed("requests", requests.keys())
    mark_changed("history")
