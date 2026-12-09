from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from itertools import permutations
from threading import Barrier
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection, connections
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, FinalExport, OncallRequest, RequestEvent, Schedule, RequestAssignment, ScheduleDraft, ScheduleNote
from app.services import history_context
from app.teams import team_users


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 7, 20))
    client = APIClient()
    client.force_authenticate(user=Principal("secretary", frozenset(), frozenset(), is_admin=True))
    return client


def approved(admin, team="cbs", member=0):
    users = team_users(team)
    body = {"team_id": team, "year": 1405, "month": 7, "day": 16, "count": 30,
            "users": users, "holidays": [],
            "assignments": {role: [names[member % len(names)]] * 30 if names else [] for role, names in users.items()}}
    response = admin.post("/api/requests", body, format="json")
    assert response.status_code == 201, response.content
    item = response.json()
    assert admin.post(f"/api/requests/{item['id']}/review", {"status": "approved"}, format="json").status_code == 200
    return item["id"]


def finalized(admin, request_id):
    response = admin.post("/api/requests/finalize", {"request_ids": [request_id]}, format="json")
    assert response.status_code == 200, response.content
    return response.json()["final_export"]


def report(admin, team=None):
    path = f"/api/teams/{team}/report" if team else "/api/reports/oncall"
    response = admin.get(path)
    assert response.status_code == 200
    return response.json()


def repair():
    import_module("app.migrations.0009_history_deletion").repair_detached_history(apps, SimpleNamespace(connection=connection))


def test_delete_removes_saved_data_everywhere_and_allows_resaving(admin):
    request_id = approved(admin)
    final = finalized(admin, request_id)
    schedule = Schedule.objects.get()
    ScheduleNote.objects.create(schedule=schedule, code="fairness", message="saved note")
    marker = ScheduleNote.objects.create(code="import-marker", message="keep")
    draft = ScheduleDraft.objects.get(team_id="cbs", year=1405, month=7, day=16)
    assert report(admin)["totals"]["total"] == 30
    assert history_context({"team_id": "cbs", "year": 1405, "month": 8, "day": 16})[0]
    assert admin.delete(f"/api/final-exports/{final['id']}").status_code == 204
    assert not FinalExport.objects.exists()
    assert not Schedule.objects.exists()
    assert not Assignment.objects.exists()
    assert list(ScheduleNote.objects.values_list("pk", flat=True)) == [marker.pk]
    assert ScheduleDraft.objects.filter(pk=draft.pk).exists()
    for team in (None, "cbs"):
        result = report(admin, team)
        assert result["totals"]["total"] == 0
        assert result["periods"] == []
    assert history_context({"team_id": "cbs", "year": 1405, "month": 8, "day": 16}) == ([], [])
    assert admin.get("/api/final-exports?team_id=cbs").json()["items"] == []
    assert admin.get("/api/schedules?team_id=cbs").json()["items"] == []
    for path in (final["xlsx_download_url"], final["pdf_download_url"], f"/api/schedules/{schedule.pk}/export"):
        assert admin.get(path).status_code == 404
    request = OncallRequest.objects.get(pk=request_id)
    assert request.status == "approved"
    assert request.assignments.count() == 30
    assert request.events.filter(event_type="history_deleted").count() == 1
    assert admin.delete(f"/api/final-exports/{final['id']}").status_code == 404
    finalized(admin, request_id)
    assert Schedule.objects.count() == 1
    assert report(admin)["totals"]["total"] == 30


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_deleting_versions_in_any_order_preserves_only_surviving_snapshots(admin, order):
    first = approved(admin)
    finals = [finalized(admin, first)]
    other = approved(admin, "crm")
    finals.append(finalized(admin, other))
    latest = approved(admin, member=1)
    finals.append(finalized(admin, latest))
    versions = [{"cbs": first}, {"cbs": first, "crm": other}, {"cbs": latest, "crm": other}]
    remaining = set(range(3))
    for index in order:
        assert admin.delete(f"/api/final-exports/{finals[index]['id']}").status_code == 204
        remaining.remove(index)
        expected = {}
        for version in sorted(remaining):
            expected.update(versions[version])
        assert set(Schedule.objects.filter(status="submitted").values_list("team_id", flat=True)) == set(expected)
        assert not Schedule.objects.filter(final_export__isnull=True).exists()
        assert report(admin)["totals"]["total"] == 30 * len(expected)
        for team, request_id in expected.items():
            current = Schedule.objects.get(team_id=team, status="submitted")
            source = OncallRequest.objects.get(pk=request_id)
            assert current.assignments.get(role="l1", position=0).person_name == source.assignments.get(role="l1", position=0).person_name
            assert request_id in current.final_export.request_ids
        included = {request_id for version in remaining for request_id in versions[version].values()}
        for request in OncallRequest.objects.filter(status="completed"):
            assert request.pk in included
    assert not Schedule.objects.exists()
    assert not Assignment.objects.exists()


def test_deletion_rolls_back_if_any_step_fails(admin, monkeypatch):
    final = finalized(admin, approved(admin))
    schedule_id = Schedule.objects.get().pk
    def fail(*args, **kwargs):
        raise RuntimeError("audit failure")
    monkeypatch.setattr(RequestEvent.objects, "bulk_create", fail)
    with pytest.raises(RuntimeError, match="audit failure"):
        admin.delete(f"/api/final-exports/{final['id']}")
    assert FinalExport.objects.filter(pk=final["id"]).exists()
    assert Schedule.objects.get(pk=schedule_id).status == "submitted"
    assert Assignment.objects.count() == 30
    assert OncallRequest.objects.get().status == "completed"


def test_repair_previous_deletion_relinks_shared_history_then_removes_unshared_data(admin):
    first = approved(admin)
    original = finalized(admin, first)
    other = approved(admin, "crm")
    surviving = finalized(admin, other)
    Schedule.objects.filter(final_export_id=original["id"]).update(final_export=None)
    FinalExport.objects.filter(pk=original["id"]).delete()
    repair()
    assert Schedule.objects.get(team_id="cbs").final_export_id == surviving["id"]
    assert report(admin)["totals"]["total"] == 60
    Schedule.objects.all().update(final_export=None)
    FinalExport.objects.all().delete()
    repair()
    repair()  # Safe to rerun.
    assert not Schedule.objects.exists()
    assert not Assignment.objects.exists()
    assert set(OncallRequest.objects.values_list("status", flat=True)) == {"approved"}


def test_repair_imported_history_preserves_other_months_and_unfinalized_sources():
    untouched = Schedule.objects.create(team_id="cbs", year=1405, month=6, day=16, count=1, title="Earlier month")
    period = {"year": 1405, "month": 7, "day": 16, "count": 1}
    source = Schedule.objects.create(**period, team_id="cbs", title="Original", status="superseded")
    final = FinalExport.objects.create(**period, title="Saved", xlsx_bytes=b"", pdf_bytes=b"")
    saved = Schedule.objects.create(**period, team_id="cbs", title="Saved", revision=2, final_export=final)
    request = OncallRequest.objects.create(**period, team_id="cbs", title="Saved", status="completed")
    RequestEvent.objects.create(request=request, event_type="imported")
    shift = {"role": "l1", "position": 0, "jalali_date": "1405/07/16", "person_name": "Example Member"}
    Assignment.objects.create(schedule=saved, **shift)
    Assignment.objects.create(schedule=source, **{**shift, "person_name": "Earlier Member"})
    RequestAssignment.objects.create(request=request, **shift)

    final.schedules.update(final_export=None)
    final.delete()
    repair()
    assert set(Schedule.objects.values_list("pk", flat=True)) == {untouched.pk, source.pk}


def test_delete_and_finalize_share_the_postgres_period_lock(admin):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL transaction locks")
    request_id = approved(admin)
    final = finalized(admin, request_id)
    barrier = Barrier(2)
    def run(delete):
        client = APIClient()
        client.force_authenticate(user=Principal("secretary", frozenset(), frozenset(), is_admin=True))
        try:
            barrier.wait(timeout=10)
            response = client.delete(f"/api/final-exports/{final['id']}") if delete else client.post(
                "/api/requests/finalize", {"request_ids": [request_id]}, format="json")
            assert response.status_code == (204 if delete else 200), response.content
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(run, (True, False)))
    assert Schedule.objects.count() == FinalExport.objects.count()
    assert not Schedule.objects.filter(final_export__isnull=True).exists()
    assert OncallRequest.objects.get(pk=request_id).status == ("completed" if FinalExport.objects.exists() else "approved")
