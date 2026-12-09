import pytest
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, CalendarHolidayOverride, Schedule, ScheduleDraft, TeamMember
from app.scheduler import HistoryShift, role_history_notes
from app.teams import team_users


def test_shared_notes_include_every_member_and_actual_current_holiday_counts():
    names = [f"عضو {index}" for index in range(12)]
    previous = [HistoryShift("l1", name, "1405/07/17", True) for name in names for _ in range(3)]
    notes = role_history_notes("L1", names, names, ["1405/07/18"] * len(names), set(), previous)

    assert len(notes) > 8
    assert any(note.startswith("نمونه برنامه قبلی L1") for note in notes)
    assert all(any(name in note and "سهم این دوره: 0 روز پایان‌هفته" in note for note in notes) for name in names)
    assert not any("سهم تعطیلات او محدود شد" in note for note in notes)


@pytest.fixture
def client(db):
    result = APIClient()
    result.force_authenticate(user=Principal("admin", frozenset(), frozenset(), is_admin=True))
    return result


def plan(client, team="cbs"):
    payload = {"team_id": team, "year":1499, "month":7, "day":16, "count":6, "users":team_users(team)}
    calendar = client.get("/api/calendar", {key: payload[key] for key in ("year", "month", "day", "count")}).json()
    payload["holidays"] = calendar["holidays"]
    suggestion = client.post("/api/schedules/suggest", payload, format="json")
    assert suggestion.status_code == 200
    return {**payload, **suggestion.json()}


@pytest.mark.parametrize("team", ["infra", "db", "cm", "cbs", "crm", "siebel"])
def test_all_teams_have_os_style_history_details_and_persist_exact_notes(client, monkeypatch, team):
    name = team_users(team)["l1"][0]
    history = Schedule.objects.create(team_id=team, year=1499, month=6, day=16, count=12, title="قبلی")
    Assignment.objects.bulk_create([
        Assignment(schedule=history, role="l1", position=i, jalali_date=f"1499/06/{i + 16:02d}", person_name=name, is_holiday=True)
        for i in range(12)
    ])
    payload = plan(client, team)
    text = " ".join(payload["notes"])
    assert "سابقه مورد استفاده: ۱ برنامه ماهانه" in text
    assert "نمونه برنامه قبلی L1" in text
    assert f"{name} در آخرین برنامه 12 روز" in text
    if team == "db":
        assert "برای شکستن تساوی" in text
    saved = client.put(f"/api/teams/{team}/draft", payload, format="json")
    assert saved.status_code == 200, saved.json()
    assert saved.json()["notes"] == payload["notes"]
    monkeypatch.setattr("app.services.build_suggestion", lambda *_: pytest.fail("Loading saved notes must not schedule again"))
    client.force_authenticate(user=Principal("reader", frozenset(), frozenset({team})))
    response = client.get(f"/api/teams/{team}/draft", payload)
    assert response.status_code == 200
    assert response.json()["assignments"] == payload["assignments"]
    assert response.json()["notes"] == payload["notes"]


def test_manual_and_incomplete_plans_never_restore_generated_notes(client):
    payload = plan(client)
    assert client.put("/api/teams/cbs/draft", payload, format="json").status_code == 200
    manual = {**payload, "notes": []}
    assert client.put("/api/teams/cbs/draft", manual, format="json").json()["notes"] == []
    assert client.get("/api/teams/cbs/draft", payload).json()["notes"] == []
    payload["assignments"]["l1"][0] = ""
    assert client.put("/api/teams/cbs/draft", payload, format="json").json()["notes"] == []
    assert ScheduleDraft.objects.get(team_id="cbs").distribution_notes == {}


def test_notes_are_hidden_if_saved_holiday_context_or_period_changes(client):
    payload = plan(client)
    assert client.put("/api/teams/cbs/draft", payload, format="json").status_code == 200
    assert client.get("/api/teams/cbs/draft", {**payload, "count":1}).json()["notes"] == []
    date = "1499/07/16"
    CalendarHolidayOverride.objects.create(jalali_date=date, is_holiday=date not in payload["holidays"])
    assert client.get("/api/teams/cbs/draft", payload).json()["notes"] == []


def test_removed_member_invalidates_notes_and_regular_users_cannot_write(client):
    for name in ("الف", "ب"):
        TeamMember.objects.create(team_id="cbs", role="l1", first_name=name)
    payload = plan(client)
    assert client.put("/api/teams/cbs/draft", payload, format="json").status_code == 200
    TeamMember.objects.filter(team_id="cbs", first_name="الف").delete()
    result = client.get("/api/teams/cbs/draft", payload).json()
    assert "" in result["assignments"]["l1"]
    assert result["notes"] == []
    client.force_authenticate(user=Principal("reader", frozenset(), frozenset({"cbs"})))
    assert client.put("/api/teams/cbs/draft", payload, format="json").status_code == 403
    assert client.get("/api/teams/db/draft", payload).status_code == 403
