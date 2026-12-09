from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from django.db import connection, connections
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import FinalExport, OncallRequest, Schedule, TeamMember
from app.teams import team_users


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def identities():
    email = "team-admin@example.test"
    TeamMember.objects.create(team_id="cbs", role="l1", first_name="Team Admin", email=email, is_admin=True)
    return {
        "system": Principal("system", frozenset(), frozenset(), is_admin=True),
        "team": Principal("team", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email=email),
        "member": Principal("member", frozenset({"G-CBS-IMS"}), frozenset({"cbs"})),
        "other": Principal("other", frozenset({"G-CRM-IMS"}), frozenset({"crm"})),
    }


def client_for(principal):
    client = APIClient()
    client.force_authenticate(user=principal)
    return client


def request_record(status="pending"):
    return OncallRequest.objects.create(team_id="cbs", requester_subject="team",
        year=1499, month=7, day=16, count=30, title="plan", status=status)


@pytest.mark.parametrize("status", ["pending", "approved", "rejected", "completed", "deleted", "superseded"])
@pytest.mark.parametrize("role", ["system", "team", "member", "other"])
def test_only_authorized_pending_requests_can_be_deleted(identities, status, role):
    item = request_record(status)
    response = client_for(identities[role]).delete(f"/api/requests/{item.pk}")
    expected = 403 if role in ("member", "other") else 204 if status == "pending" else 409
    assert response.status_code == expected
    item.refresh_from_db()
    if expected == 204:
        assert item.status == "deleted"
        assert item.deleted_by == identities[role].subject
        assert item.events.filter(event_type="deleted").count() == 1
    else:
        assert item.status == status
        assert not item.events.exists()


def test_repeat_delete_preserves_the_original_audit_event(identities):
    item = request_record()
    client = client_for(identities["team"])
    assert client.delete(f"/api/requests/{item.pk}").status_code == 204
    assert client.delete(f"/api/requests/{item.pk}").status_code == 409
    assert item.events.filter(event_type="deleted").count() == 1


def test_team_history_is_the_same_total_history_saved_by_system_admin(identities):
    first = FinalExport.objects.create(year=1499, month=7, day=16, count=30,
        title="total v1", revision=1, xlsx_bytes=b"all-teams-v1", pdf_bytes=b"pdf-v1")
    second = FinalExport.objects.create(year=1499, month=7, day=16, count=30,
        title="total v2", revision=2, xlsx_bytes=b"all-teams-v2", pdf_bytes=b"pdf-v2")
    # Even a team whose own schedule did not change sees the new total package.
    Schedule.objects.create(team_id="cbs", year=1499, month=7, day=16, count=30,
        title="team only", workbook_bytes=b"team-only", final_export=first)
    admin = client_for(identities["system"])
    admin_items = admin.get("/api/final-exports").json()["items"]
    for role in ("team", "member"):
        client = client_for(identities[role])
        listing = client.get("/api/final-exports", {"team_id": "cbs"})
        assert listing.status_code == 200
        items = listing.json()["items"]
        assert [item["id"] for item in items] == [item["id"] for item in admin_items] == [second.pk, first.pk]
        assert client.get(items[0]["xlsx_download_url"]).content == b"all-teams-v2"
        assert client.get(items[1]["pdf_download_url"]).content == b"pdf-v1"
        assert client.get(items[0]["xlsx_download_url"].replace("team_id=cbs", "team_id=crm")).status_code == 403
        assert client.get("/api/final-exports").status_code == 403
        for suffix in ("", "/xlsx", "/pdf"):
            assert client.delete(f"/api/final-exports/{second.pk}{suffix}?team_id=cbs").status_code == 403
    assert admin.delete(f"/api/final-exports/{second.pk}").status_code == 204
    assert [item["id"] for item in client_for(identities["team"]).get("/api/final-exports?team_id=cbs").json()["items"]] == [first.pk]


def test_standalone_history_cannot_be_deleted_and_teams_cannot_bypass_review(identities):
    schedule = Schedule.objects.create(team_id="cbs", year=1499, month=7, day=16, count=30, title="saved")
    for principal in identities.values():
        client = client_for(principal)
        assert client.delete(f"/api/schedules/{schedule.pk}").status_code == 405
        assert client.delete(f"/api/schedules/{schedule.pk}/export").status_code == 405
    users = team_users("cbs")
    client = client_for(identities["team"])
    response = client.post("/api/schedules", {
        "team_id": "cbs", "year": 1499, "month": 7, "day": 16, "count": 30,
        "users": users, "holidays": [], "assignments": {"l1": [users["l1"][0]] * 30},
    }, format="json")
    assert response.status_code == 403
    assert Schedule.objects.filter(pk=schedule.pk).exists()


def test_review_and_team_deletion_are_serialized_on_postgres(identities):
    if connection.vendor != "postgresql":
        pytest.skip("Requires PostgreSQL transaction locks")
    item = request_record()
    barrier = Barrier(2)
    def act(action):
        client = client_for(identities["team" if action == "delete" else "system"])
        try:
            barrier.wait(timeout=10)
            response = client.delete(f"/api/requests/{item.pk}") if action == "delete" else client.post(
                f"/api/requests/{item.pk}/review", {"status": "approved"}, format="json")
            return response.status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=2) as executor:
        deleted, approved = list(executor.map(act, ("delete", "approve")))
    assert (deleted, approved) in ((204, 409), (409, 200))
    item.refresh_from_db()
    assert item.status in ("deleted", "approved")
    assert item.events.count() == 1
