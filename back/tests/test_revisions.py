from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier

import jdatetime
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection, connections
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import FinalExport, OncallRequest, Schedule
from app.reports import oncall_report
from app.services import build_team_workbook
from app.teams import team_users


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 7, 20))
    monkeypatch.setenv("MATTERMOST_CHANNEL_ID", "channel-id")
    result = APIClient()
    result.force_authenticate(user=Principal("secretary", frozenset(), frozenset(), is_admin=True))
    return result


def plan(team="cbs", *, member=0):
    users = team_users(team)
    return {
        "team_id": team, "year": 1405, "month": 7, "day": 16, "count": 30,
        "users": users, "holidays": [],
        "assignments": {role: [names[member % len(names)]] * 30 if names else [] for role, names in users.items()},
    }


def submit(client, payload=None):
    response = client.post("/api/requests", payload or plan(), format="json")
    assert response.status_code == 201, response.content
    return response.json()


def approve(client, item):
    response = client.post(f"/api/requests/{item['id']}/review", {"status": "approved"}, format="json")
    assert response.status_code == 200, response.content
    return response.json()


def finalize(client, *items):
    response = client.post("/api/requests/finalize", {"request_ids": [item["id"] for item in items]}, format="json")
    assert response.status_code == 200, response.content
    return response.json()


def test_revisions_keep_old_files_and_carry_forward_other_teams(client):
    first = approve(client, submit(client))
    first_final = finalize(client, first)["final_export"]
    old_bytes = client.get(first_final["xlsx_download_url"]).content
    first_schedule = Schedule.objects.get(team_id="cbs")
    other = approve(client, submit(client, plan("crm")))
    second_final = finalize(client, other)["final_export"]
    assert second_final["revision"] == 2
    assert FinalExport.objects.get(pk=second_final["id"]).request_ids == sorted([first["id"], other["id"]])
    assert Schedule.objects.filter(team_id="cbs").count() == 1

    revised = submit(client, plan(member=1))
    assert revised["revision"] == 2
    # A pending correction does not change the approved output or its history.
    assert finalize(client, first)["final_export"]["id"] == second_final["id"]
    approve(client, revised)
    assert OncallRequest.objects.get(pk=first["id"]).status == "superseded"
    third_final = finalize(client, revised)["final_export"]
    assert third_final["revision"] == 3
    assert FinalExport.objects.get(pk=third_final["id"]).request_ids == sorted([revised["id"], other["id"]])
    assert FinalExport.objects.count() == 3
    first_schedule.refresh_from_db()
    assert first_schedule.status == "superseded"
    assert first_schedule.final_export_id == first_final["id"]
    assert client.get(first_final["xlsx_download_url"]).content == old_bytes
    assert client.get(f"/api/schedules/{first_schedule.pk}/export").content == old_bytes
    assert client.get(first["download_url"]).content.startswith(b"PK")
    current = Schedule.objects.get(team_id="cbs", status="submitted")
    assert current.revision == revised["revision"]
    assert current.final_export_id == third_final["id"]
    assert current.assignments.get(role="l1", position=0).person_name == plan(member=1)["assignments"]["l1"][0]
    assert oncall_report(1, team_id="cbs")["totals"]["total"] == 30


def test_finalize_is_idempotent_and_mattermost_works_before_and_after_it(client, monkeypatch):
    sent = []
    monkeypatch.setattr("app.views.send_final_export", lambda **kwargs: sent.append(kwargs) or {"post_id": "test-post"})
    item = approve(client, submit(client))
    body = {"request_ids": [item["id"]]}
    response = client.post("/api/mattermost/send", body, format="json")
    assert response.status_code == 200
    assert OncallRequest.objects.get(pk=item["id"]).status == "approved"
    assert client.get("/api/requests").json()["items"][0]["mattermost_sent_at"] is not None
    final = finalize(client, item)
    assert finalize(client, item)["final_export"]["id"] == final["final_export"]["id"]
    assert Schedule.objects.count() == FinalExport.objects.count() == 1
    assert client.post("/api/mattermost/send", body, format="json").status_code == 200
    assert client.post("/api/requests/export", body, format="json").status_code == 200
    assert len(sent) == 2
    assert sent[0]["pdf_bytes"].startswith(b"%PDF")
    assert list(OncallRequest.objects.get(pk=item["id"]).events.values_list("event_type", flat=True)) == [
        "created", "approved", "mattermost_sent", "finalized", "mattermost_sent",
    ]


def test_stale_versions_cannot_replace_newer_approval_or_be_finalized(client):
    older = submit(client)
    newer = approve(client, submit(client, plan(member=1)))
    assert client.post(f"/api/requests/{older['id']}/review", {"status": "approved"}, format="json").status_code == 409
    for path in ("/api/requests/export", "/api/requests/finalize", "/api/mattermost/send"):
        assert client.post(path, {"request_ids": [older["id"]]}, format="json").status_code == 409
    assert approve(client, newer)["status"] == "approved"
    assert OncallRequest.objects.get(pk=newer["id"]).events.filter(event_type="approved").count() == 1


def test_rejected_revision_does_not_change_approved_plan_and_upload_gets_next_version(client):
    first = approve(client, submit(client))
    second = submit(client, plan(member=1))
    assert client.post(f"/api/requests/{second['id']}/review", {"status": "rejected", "explanation": "اصلاح شود"}, format="json").status_code == 200
    workbook = build_team_workbook(OncallRequest.objects.get(pk=first["id"]))
    response = client.post("/api/requests/upload", {
        "team_id": "cbs", "year": 1405, "month": 7, "day": 16, "count": 30,
        "workbook": SimpleUploadedFile("plan.xlsx", workbook),
    }, format="multipart")
    assert response.status_code == 201, response.content
    assert response.json()["revision"] == 3
    assert OncallRequest.objects.get(pk=first["id"]).status == "approved"


@pytest.mark.parametrize("today, closed", [
    ((1405, 8, 15), False), ((1405, 8, 16), True),
    ((1405, 12, 29), True), ((1406, 1, 1), True),
])
def test_submission_closes_after_reporting_period_final_day(client, monkeypatch, today, closed):
    monkeypatch.setattr("app.services.availability_today", lambda: today)
    response = client.post("/api/requests", plan(), format="json")
    assert response.status_code == (409 if closed else 201)
    calendar = client.get("/api/calendar", {"year": 1405, "month": 7, "day": 16, "count": 30}).json()
    assert calendar["submission_closed"] is closed


def test_all_write_routes_close_but_archived_downloads_remain_available(client, monkeypatch):
    item = approve(client, submit(client))
    final = finalize(client, item)["final_export"]
    pending = submit(client, plan(member=1))
    workbook = build_team_workbook(OncallRequest.objects.get(pk=item["id"]))
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 8, 16))
    body = {"request_ids": [item["id"]]}
    for path, payload in (
        ("/api/requests", plan()), ("/api/schedules", plan()),
        (f"/api/requests/{pending['id']}/review", {"status": "approved"}),
        ("/api/requests/finalize", body), ("/api/mattermost/send", body),
    ):
        assert client.post(path, payload, format="json").status_code == 409
    response = client.post("/api/requests/upload", {
        "team_id": "cbs", "year": 1405, "month": 7, "day": 16, "count": 30,
        "workbook": SimpleUploadedFile("plan.xlsx", workbook),
    }, format="multipart")
    assert response.status_code == 409
    assert client.get(item["download_url"]).content.startswith(b"PK")
    assert client.get(final["xlsx_download_url"]).content.startswith(b"PK")
    assert client.get(final["pdf_download_url"]).content.startswith(b"%PDF")


def test_tehran_midnight_closes_the_period(client, monkeypatch):
    # Remove the fixture's clock override to exercise the real local-date path.
    from app import services
    monkeypatch.undo()
    for instant, closed in (
        (datetime(2026, 11, 6, 20, 29, tzinfo=UTC), False),
        (datetime(2026, 11, 6, 20, 30, tzinfo=UTC), True),
    ):
        assert jdatetime.date.fromgregorian(date=instant.astimezone(services.timezone.get_current_timezone()).date()).month == 8
        monkeypatch.setattr(services.timezone, "now", lambda: instant)
        assert services.submission_closed(1405, 8) is closed


def test_history_filters_include_older_months_and_all_their_revisions(client):
    for revision in range(1, 103):
        FinalExport.objects.create(year=1405, month=7, day=16, count=30,
            title="new", revision=revision, xlsx_bytes=b"xlsx", pdf_bytes=b"pdf")
    older = FinalExport.objects.create(year=1404, month=12, day=16, count=29,
        title="old", xlsx_bytes=b"original-xlsx", pdf_bytes=b"original-pdf")
    index = client.get("/api/final-exports").json()
    assert len(index["items"]) == 100
    assert index["periods"] == [{"period_year": 1405, "period_month": 8}, {"period_year": 1405, "period_month": 1}]
    selected = client.get("/api/final-exports", {"period_year": 1405, "period_month": 8}).json()
    assert len(selected["items"]) == 102
    assert [item["revision"] for item in selected["items"]] == list(range(102, 0, -1))
    old_month = client.get("/api/final-exports", {"period_year": 1405, "period_month": 1}).json()
    assert [item["id"] for item in old_month["items"]] == [older.pk]
    assert client.get("/api/final-exports", {"period_year": 1405}).status_code == 422


def test_first_revisions_and_finalize_are_serialized_on_postgres(client):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL transaction locks")
    def run_concurrently(path, body, count=3):
        barrier = Barrier(count)
        def call(_):
            api = APIClient()
            api.force_authenticate(user=Principal("concurrent", frozenset(), frozenset(), is_admin=True))
            try:
                barrier.wait(timeout=10)
                response = api.post(path, body, format="json")
                assert response.status_code in (200, 201), response.content
                return response.json()
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=count) as executor:
            return list(executor.map(call, range(count)))
    created = run_concurrently("/api/requests", plan())
    assert sorted(item["revision"] for item in created) == [1, 2, 3]
    latest = approve(client, max(created, key=lambda item: item["revision"]))
    finals = run_concurrently("/api/requests/finalize", {"request_ids": [latest["id"]]})
    assert len({result["final_export"]["id"] for result in finals}) == 1
    assert Schedule.objects.count() == FinalExport.objects.count() == 1
