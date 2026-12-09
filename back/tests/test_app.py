from collections import Counter
from datetime import UTC, datetime
from io import BytesIO
import json
from urllib.parse import unquote

import pytest
import jdatetime
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import load_workbook
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, AvailabilityNote, CalendarHolidayOverride, FinalExport, OncallRequest, Schedule, ScheduleDraft, ScheduleNote, TeamMember
from app.services import availability_today, calendar_payload, history_context, workbook_template
from app.teams import MONITORING_GROUPS, MONITORING_SLOTS, TEAM_CATALOG, team_users
from app.workbook import make_period, standard_period_count


pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def client():
    client = APIClient()
    client.force_authenticate(user=Principal("admin", frozenset(), frozenset(TEAM_CATALOG), is_admin=True))
    return client


def valid_payload(count: int = 31) -> dict:
    return {
        "year": 1405,
        "month": 6,
        "day": 16,
        "count": count,
        "l1": [team_users("infra")["l1"][0]] * count,
        "l2": [team_users("infra")["l2"][0]] * count,
    }


def test_config_returns_default_users_and_calendar(client):
    response = client.get("/api/config")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    payload = response.json()
    assert payload["defaults"]["day"] == 16
    defaults = payload["defaults"]
    assert defaults["count"] == standard_period_count(defaults["year"], defaults["month"])
    assert [item["jalali"] for item in payload["calendar"]["days"] if item["is_today"]] == [
        jdatetime.date(*availability_today()).strftime("%Y/%m/%d")
    ]
    assert payload["period_months"][6] == [7, "مهر - آبان (آبان)"]


@pytest.mark.parametrize("role", ["system-admin", "team-admin", "regular"])
@pytest.mark.parametrize("today, start, count, end", [
    ((1405, 7, 1), (1405, 6), 31, "1405/07/15"),
    ((1405, 7, 15), (1405, 6), 31, "1405/07/15"),
    ((1405, 7, 16), (1405, 7), 30, "1405/08/15"),
    ((1405, 7, 20), (1405, 7), 30, "1405/08/15"),
    ((1405, 6, 31), (1405, 6), 31, "1405/07/15"),
    ((1405, 1, 1), (1404, 12), 29, "1405/01/15"),
    ((1404, 1, 15), (1403, 12), 30, "1404/01/15"),
    ((1405, 1, 16), (1405, 1), 31, "1405/02/15"),
])
def test_config_opens_period_containing_today_for_all_roles(client, monkeypatch, role, today, start, count, end):
    current = jdatetime.date(*today)
    monkeypatch.setattr("app.services.timezone.localdate", lambda: current.togregorian())
    email = "calendar@test.example"
    principal = Principal(role, frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), role == "system-admin", email=email)
    if role == "team-admin":
        TeamMember.objects.create(team_id="cbs", role="l1", first_name="Admin", email=email, is_admin=True)
    client.force_authenticate(user=principal)

    response = client.get("/api/config")

    assert response.status_code == 200
    payload = response.json()
    assert payload["defaults"] == {"year": start[0], "month": start[1], "day": 16, "count": count}
    calendar = payload["calendar"]
    assert calendar["days"][0]["jalali"] == f"{start[0]:04d}/{start[1]:02d}/16"
    assert calendar["days"][-1]["jalali"] == end
    assert len(calendar["days"]) == count
    assert (calendar["period_year"], calendar["period_month"]) == tuple(int(part) for part in end.split("/")[:2])
    assert [item["jalali"] for item in calendar["days"] if item["is_today"]] == [current.strftime("%Y/%m/%d")]


@pytest.mark.parametrize("instant, today, start_month", [
    (datetime(2026, 10, 7, 20, 29, tzinfo=UTC), (1405, 7, 15), 6),
    (datetime(2026, 10, 7, 20, 30, tzinfo=UTC), (1405, 7, 16), 7),
])
def test_default_period_and_today_use_tehran_midnight(client, monkeypatch, instant, today, start_month):
    monkeypatch.setattr("app.services.timezone.now", lambda: instant)

    assert availability_today() == today
    payload = client.get("/api/config").json()
    assert payload["defaults"]["month"] == start_month
    assert [item["jalali"] for item in payload["calendar"]["days"] if item["is_today"]] == [
        jdatetime.date(*today).strftime("%Y/%m/%d")
    ]


def test_default_period_is_recalculated_without_overriding_selected_month(client, monkeypatch):
    current = jdatetime.date(1405, 7, 15)
    monkeypatch.setattr("app.services.timezone.localdate", lambda: current.togregorian())
    assert client.get("/api/config").json()["defaults"]["month"] == 6
    current = jdatetime.date(1405, 7, 16)
    assert client.get("/api/config").json()["defaults"]["month"] == 7

    selected = client.get("/api/calendar", {"year": 1405, "month": 4, "day": 16, "count": 31}).json()
    assert selected["days"][0]["jalali"] == "1405/04/16"
    assert selected["days"][-1]["jalali"] == "1405/05/15"
    assert not any(item["is_today"] for item in selected["days"])


def test_period_and_today_calculation():
    period = make_period(1405, 6, 16, 31)
    assert period.days[0].jalali == "1405/06/16"
    assert period.days[-1].jalali == "1405/07/15"
    assert period.title == "شهریور - مهر (مهر) ۱۴۰۵"
    today = availability_today()
    assert calendar_payload(*today, 1)["days"][0]["is_today"] is True


def test_system_admin_holiday_override_is_global(client):
    day = next(value for value in make_period(1498, 2, 1, 31).days if not value.is_holiday)
    changed = client.put("/api/calendar", {"date": day.jalali, "is_holiday": True}, format="json")
    visible = client.get("/api/calendar", {"year": 1498, "month": 2, "day": 1, "count": 31})
    assert changed.status_code == 200
    assert day.jalali in visible.json()["holidays"]

    regular = Principal("calendar-user", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email="user@example.com")
    client.force_authenticate(user=regular)
    forbidden = client.put("/api/calendar", {"date": day.jalali, "is_holiday": False}, format="json")
    assert forbidden.status_code == 403
    assert CalendarHolidayOverride.objects.filter(pk=day.jalali, is_holiday=True).exists()


def test_calendar_read_stays_public_without_authentication():
    client = APIClient()
    calendar = client.get("/api/calendar", {"year": 1405, "month": 6, "day": 16, "count": 31})
    protected = client.get("/api/config")

    assert calendar.status_code == 200
    assert protected.status_code == 401
    assert protected.headers["WWW-Authenticate"] == "Session"


def test_export_contains_only_os_sheet_and_preserves_sequence(client):
    payload = valid_payload()
    sequence = ["عضو نمونه 56"] * 3 + ["عضو نمونه 44"] * 4 + ["عضو نمونه 05"] * 3
    payload["l1"][:len(sequence)] = sequence
    response = client.post("/api/export", {"schedule": json.dumps(payload)}, format="multipart")
    assert response.status_code == 200
    assert "زیرساخت OS" in unquote(response.headers["Content-Disposition"])
    workbook = load_workbook(BytesIO(response.content), data_only=False)
    assert workbook.sheetnames == ["OS"]
    assert [workbook["OS"].cell(row, 3).value for row in range(4, 14)] == sequence


def test_export_rejects_wrong_role(client):
    payload = valid_payload()
    payload["l1"][0] = team_users("infra")["l2"][0]
    response = client.post("/api/export", {"schedule": json.dumps(payload)}, format="multipart")
    assert response.status_code == 422
    assert "L1" in response.json()["detail"]


def test_workbook_upload_validation(client):
    source = SimpleUploadedFile(
        "team.xlsx",
        workbook_template.build(make_period(1405, 6, 16, 31), valid_payload()["l1"], valid_payload()["l2"]),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    assert client.post("/api/workbook", {"workbook": source}, format="multipart").status_code == 200
    broken = SimpleUploadedFile("broken.xlsx", b"PK-not-an-xlsx")
    response = client.post("/api/workbook", {"workbook": broken}, format="multipart")
    assert response.status_code == 422
    assert "ساختار فایل معتبر نیست" in response.json()["detail"]


def completed_team_workbook(client, team_id: str, people: list[str], *, year=1499, month=4, day=1) -> bytes:
    response = client.get(
        f"/api/teams/{team_id}/template",
        {"year": year, "month": month, "day": day, "count": len(people)},
    )
    assert response.status_code == 200
    workbook = load_workbook(BytesIO(response.content))
    sheet = workbook.worksheets[0]
    for index, person in enumerate(people, start=4):
        sheet.cell(index, 3).value = person
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def test_completed_team_workbook_can_be_uploaded_as_request(client):
    people = [team_users("cbs")["l1"][0], team_users("cbs")["l1"][1]]
    content = completed_team_workbook(client, "cbs", people)
    upload = SimpleUploadedFile(
        "برنامه تکمیل شده.xlsx",
        content,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response = client.post("/api/requests/upload", {
        "team_id": "cbs", "year": 1499, "month": 4, "day": 1,
        "count": 2, "workbook": upload,
    }, format="multipart")

    assert response.status_code == 201
    assert response.json()["source"] == "excel"
    item = OncallRequest.objects.get(pk=response.json()["id"])
    assert bytes(item.workbook_bytes) == content
    assert list(item.assignments.order_by("position").values_list("person_name", flat=True)) == people
    assert client.get(response.json()["download_url"]).content == content


def test_uploaded_workbook_is_sent_without_content_validation(client):
    content = b"the reviewer will inspect this attachment"
    response = client.post("/api/requests/upload", {
        "team_id": "cbs", "year": 1499, "month": 4, "day": 1,
        "count": 1, "workbook": SimpleUploadedFile("unchecked.xlsx", content),
    }, format="multipart")

    assert response.status_code == 201
    item = OncallRequest.objects.get(pk=response.json()["id"])
    assert bytes(item.workbook_bytes) == content
    assert set(item.assignments.values_list("person_name", flat=True)) == {""}


def test_uploaded_workbook_reads_both_parallel_layers(client):
    query = {"year": 1499, "month": 4, "day": 1, "count": 2}
    template = client.get("/api/teams/infra/template", query)
    workbook = load_workbook(BytesIO(template.content))
    sheet = workbook["OS"]
    l1 = team_users("infra")["l1"][:2]
    l2 = team_users("infra")["l2"][:2]
    for index in range(2):
        sheet.cell(4 + index, 3).value = l1[index]
        sheet.cell(4 + index, 4).value = l2[index]
    output = BytesIO()
    workbook.save(output)

    response = client.post("/api/requests/upload", {
        "team_id": "infra", **query,
        "workbook": SimpleUploadedFile("infra.xlsx", output.getvalue()),
    }, format="multipart")
    assert response.status_code == 201
    assignments = OncallRequest.objects.get(pk=response.json()["id"]).assignments
    assert list(assignments.filter(role="l1").values_list("person_name", flat=True)) == l1
    assert list(assignments.filter(role="l2").values_list("person_name", flat=True)) == l2


def test_regular_user_cannot_upload_team_request(client):
    content = completed_team_workbook(client, "cbs", [team_users("cbs")["l1"][0]])
    principal = Principal(
        "regular-upload",
        frozenset({"G-CBS-IMS"}),
        frozenset({"cbs"}),
        email="regular.upload@example.com",
    )
    client.force_authenticate(user=principal)
    response = client.post("/api/requests/upload", {
        "team_id": "cbs", "year": 1499, "month": 4, "day": 1, "count": 1,
        "workbook": SimpleUploadedFile("cbs.xlsx", content),
    }, format="multipart")
    assert response.status_code == 403


def test_health_and_readiness(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json() == {"status": "ready"}


def test_availability_notes_are_scoped_and_soft_deleted(client):
    member = team_users("infra")["l1"][0]
    response = client.post("/api/availability-notes", {
        "team_id": "infra",
        "member_name": member,
        "year": 1499,
        "month": 1,
        "day": 1,
        "description": "مرخصی برنامه‌ریزی‌شده",
    }, format="json")
    assert response.status_code == 201
    note_id = response.json()["id"]
    assert client.get("/api/availability-notes", {"team_id": "infra"}).status_code == 200
    assert client.delete(f"/api/availability-notes/{note_id}").status_code == 204
    assert AvailabilityNote.objects.get(pk=note_id).deleted_at is not None


def test_availability_rejects_past_date(client):
    year, month, day = availability_today()
    response = client.post("/api/availability-notes", {
        "team_id": "infra",
        "member_name": team_users("infra")["l1"][0],
        "year": year - 1,
        "month": month,
        "day": day,
        "description": "قدیمی",
    }, format="json")
    assert response.status_code == 422
    assert "گذشته" in response.json()["detail"]


def test_regular_user_permissions_and_history_insights(client):
    email = "regular.permission@test.example"
    principal = Principal("regular-test", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), name="کاربر تست", email=email)
    TeamMember.objects.bulk_create([
        TeamMember(team_id="cbs", role="l1", first_name="Regular", last_name="Permission", email=email),
        TeamMember(team_id="cbs", role="l1", first_name="Other", last_name="Permission", email="other@test.example"),
    ])
    history = Schedule.objects.create(team_id="cbs", year=1499, month=2, day=1, count=2, title="سابقه", revision=1, workbook_bytes=b"test")
    ScheduleNote.objects.create(schedule=history, code="fairness", message="یادداشت معتبر")
    ScheduleNote.objects.create(schedule=history, code="request", message="legacy placeholder")
    item = OncallRequest.objects.create(
        team_id="cbs", requester_subject=principal.subject, requester_name=principal.name,
        requester_email=email, year=1499, month=2, day=1, count=2, title="درخواست", status="pending",
    )
    client.force_authenticate(user=principal)
    own = client.post("/api/availability-notes", {
        "team_id": "cbs", "member_name": "Regular Permission", "year": 1499,
        "month": 2, "day": 1, "description": "درخواست شخصی",
    }, format="json")
    other = client.post("/api/availability-notes", {
        "team_id": "cbs", "member_name": "Other Permission", "year": 1499,
        "month": 2, "day": 2, "description": "درخواست دیگری",
    }, format="json")
    planning = {
        "team_id": "cbs", "year": 1499, "month": 3, "day": 1, "count": 2,
        "holidays": [], "users": {"l1": ["Regular Permission", "Other Permission"], "l2": []},
    }
    assert own.status_code == 201
    assert other.status_code == 403
    assert client.post("/api/schedules/suggest", planning, format="json").status_code == 403
    insights = client.post("/api/schedules/insights", planning, format="json")
    assert insights.status_code == 200 and "assignments" not in insights.json()
    history_item = next(value for value in client.get("/api/schedules", {"team_id": "cbs"}).json()["items"] if value["id"] == history.id)
    assert history_item["notes"] == ["یادداشت معتبر"]
    assert client.delete(f"/api/schedules/{history.id}").status_code == 405
    assert client.delete(f"/api/requests/{item.id}").status_code == 403


def test_email_matched_team_admin_can_manage_own_team(client):
    email = "team.admin@test.example"
    principal = Principal("team-admin", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email=email.upper())
    TeamMember.objects.create(team_id="cbs", role="l1", first_name="Team", last_name="Admin", email=email, is_admin=True)
    client.force_authenticate(user=principal)
    assert client.get("/api/profile").json()["admin_teams"] == ["cbs"]
    response = client.post("/api/schedules/suggest", {
        "team_id": "cbs", "year": 1499, "month": 3, "day": 1, "count": 2,
        "holidays": [], "users": {"l1": ["Team Admin"], "l2": []},
    }, format="json")
    assert response.status_code == 200


def test_team_admin_cannot_remove_own_admin_access(client):
    email = "current.admin@test.example"
    principal = Principal("team-admin", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email=email)
    TeamMember.objects.create(team_id="cbs", role="l1", first_name="Current", last_name="Admin", email=email, is_admin=True)
    client.force_authenticate(user=principal)
    payload = {"l1": [{
        "first_name": "Current", "last_name": "Admin", "country_code": "+98",
        "phone": "", "email": email, "is_admin": False,
    }], "l2": []}
    assert client.put("/api/teams/cbs/members", payload, format="json").status_code == 422


def test_suggestion_uses_active_reservation(client):
    member = team_users("infra")["l1"][0]
    period = make_period(1499, 1, 1, 6)
    note = client.post("/api/availability-notes", {
        "team_id": "infra", "member_name": member, "year": 1499,
        "month": 1, "day": 3, "description": "آزمایش توزیع",
    }, format="json")
    suggestion = client.post("/api/schedules/suggest", {
        "team_id": "infra", "year": 1499, "month": 1, "day": 1, "count": 6,
        "holidays": [day.jalali for day in period.days if day.is_holiday], "users": team_users("infra"),
    }, format="json")
    assert note.status_code == 201
    assert suggestion.status_code == 200
    assert suggestion.json()["assignments"]["l1"][2] != member


def test_history_submission_and_final_excel(client, monkeypatch):
    monkeypatch.setattr("app.services.availability_today", lambda: (1405, 8, 20))
    period = {"year": 1405, "month": 6, "day": 16, "count": 31}
    final = FinalExport.objects.create(**period, title="Saved plan", xlsx_bytes=b"saved workbook", pdf_bytes=b"")
    Schedule.objects.create(**period, title="Saved plan", final_export=final)
    payload = {
        "year": 1405, "month": 8, "day": 16, "count": 30, "holidays": [],
        "users": {
            "l1": team_users("infra")["l1"],
            "l2": team_users("infra")["l2"],
        },
    }
    suggestion = client.post("/api/schedules/suggest", payload, format="json")
    submitted = client.post("/api/schedules", {**payload, "assignments": suggestion.json()["assignments"]}, format="json")
    assert suggestion.status_code == 200
    assert submitted.status_code == 201
    history = client.get("/api/schedules").json()["items"]
    assert "Saved plan" in [item["title"] for item in history]
    item = next(value for value in history if value["title"] == "آبان - آذر (آذر) ۱۴۰۵")
    assert "pdf_download_url" not in item
    assert item["has_final_export"] is False
    assert client.get(item["download_url"]).content.startswith(b"PK")

    final_item = next(value for value in history if value["has_final_export"])
    schedule = Schedule.objects.get(pk=final_item["id"])
    final_export = FinalExport.objects.get(year=schedule.year, month=schedule.month)
    Schedule.objects.filter(pk=schedule.id).update(workbook_bytes=b"invalid legacy workbook")
    workbook = client.get(final_item["download_url"])
    assert workbook.status_code == 200
    assert workbook.content == bytes(final_export.xlsx_bytes)
    assert client.get(f"/api/schedules/{item['id']}/export.pdf").status_code == 404


def test_history_context_uses_latest_revision_from_at_most_six_months():
    for month in range(1, 8):
        schedule = Schedule.objects.create(
            team_id="cbs", year=1499, month=month, day=16, count=1,
            title=f"ماه {month}", revision=1,
        )
        Assignment.objects.create(
            schedule=schedule, role="l1", position=0,
            jalali_date=f"1499/{month:02d}/16", person_name=f"عضو {month}",
        )
    latest = Schedule.objects.create(
        team_id="cbs", year=1499, month=7, day=16, count=1,
        title="نسخه جدید", revision=2,
    )
    Assignment.objects.create(
        schedule=latest, role="l1", position=0,
        jalali_date="1499/07/16", person_name="عضو جدید ۷",
    )

    recent, last = history_context({"team_id": "cbs", "year": 1499, "month": 8, "day": 16})

    assert {item.person for item in recent} == {
        "عضو 2", "عضو 3", "عضو 4", "عضو 5", "عضو 6", "عضو جدید ۷",
    }
    assert [item.person for item in last] == ["عضو جدید ۷"]


def test_request_review_finalize_flow(client):
    users = team_users("cbs")
    count = 2
    payload = {
        "team_id": "cbs", "year": 1499, "month": 4, "day": 1, "count": count,
        "holidays": [], "users": users,
        "assignments": {"l1": [users["l1"][0]] * count, "l2": []},
    }
    created = client.post("/api/requests", payload, format="json")
    assert created.status_code == 201
    request_id = created.json()["id"]
    assert client.post(f"/api/requests/{request_id}/review", {"status": "approved", "explanation": ""}, format="json").status_code == 200
    finalized = client.post("/api/requests/finalize", {"request_ids": [request_id]}, format="json")
    assert finalized.status_code == 200
    assert OncallRequest.objects.get(pk=request_id).status == "completed"
    assert Schedule.objects.filter(team_id="cbs", year=1499, month=4, day=1).exists()
    final_item = client.get("/api/final-exports").json()["items"][0]
    assert client.get(final_item["pdf_download_url"]).content.startswith(b"%PDF-")
    history_item = client.get("/api/schedules", {"team_id": "cbs"}).json()["items"][0]
    assert history_item["has_final_export"] is True
    assert client.get(history_item["download_url"]).content == bytes(FinalExport.objects.get(pk=final_item["id"]).xlsx_bytes)

    regular = Principal("final-reader", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email="reader@example.com")
    client.force_authenticate(user=regular)
    assert client.get(history_item["download_url"]).status_code == 200
    assert client.get("/api/final-exports").status_code == 403
    assert client.get(final_item["pdf_download_url"]).status_code == 403


def test_monthly_draft_is_persisted_and_visible_to_team_users(client):
    count = 30
    users = team_users("cbs")
    assignments = {"l1": [users["l1"][0]] + [""] * (count - 1)}
    saved = client.put("/api/teams/cbs/draft", {
        "year": 1499, "month": 7, "day": 16, "count": count,
        "assignments": assignments,
    }, format="json")
    assert saved.status_code == 200
    assert ScheduleDraft.objects.filter(team_id="cbs", year=1499, month=7, day=16).exists()

    regular = Principal("draft-reader", frozenset({"G-CBS-IMS"}), frozenset({"cbs"}), email="reader@example.com")
    client.force_authenticate(user=regular)
    loaded = client.get("/api/teams/cbs/draft", {"year": 1499, "month": 7, "day": 16, "count": count})
    forbidden = client.put("/api/teams/cbs/draft", {
        "year": 1499, "month": 7, "day": 16, "count": count,
        "assignments": assignments,
    }, format="json")
    assert loaded.status_code == 200
    assert loaded.json()["assignments"] == assignments
    assert forbidden.status_code == 403


def test_monitoring_autofill_obeys_shift_rules(client):
    count = 30
    users = team_users("monitoring")
    reserved_member = MONITORING_GROUPS["cm"]["members"][0]
    assert client.post("/api/availability-notes", {
        "team_id": "monitoring", "member_name": reserved_member,
        "year": 1499, "month": 7, "day": 20, "description": "کلاس دانشگاه",
    }, format="json").status_code == 201
    planning = {
        "team_id": "monitoring", "year": 1499, "month": 7, "day": 16, "count": count,
        "holidays": [], "users": users,
    }
    response = client.post("/api/schedules/suggest", planning, format="json")
    assert response.status_code == 200
    assignments = response.json()["assignments"]
    assert set(assignments) == set(MONITORING_SLOTS)
    assert all(len(values) == count for values in assignments.values())
    assert all(assignments[role][4] != reserved_member for role in MONITORING_SLOTS)

    totals = Counter(name for values in assignments.values() for name in values)
    assert len(totals) == sum(len(group["members"]) for group in MONITORING_GROUPS.values())
    assert set(totals.values()) == {12, 15}
    for index in range(count):
        assert len({assignments[role][index] for role in MONITORING_SLOTS}) == 10
    for name in totals:
        work = [any(assignments[role][index] == name for role in MONITORING_SLOTS) for index in range(count)]
        nights = [any(assignments[role][index] == name for role, slot in MONITORING_SLOTS.items() if slot["shift"] == "night") for index in range(count)]
        assert "1111" not in "".join("1" if value else "0" for value in work)
        if "0000" in "".join("1" if value else "0" for value in work):
            assert any("بازهٔ چهارروزه بدون شیفت" in note for note in response.json()["notes"])
        assert "111" not in "".join("1" if value else "0" for value in nights)
        morning_count = sum(assignments[role].count(name) for role, slot in MONITORING_SLOTS.items() if slot["shift"] == "morning")
        night_count = totals[name] - morning_count
        assert abs(morning_count - night_count) <= 1
    submitted = client.post("/api/schedules", {**planning, "assignments": assignments}, format="json")
    assert submitted.status_code == 201
    assert client.get(f"/api/schedules/{submitted.json()['id']}/export").content.startswith(b"PK")


def test_monitoring_member_groups_and_off_limit(client):
    member_payload = {
        group: [
            {
                "first_name": name.split(maxsplit=1)[0],
                "last_name": name.split(maxsplit=1)[1],
                "country_code": "+98", "phone": "", "email": "", "is_admin": False,
            }
            for name in definition["members"]
        ]
        for group, definition in MONITORING_GROUPS.items()
    }
    saved = client.put("/api/teams/monitoring/members", member_payload, format="json")
    loaded = client.get("/api/teams/monitoring/members")
    assert saved.status_code == 200
    assert loaded.status_code == 200
    assert set(loaded.json()["members"]) == {*MONITORING_GROUPS, "planners"}

    member = MONITORING_GROUPS["cm"]["members"][0]
    for day in (16, 17, 18, 19):
        assert client.post("/api/availability-notes", {
            "team_id": "monitoring", "member_name": member,
            "year": 1499, "month": 7, "day": day, "description": "محدودیت روز خاص",
        }, format="json").status_code == 201
    fifth = client.post("/api/availability-notes", {
        "team_id": "monitoring", "member_name": member,
        "year": 1499, "month": 7, "day": 20, "description": "محدودیت پنجم",
    }, format="json")
    assert fifth.status_code == 422
