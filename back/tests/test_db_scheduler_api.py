from itertools import groupby

import pytest
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, AvailabilityNote, Schedule, ScheduleDraft, TeamMember
from app.teams import team_users


pytestmark = pytest.mark.django_db


def payload(team="db", count=30):
    return {
        "team_id": team, "year": 1499, "month": 8, "day": 16, "count": count,
        "holidays": [], "users": team_users(team),
    }


@pytest.fixture
def client():
    result = APIClient()
    result.force_authenticate(user=Principal("system-admin", frozenset(), frozenset(), is_admin=True))
    return result


@pytest.mark.parametrize("team", ["db", "infra", "cm", "cbs", "crm", "siebel"])
def test_only_db_api_dispatches_to_db_policy(client, team):
    response = client.post("/api/schedules/suggest", payload(team), format="json")

    assert response.status_code == 200
    data = response.json()
    assert ("الگوی DB" in " ".join(data["notes"])) is (team == "db")
    assert response.headers["Cache-Control"] == "no-store"
    if team == "db":
        assert all(left != right for left, right in zip(data["assignments"]["l1"], data["assignments"]["l1"][1:]))
        assert [len(list(block)) for _, block in groupby(data["assignments"]["l2"])] == [7] * 4 + [1, 1]
    else:
        for role, names in team_users(team).items():
            assert len(list(groupby(data["assignments"].get(role, [])))) == len(names)
    assert not Schedule.objects.exists()
    assert not ScheduleDraft.objects.exists()


def test_db_uses_configured_members_and_stored_reservations(client):
    for role, names in {"l1": ["الف", "ب", "پ"], "l2": ["ت", "ث"]}.items():
        for name in names:
            TeamMember.objects.create(team_id="db", role=role, first_name=name)
    AvailabilityNote.objects.create(
        team_id="db", member_name="الف", year=1499, month=8, day=16, description="آزمایش",
    )
    AvailabilityNote.objects.create(
        team_id="db", member_name="ت", year=1499, month=8, day=17, description="آزمایش",
    )

    response = client.post("/api/schedules/suggest", payload(count=10), format="json")

    assert response.status_code == 200
    assignments = response.json()["assignments"]
    assert set(assignments["l1"]) == {"الف", "ب", "پ"}
    assert set(assignments["l2"]) == {"ت", "ث"}
    assert assignments["l1"][0] != "الف"
    assert assignments["l2"][1] != "ت"
    assert TeamMember.objects.filter(team_id="db").count() == 5


def test_db_history_remains_team_scoped_latest_revision_and_six_months(client):
    name = team_users("db")["l1"][0]
    for month in range(1, 8):
        schedule = Schedule.objects.create(team_id="db", year=1499, month=month, day=16, count=1, title="سابقه")
        Assignment.objects.create(schedule=schedule, role="l1", position=0, jalali_date=f"1499/{month:02d}/16", person_name=name)
    latest = Schedule.objects.create(team_id="db", year=1499, month=7, day=16, count=1, revision=2, title="آخرین نسخه")
    Assignment.objects.create(schedule=latest, role="l1", position=0, jalali_date="1499/07/16", person_name=name, is_holiday=True)
    foreign = Schedule.objects.create(team_id="infra", year=1499, month=7, day=16, count=1, title="تیم دیگر")
    Assignment.objects.create(schedule=foreign, role="l1", position=0, jalali_date="1499/07/16", person_name=name, is_holiday=True)

    response = client.post("/api/schedules/suggest", payload(count=1), format="json")

    assert response.status_code == 200
    notes = " ".join(response.json()["notes"])
    assert "۶ برنامه ماهانه از پنجره حداکثر ۶ برنامه" in notes
    assert f"{name} — مجموع سابقه و پیشنهاد: 1 تعطیل، 5 عادی، 6 کل" in notes
    assert Schedule.objects.count() == 9


def test_db_regular_user_can_read_notes_but_cannot_autofill_or_access_other_teams(client):
    principal = Principal("regular", frozenset({"G-DB-IMS"}), frozenset({"db"}), email="db@test.example")
    client.force_authenticate(user=principal)

    assert client.post("/api/schedules/suggest", payload(), format="json").status_code == 403
    insights = client.post("/api/schedules/insights", payload(), format="json")
    assert insights.status_code == 200
    assert "assignments" not in insights.json()
    assert "الگوی DB" in " ".join(insights.json()["notes"])
    assert client.post("/api/schedules/insights", payload("infra"), format="json").status_code == 403


def test_email_matched_db_admin_can_autofill_only_own_team(client):
    email = "db.admin@test.example"
    TeamMember.objects.create(team_id="db", role="l1", first_name="DB Admin", email=email, is_admin=True)
    principal = Principal("team-admin", frozenset({"G-DB-IMS"}), frozenset({"db"}), email=email.upper())
    client.force_authenticate(user=principal)

    assert client.post("/api/schedules/suggest", payload(), format="json").status_code == 200
    assert client.post("/api/schedules/suggest", payload("infra"), format="json").status_code == 403


def test_db_generated_plan_still_saves_submits_and_exports(client):
    planning = payload(count=10)
    suggestion = client.post("/api/schedules/suggest", planning, format="json")
    assert suggestion.status_code == 200
    assignments = suggestion.json()["assignments"]
    draft = client.put("/api/teams/db/draft", {**planning, "assignments": assignments}, format="json")
    assert draft.status_code == 200
    assert ScheduleDraft.objects.get(team_id="db").assignments == assignments

    created = client.post("/api/requests", {**planning, "assignments": assignments}, format="json")
    assert created.status_code == 201
    request_id = created.json()["id"]
    assert client.get(f"/api/requests/{request_id}/export").content.startswith(b"PK")
    reviewed = client.post(f"/api/requests/{request_id}/review", {"status": "approved"}, format="json")
    assert reviewed.status_code == 200
    finalized = client.post("/api/requests/finalize", {"request_ids": [request_id]}, format="json")
    assert finalized.status_code == 200
    schedule = Schedule.objects.get(team_id="db")
    for role, names in assignments.items():
        assert list(schedule.assignments.filter(role=role).values_list("person_name", flat=True)) == names
    history = client.get("/api/schedules", {"team_id": "db"}).json()["items"][0]
    assert client.get(history["download_url"]).content.startswith(b"PK")


def test_db_solver_timeout_is_a_controlled_validation_error(client, monkeypatch):
    from ortools.sat.python import cp_model

    monkeypatch.setattr(cp_model.CpSolver, "Solve", lambda *_: cp_model.UNKNOWN)

    response = client.post("/api/schedules/suggest", payload(), format="json")

    assert response.status_code == 422
    assert "محاسبه برنامه DB" in response.json()["detail"]
