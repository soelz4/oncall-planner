from datetime import timedelta

import jdatetime
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, OncallRequest, RequestAssignment, Schedule, TeamMember
from app.teams import MONITORING_GROUPS, TEAM_CATALOG


pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    client = APIClient()
    client.force_authenticate(user=Principal("admin", frozenset(), frozenset(), is_admin=True))
    return client


def save_schedule(team="infra", *, year=1405, month=6, day=16, count=31, status="submitted", revision=1, people=()):
    schedule = Schedule.objects.create(team_id=team, year=year, month=month, day=day, count=count, title="History", status=status, revision=revision)
    start = jdatetime.date(year, month, day)
    Assignment.objects.bulk_create([
        Assignment(schedule=schedule, role=role, position=position, jalali_date=(start + timedelta(days=position)).strftime("%Y/%m/%d"), person_name=name, is_holiday=holiday)
        for role, position, name, holiday in people
    ])
    return schedule


def test_report_counts_latest_saved_revisions_not_requests_or_drafts(admin):
    save_schedule(people=[("l1", 0, "Old", False)])
    save_schedule(status="superseded", revision=2, people=[("l1", 0, "Superseded", False)])
    save_schedule(revision=3, people=[("l1", 0, "علی", True), ("l2", 0, "علی", False), ("l1", 1, "علی", False)])
    pending = OncallRequest.objects.create(team_id="infra", requester_subject="member", year=1405, month=7, day=16, count=30, title="Pending")
    RequestAssignment.objects.create(request=pending, role="l1", position=0, jalali_date="1405/07/16", person_name="Not saved")

    response = admin.get("/api/reports/oncall")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["name"] == "همه تیم‌ها"
    assert result["totals"] == {"total": 3, "holiday": 1, "l1": 2, "l2": 1, "morning": 0, "night": 0}
    assert result["periods"][-1]["key"] == "1405/07"
    assert result["periods"][-1]["label"] == "شهریور - مهر (مهر) ۱۴۰۵"
    assert len(result["periods"]) == 6
    assert result["history_months"] == 1
    team = next(team for team in result["teams"] if team["id"] == "infra")
    assert [person["name"] for person in team["people"]] == ["علی"]
    assert team["people"][0]["totals"] == team["totals"]
    assert [point["has_history"] for point in team["series"]] == [False] * 5 + [True]


def test_report_merges_imported_spelling_and_includes_zero_and_former_members(admin):
    TeamMember.objects.create(team_id="infra", role="l1", first_name="علی", last_name="رضایی")
    TeamMember.objects.create(team_id="infra", role="l2", first_name="علی", last_name="رضایی")
    TeamMember.objects.create(team_id="infra", role="l1", first_name="بدون شیفت")
    save_schedule(people=[("l1", 0, "  علی   رضايي ", False), ("l1", 1, "علی رضایی", True), ("l2", 0, "همکار قبلی", False), ("l2", 1, "  ", False)])
    team = next(team for team in admin.get("/api/reports/oncall").json()["teams"] if team["id"] == "infra")
    people = {person["name"]: person for person in team["people"]}
    assert set(people) == {"علی رضایی", "بدون شیفت", "همکار قبلی"}
    assert people["علی رضایی"]["totals"]["total"] == 2
    assert people["علی رضایی"]["totals"]["holiday"] == 1
    assert people["بدون شیفت"]["series"][-1]["has_history"] is True
    assert people["بدون شیفت"]["totals"]["total"] == 0
    assert team["totals"]["total"] == 3


def test_monitoring_morning_and_night_are_independent(admin):
    save_schedule("monitoring", people=[("cm_m1", 0, "عضو", True), ("cm_m2", 1, "عضو", False), ("cm_n1", 2, "عضو", False), ("cbs_n", 0, "همکار", True)])
    result = admin.get("/api/reports/oncall?months=3").json()
    team = next(team for team in result["teams"] if team["id"] == "monitoring")
    assert team["totals"] == {"total": 4, "holiday": 2, "l1": 0, "l2": 0, "morning": 2, "night": 2}
    assert team["people"][0]["totals"]["morning"] == 2
    assert team["people"][0]["totals"]["night"] == 1
    assert result["totals"] == team["totals"]


@pytest.mark.parametrize("path", ["/api/reports/oncall", "/api/teams/monitoring/report"])
def test_monitoring_report_combines_arabic_source_spelling_without_changing_history(admin, path):
    TeamMember.objects.get_or_create(team_id="monitoring", role="crm", first_name="کاربر", last_name="آزمایشی")
    save_schedule("monitoring", people=[
        ("crm_m", 0, "کاربر آزمایشی", True),
        ("crm_n", 1, "کاربر آزمایشی", False),
    ])
    save_schedule("monitoring", month=7, count=30, people=[("crm_m", 0, "كاربر آزمايشي", False)])
    original_names = list(Assignment.objects.values_list("id", "person_name"))

    result = admin.get(path).json()
    team = next(team for team in result["teams"] if team["id"] == "monitoring")
    group = next(group for group in team["groups"] if group["id"] == "crm")
    for scope in (team, group):
        people = [person for person in scope["people"] if "آزمایش" in person["name"]]
        assert len(people) == 1
        person = people[0]
        assert person["name"] == "کاربر آزمایشی"
        assert person["totals"] == scope["totals"] == {
            "total": 3, "holiday": 1, "l1": 0, "l2": 0, "morning": 2, "night": 1,
        }
        assert [point["total"] for point in person["series"]][-2:] == [2, 1]
    assert list(Assignment.objects.values_list("id", "person_name")) == original_names


def test_report_window_crosses_year_boundary_and_excludes_old_history(admin):
    save_schedule(year=1404, month=11, day=1, count=1, people=[("l1", 0, "Too old", False)])
    save_schedule(year=1404, month=12, day=16, count=29, people=[("l1", 0, "Current", False)])
    result = admin.get("/api/reports/oncall?months=2").json()
    assert [period["key"] for period in result["periods"]] == ["1404/12", "1405/01"]
    assert result["periods"][-1]["label"] == "اسفند - فروردین (فروردین) ۱۴۰۵"
    assert result["totals"]["total"] == 1


def test_report_query_count_is_constant_and_avoids_binary_files(admin):
    for month in range(1, 7):
        save_schedule(month=month, people=[("l1", 0, "Member", False)])
    with CaptureQueriesContext(connection) as captured:
        response = admin.get("/api/reports/oncall")
    assert response.status_code == 200
    assert len(captured) == 3
    assert all("workbook_bytes" not in query["sql"] for query in captured)
    assert response.json()["totals"]["total"] == 6


def test_report_empty_history_is_explicit(admin):
    result = admin.get("/api/reports/oncall").json()
    assert result["periods"] == []
    assert result["series"] == []
    assert result["history_months"] == 0
    assert result["totals"]["total"] == 0
    assert len(result["teams"]) == 7


@pytest.mark.parametrize("months", ["0", "25", "bad", ""])
def test_report_rejects_invalid_windows(admin, months):
    assert admin.get("/api/reports/oncall", {"months": months}).status_code == 422


@pytest.mark.parametrize("team_admin", [False, True])
def test_report_is_for_system_admins_only(team_admin):
    TeamMember.objects.create(team_id="infra", role="l1", first_name="Member", email="member@example.test", is_admin=team_admin)
    client = APIClient()
    client.force_authenticate(user=Principal("member", frozenset(), frozenset({"infra"}), email="member@example.test"))
    with CaptureQueriesContext(connection) as captured:
        response = client.get("/api/reports/oncall")
    assert response.status_code == 403
    assert len(captured) == 0


def test_report_requires_authentication():
    assert APIClient().get("/api/reports/oncall").status_code == 401
    assert APIClient().get("/api/teams/infra/report").status_code == 401


def team_client(team_id: str) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=Principal("member", frozenset(), frozenset({team_id}), email="member@example.test"))
    return client


@pytest.mark.parametrize("team_id", list(TEAM_CATALOG))
@pytest.mark.parametrize("team_admin", [False, True])
def test_members_and_team_admins_get_only_their_team_report(team_id, team_admin):
    role = "cm" if team_id == "monitoring" else "l1"
    TeamMember.objects.create(team_id=team_id, role=role, first_name="Own member", email="member@example.test", is_admin=team_admin)
    other = "cbs" if team_id != "cbs" else "infra"
    TeamMember.objects.create(team_id=other, role="l1", first_name="Private other member")
    assignment_role = "cm_m1" if team_id == "monitoring" else "l1"
    save_schedule(team_id, people=[(assignment_role, 0, "Own member", True)])
    save_schedule(other, year=1408, people=[("l1", 0, "Private other member", False)])

    with CaptureQueriesContext(connection) as captured:
        response = team_client(team_id).get(f"/api/teams/{team_id}/report")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    result = response.json()
    assert result["name"] == TEAM_CATALOG[team_id]["name"]
    assert [team["id"] for team in result["teams"]] == [team_id]
    assert result["totals"]["total"] == result["totals"]["holiday"] == 1
    assert result["periods"][-1]["key"] == "1405/07", "Other teams cannot move the report window"
    assert result["history_months"] == 1
    assert [person["name"] for person in result["teams"][0]["people"] if person["totals"]["total"]] == ["Own member"]
    assert "Private other member" not in response.content.decode()
    assert len(captured) == 3
    assert all(query["sql"].lstrip().upper().startswith("SELECT") for query in captured)
    assert all("workbook_bytes" not in query["sql"] for query in captured)


@pytest.mark.parametrize("team_admin", [False, True])
def test_cross_team_report_access_is_denied_before_reading_history(team_admin):
    TeamMember.objects.create(team_id="infra", role="l1", first_name="Member", email="member@example.test", is_admin=team_admin)
    client = team_client("infra")
    with CaptureQueriesContext(connection) as captured:
        for team_id in TEAM_CATALOG:
            if team_id != "infra":
                assert client.get(f"/api/teams/{team_id}/report").status_code == 403
        assert client.get("/api/teams/unknown/report").status_code == 404
        assert client.get("/api/reports/oncall?team_id=infra").status_code == 403
    assert len(captured) == 0


def test_empty_team_history_does_not_expose_other_teams_window():
    save_schedule("db", people=[("l1", 0, "Private", False)])
    result = team_client("cbs").get("/api/teams/cbs/report").json()
    assert result["periods"] == result["series"] == []
    assert result["history_months"] == result["totals"]["total"] == 0
    assert [team["id"] for team in result["teams"]] == ["cbs"]


def test_team_report_path_cannot_be_overridden_by_query_and_allows_system_admin(admin):
    save_schedule("infra", people=[("l1", 0, "Own", False)])
    save_schedule("db", people=[("l1", 0, "Private", False), ("l2", 0, "Private", False)])
    response = team_client("infra").get("/api/teams/infra/report?team_id=db&months=3")
    assert response.status_code == 200
    result = response.json()
    assert result["totals"]["total"] == 1
    assert len(result["periods"]) == 3
    assert [team["id"] for team in result["teams"]] == ["infra"]
    assert admin.get("/api/teams/db/report").json()["totals"]["total"] == 2
    assert team_client("infra").post("/api/teams/infra/report").status_code == 405


@pytest.mark.parametrize("months", ["0", "25", "bad", ""])
def test_team_report_rejects_invalid_windows(months):
    assert team_client("infra").get("/api/teams/infra/report", {"months": months}).status_code == 422


def test_monitoring_report_groups_follow_historical_assignment_roles():
    TeamMember.objects.create(team_id="monitoring", role="cm", first_name="Zero CM")
    TeamMember.objects.create(team_id="monitoring", role="internal", first_name="Zero Internal")
    save_schedule("monitoring", people=[
        ("cm_m1", 0, "Shared", True), ("cm_m2", 1, "Shared", False),
        ("cm_n1", 2, "Shared", False), ("cbs_n", 0, "Other", True),
        ("crm_m", 0, "Shared", False),
    ])

    result = team_client("monitoring").get("/api/teams/monitoring/report").json()
    team = result["teams"][0]
    groups = {group["id"]: group for group in team["groups"]}
    assert set(groups) == set(MONITORING_GROUPS)
    assert team["schema"]["kind"] == "monitoring"
    assert result["totals"]["total"] == sum(group["totals"]["total"] for group in groups.values()) == 5
    assert groups["cm"]["totals"] == {"total": 3, "holiday": 1, "l1": 0, "l2": 0, "morning": 2, "night": 1}
    assert groups["cbs"]["totals"]["night"] == groups["crm"]["totals"]["morning"] == 1
    assert groups["cm"]["people"][0]["name"] == "Shared"
    assert groups["cm"]["people"][0]["totals"]["total"] == 3
    assert groups["crm"]["people"][0]["totals"]["total"] == 1
    assert next(person for person in team["people"] if person["name"] == "Shared")["totals"]["total"] == 4
    assert groups["internal"]["people"][0]["name"] == "Zero Internal"
    assert groups["internal"]["people"][0]["totals"]["total"] == 0
    assert groups["internal"]["people"][0]["series"][-1]["has_history"] is True
