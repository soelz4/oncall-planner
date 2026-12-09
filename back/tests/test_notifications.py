from datetime import datetime, timedelta, timezone as dt_timezone
from urllib.parse import parse_qs, urlsplit

import jdatetime
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import NotificationState, OncallRequest, RequestEvent, TeamMember


pytestmark = pytest.mark.django_db


def client(subject="team", teams=("cbs",), admin=False):
    value = APIClient()
    value.force_authenticate(user=Principal(subject, frozenset(), frozenset(teams),
        is_admin=admin, email=f"{subject}@test.example"))
    return value


@pytest.fixture(autouse=True)
def team_admin(monkeypatch):
    TeamMember.objects.create(team_id="cbs", role="l1", first_name="Admin", email="team@test.example", is_admin=True)
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1405, 8, 9))


def plan(team="cbs", status="pending", revision=1, year=1405, month=7):
    return OncallRequest.objects.create(team_id=team, requester_subject="team",
        year=year, month=month, day=16, count=30, title="Plan", status=status, revision=revision)


def event(item, kind="created", actor="team", note=""):
    return RequestEvent.objects.create(request=item, event_type=kind, actor_subject=actor, note=note)


def inbox(api=None):
    response = (api or client()).get("/api/notifications")
    assert response.status_code == 200
    assert response["Cache-Control"] == "no-store, private"
    return response.json()


def read(api, snapshot):
    return api.post("/api/notifications", {
        "through_event_id": snapshot["latest_event_id"], "reminder_day": snapshot["reminder_day"],
    }, format="json")


def test_role_scoped_events_and_links_exclude_imports_and_other_teams():
    own, other = plan(), plan("crm")
    own_events = [event(own, kind, actor="system", note="Fix the shift") for kind in
        ("created", "approved", "rejected", "finalized", "mattermost_sent", "deleted", "superseded", "imported")]
    other_created = event(other)
    team = inbox()
    assert {item["id"] for item in team["items"]} == {f"event:{e.pk}" for e in own_events[:5]}
    assert team["unread_count"] == 5
    rejected = next(item for item in team["items"] if item["event_id"] == own_events[2].pk)
    assert "Fix the shift" in rejected["body"]
    query = parse_qs(urlsplit(rejected["href"]).query)
    assert query["team"] == ["cbs"] and query["request"] == [str(own.pk)] and query["tab"] == ["requests"]
    assert query["year"] == ["1405"] and query["month"] == ["7"]
    system = inbox(client("system", admin=True))
    assert {item["event_id"] for item in system["items"]} == {own_events[0].pk, own_events[5].pk, other_created.pk}
    assert all(item["href"].startswith("/admin?") for item in system["items"])
    assert inbox(client("member"))["items"] == []
    assert inbox(client("team", teams=("crm",)))["items"] == []
    assert client("member").get("/api/notifications?team_id=cbs&subject=team").json()["items"] == []


def test_multi_team_admin_and_permission_revocation():
    TeamMember.objects.create(team_id="crm", role="l1", first_name="Admin", email="team@test.example", is_admin=True)
    for team in ("cbs", "crm", "db"):
        event(plan(team), "approved", "system")
    api = client(teams=("cbs", "crm", "db"))
    assert inbox(api)["unread_count"] == 2
    TeamMember.objects.filter(team_id="cbs").update(is_admin=False)
    assert inbox(api)["unread_count"] == 1


def test_first_load_does_not_create_state_and_read_is_user_specific_and_monotonic():
    item = plan()
    first = event(item)
    api = client()
    snapshot = inbox(api)
    assert not NotificationState.objects.exists()
    second = event(item, "approved", "system")
    assert read(api, snapshot).status_code == 204
    result = inbox(api)
    assert result["unread_count"] == 1
    assert {item["event_id"] for item in result["items"] if item["unread"]} == {second.pk}
    assert read(api, result).status_code == 204
    assert read(api, snapshot).status_code == 204
    assert inbox(api)["unread_count"] == 0
    assert inbox(client("system", admin=True))["unread_count"] == 1
    assert first.pk < NotificationState.objects.get(subject="team").read_event_id == second.pk


def test_only_recent_events_are_listed_and_payload_is_bounded_without_binary_queries():
    item = plan()
    old = event(item)
    RequestEvent.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=31))
    RequestEvent.objects.bulk_create([RequestEvent(request=item, event_type="approved") for _ in range(60)])
    with CaptureQueriesContext(connection) as queries:
        result = inbox()
    assert len(result["items"]) == 50 and result["unread_count"] == 60
    assert len(queries) <= 6  # One bounded query for all data-change counters.
    assert all("workbook_bytes" not in q["sql"] and "oncall_request_assignments" not in q["sql"] for q in queries)
    assert read(client(), result).status_code == 204
    assert inbox()["unread_count"] == 0


@pytest.mark.parametrize("day,expected", [(9, False), (10, True), (14, True), (15, True), (16, False), (30, False)])
def test_reminders_only_on_persian_days_10_through_15(monkeypatch, day, expected):
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1405, 8, day))
    result = inbox()
    assert bool(result["items"]) is expected
    assert result["unread_count"] == int(expected)
    assert inbox(client("system", admin=True))["items"] == []
    assert inbox(client("member"))["items"] == []
    if expected:
        reminder = result["items"][0]
        assert reminder["id"] == f"reminder:1405-08-{day:02d}"
        assert ("آخرین روز" in reminder["title"]) is (day == 15)
        query = parse_qs(urlsplit(reminder["href"]).query)
        assert query["month"] == ["7"] and query["count"] == ["30"]


@pytest.mark.parametrize("status,expected", [("pending", False), ("approved", False), ("completed", False),
    ("rejected", True), ("deleted", True), ("superseded", True)])
def test_reminders_stop_after_submission_but_return_if_no_active_plan(monkeypatch, status, expected):
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1405, 8, 10))
    plan(status=status)
    assert bool(inbox()["reminder_day"]) is expected


def test_older_approval_counts_while_correction_is_rejected(monkeypatch):
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1405, 8, 10))
    plan(status="approved")
    plan(status="rejected", revision=2)
    assert inbox()["reminder_day"] == ""


def test_daily_reminder_acknowledgment_and_new_year_link(monkeypatch):
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1406, 1, 10))
    api = client()
    snapshot = inbox(api)
    query = parse_qs(urlsplit(snapshot["items"][0]["href"]).query)
    assert query["year"] == ["1405"] and query["month"] == ["12"] and query["count"] == ["29"]
    assert read(api, snapshot).status_code == 204
    assert inbox(api)["unread_count"] == 0
    monkeypatch.setattr("app.notifications.availability_today", lambda: (1406, 1, 11))
    assert inbox(api)["unread_count"] == 1
    assert read(api, snapshot).status_code == 204  # yesterday cannot dismiss today
    assert inbox(api)["unread_count"] == 1
    future = {**inbox(api), "reminder_day": "1499-12-15"}
    assert read(api, future).status_code == 204
    assert inbox(api)["unread_count"] == 1


def test_reminder_uses_tehran_midnight(monkeypatch):
    from app.services import availability_today
    monkeypatch.setattr("app.notifications.availability_today", availability_today)
    date = jdatetime.date(1405, 8, 10).togregorian()
    midnight = datetime(date.year, date.month, date.day, tzinfo=dt_timezone.utc) - timedelta(hours=3, minutes=30)
    monkeypatch.setattr("django.utils.timezone.now", lambda: midnight - timedelta(seconds=1))
    assert inbox()["reminder_day"] == ""
    monkeypatch.setattr("django.utils.timezone.now", lambda: midnight)
    assert inbox()["reminder_day"] == "1405-08-10"


def test_own_actions_are_in_inbox_but_not_browser_alerts_and_revisions_have_clear_titles():
    item = plan(revision=2)
    event(item)
    assert inbox()["items"][0]["notify"] is False
    assert inbox(client("system", admin=True))["items"][0]["title"] == "نسخه اصلاح‌شده دریافت شد"


@pytest.mark.parametrize("payload", [{}, {"through_event_id": -1}, {"through_event_id": "bad"}, {"through_event_id": 2**63}])
def test_invalid_read_cursor_does_not_change_state(payload):
    assert client().post("/api/notifications", payload, format="json").status_code == 400
    assert not NotificationState.objects.exists()


def test_notification_api_requires_login():
    api = APIClient()
    assert api.get("/api/notifications").status_code == 401
    assert api.post("/api/notifications", {}, format="json").status_code == 401
