from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection, connections, transaction
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from app.auth import Principal
from app.data_updates import data_versions, mark_changed
from app.models import DataRevision
from app.teams import team_roles, team_users


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def empty_revisions():
    # Data migrations can seed counters; these tests exercise increments from zero.
    DataRevision.objects.all().delete()


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 7, 20))
    monkeypatch.setenv("MATTERMOST_CHANNEL_ID", "channel-id")
    client = APIClient()
    client.force_authenticate(user=Principal("system", frozenset(), frozenset(), is_admin=True))
    return client


def versions(client):
    result = client.get("/api/notifications")
    assert result.status_code == 200
    return result.json()["data_versions"]


def plan():
    users = team_users("cbs")
    return {"team_id": "cbs", "year": 1405, "month": 7, "day": 16, "count": 30, "users": users,
            "holidays": [], "assignments": {role: [users[role][0]] * 30 for role in team_roles("cbs")}}


def test_versions_are_scoped_and_one_metadata_query(monkeypatch):
    for topic in ("requests", "members", "availability", "draft"):
        mark_changed(topic, ["cbs", "crm"])
    mark_changed("history")
    mark_changed("calendar")
    principal = Principal("member", frozenset(), frozenset({"cbs"}))
    with CaptureQueriesContext(connection) as queries:
        result = data_versions(principal)
    assert len(queries) == 1
    assert all("crm" not in value for value in result.values())
    assert result["requests"] == "requests:cbs=1"
    assert result["history"] == "history:=1"
    assert result["calendar"] == "calendar:=1"
    nobody = data_versions(Principal("none", frozenset(), frozenset()))
    assert nobody["requests"] == nobody["history"] == ""
    monkeypatch.setattr("app.data_updates.availability_today", lambda: (1405, 8, 16))
    assert data_versions(principal)["clock"] == "1405/8/16"


def test_request_lifecycle_publishes_committed_changes_only(admin, monkeypatch):
    before = versions(admin)
    response = admin.post("/api/requests", plan(), format="json")
    assert response.status_code == 201
    item = response.json()["id"]
    assert versions(admin)["requests"] != before["requests"]
    assert admin.delete(f"/api/requests/{item}").status_code == 204
    deleted = versions(admin)
    assert admin.delete(f"/api/requests/{item}").status_code == 409
    assert versions(admin) == deleted
    item = admin.post("/api/requests", plan(), format="json").json()["id"]
    assert admin.post(f"/api/requests/{item}/review", {"status": "approved"}, format="json").status_code == 200
    approved = versions(admin)
    assert admin.post("/api/requests/export", {"request_ids": [item]}, format="json").status_code == 200
    assert versions(admin) == approved  # Downloads are reads, even though they use POST.
    monkeypatch.setattr("app.views.send_final_export", lambda **kwargs: {"post_id": "test"})
    assert admin.post("/api/mattermost/send", {"request_ids": [item]}, format="json").status_code == 200
    sent = versions(admin)
    assert sent["requests"] != approved["requests"]
    final = admin.post("/api/requests/finalize", {"request_ids": [item]}, format="json").json()["final_export"]
    saved = versions(admin)
    assert saved["history"] != sent["history"]
    assert saved["requests"] != sent["requests"]
    assert admin.post("/api/requests/finalize", {"request_ids": [item]}, format="json").status_code == 200
    assert versions(admin) == saved
    assert admin.delete(f"/api/final-exports/{final['id']}").status_code == 204
    removed = versions(admin)
    assert removed["history"] != saved["history"] and removed["requests"] != saved["requests"]


def test_calendar_members_availability_and_draft_changes_are_tracked(admin):
    before = versions(admin)
    date = {"year": 1405, "month": 7, "day": 21, "count": 1}
    day = admin.get("/api/calendar", date).json()["days"][0]
    assert admin.put("/api/calendar", {"date": day["jalali"], "is_holiday": not day["is_holiday"]}, format="json").status_code == 200
    assert versions(admin)["calendar"] != before["calendar"]
    body = plan()
    assert admin.put("/api/teams/cbs/draft", body, format="json").status_code == 200
    assert versions(admin)["draft"] != before["draft"]
    payload = {"l1": [{"first_name": "Admin", "last_name": "Test", "email": "admin@test.example", "is_admin": True}]}
    assert admin.put("/api/teams/cbs/members", payload, format="json").status_code == 200
    assert versions(admin)["members"] != before["members"]
    response = admin.post("/api/availability-notes", {"team_id": "cbs", "member_name": "Admin Test", "year": 1405, "month": 7, "day": 21, "description": "Test note"}, format="json")
    assert response.status_code == 201, response.content
    note = response.json()["id"]
    added = versions(admin)
    assert added["availability"] != before["availability"]
    assert admin.delete(f"/api/availability-notes/{note}").status_code == 204
    assert versions(admin)["availability"] != added["availability"]


def test_counters_rollback_with_the_write():
    with pytest.raises(RuntimeError):
        with transaction.atomic():
            mark_changed("requests", ["cbs"])
            raise RuntimeError("rollback")
    assert not DataRevision.objects.exists()


def test_concurrent_first_updates_do_not_lose_increments():
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL concurrency")
    barrier = Barrier(4)
    def change(_):
        try:
            barrier.wait(timeout=10)
            with transaction.atomic():
                mark_changed("requests", ["cbs", "crm"])
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(change, range(4)))
    assert list(DataRevision.objects.order_by("key").values_list("version", flat=True)) == [4, 4]
