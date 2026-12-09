import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor


@pytest.mark.django_db(transaction=True)
def test_existing_history_and_original_bytes_survive_revision_migration(request):
    executor = MigrationExecutor(connection)
    latest = executor.loader.graph.leaf_nodes()
    request.addfinalizer(lambda: MigrationExecutor(connection).migrate(latest))
    old_target = [("app", "0006_schedulenote_optional_schedule")]
    new_target = [("app", "0007_monthly_revisions")]
    executor.migrate(old_target)
    old_apps = executor.loader.project_state(old_target).apps
    old_request = old_apps.get_model("app", "OncallRequest")
    old_schedule = old_apps.get_model("app", "Schedule")
    old_final = old_apps.get_model("app", "FinalExport")
    values = dict(team_id="cbs", year=1404, month=12, day=16, count=29, title="original")
    try:
        first = old_request.objects.create(**values, requester_subject="secretary-import", status="completed", workbook_bytes=b"source-v1")
        second = old_request.objects.create(**values, requester_subject="secretary-import", status="completed", workbook_bytes=b"source-v2")
        previous = old_schedule.objects.create(**values, revision=1, status="superseded", workbook_bytes=b"source-v1")
        current = old_schedule.objects.create(**values, revision=2, workbook_bytes=b"source-v2")
        final = old_final.objects.create(year=1404, month=12, day=16, count=29, title="saved", revision=4, xlsx_bytes=b"original-xlsx", pdf_bytes=b"original-pdf")
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(new_target)
    new_apps = executor.loader.project_state(new_target).apps
    FinalExport = new_apps.get_model("app", "FinalExport")
    OncallRequest = new_apps.get_model("app", "OncallRequest")
    Schedule = new_apps.get_model("app", "Schedule")
    assert list(OncallRequest.objects.order_by("id").values_list("revision", "status", "period_year", "period_month")) == [
        (1, "superseded", 1405, 1), (2, "completed", 1405, 1),
    ]
    assert bytes(OncallRequest.objects.get(pk=first.pk).workbook_bytes) == b"source-v1"
    assert bytes(OncallRequest.objects.get(pk=second.pk).workbook_bytes) == b"source-v2"
    assert Schedule.objects.get(pk=previous.pk).final_export_id is None
    assert Schedule.objects.get(pk=current.pk).final_export_id == final.pk
    saved = FinalExport.objects.get(pk=final.pk)
    assert (saved.revision, saved.period_year, saved.period_month) == (4, 1405, 1)
    assert bytes(saved.xlsx_bytes) == b"original-xlsx"
    assert bytes(saved.pdf_bytes) == b"original-pdf"
