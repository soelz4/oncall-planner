from __future__ import annotations

from io import BytesIO
from collections import Counter
from dataclasses import replace
from pathlib import Path
from urllib.parse import quote, urlencode
from zipfile import BadZipFile, ZipFile

import jdatetime
from django.db.models import Q
from django.utils import timezone
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl import load_workbook

from app.auth import Principal, normalize_email
from app.db_scheduler import build_db_suggestion
from app.exceptions import APIError
from app.mattermost import sent_channels
from app.monitoring import options_for, planning_context, read_monitoring_sheet, validate_plan
from app.merged_export import build_merged_workbook, build_monitoring_workbook, request_period
from app.models import AvailabilityNote, CalendarHolidayOverride, DataRevision, OncallRequest, Schedule, TeamMember
from app.preferences import preference_notes
from app.names import NAME_ALIASES, canonical_assignments, canonical_name, canonical_options, canonical_parts
from app.scheduler import HISTORY_MONTH_LIMIT, HistoryShift, build_suggestion
from app.teams import (
    TEAM_CATALOG,
    PLANNER_GROUP,
    team_member_groups,
    team_member_users,
    team_roles,
    team_schema,
)
from app.workbook import (
    PERSIAN_MONTHS,
    TeamWorkbookTemplate,
    WorkbookTemplate,
    clean_name,
    make_period,
    period_filename,
    period_identity,
    standard_period_count,
    standard_period_month_label,
)


BASE_DIR = Path(__file__).resolve().parent.parent
TEAM_TEMPLATE_FILE = BASE_DIR / "team-template.xlsx"
MAX_WORKBOOK_SIZE = 10 * 1024 * 1024
MAX_WORKBOOK_UNCOMPRESSED_SIZE = 64 * 1024 * 1024
workbook_template = WorkbookTemplate(TEAM_TEMPLATE_FILE, blank=True)
team_workbook_template = TeamWorkbookTemplate(TEAM_TEMPLATE_FILE)


def related(value) -> list:
    return list(value.all()) if hasattr(value, "all") else list(value or ())


def apply_holiday_overrides(period):
    if not period.days:
        return period
    overrides = dict(
        CalendarHolidayOverride.objects.filter(
            jalali_date__in=[item.jalali for item in period.days]
        ).values_list("jalali_date", "is_holiday")
    )
    if not overrides:
        return period
    return replace(
        period,
        days=[
            replace(
                item,
                is_holiday=overrides[item.jalali],
                holiday_reason=(
                    "تعطیلی ثبت‌شده توسط مدیر سامانه"
                    if overrides[item.jalali] and not item.is_holiday
                    else item.holiday_reason if overrides[item.jalali]
                    else None
                ),
            )
            if item.jalali in overrides else item
            for item in period.days
        ],
    )


def calendar_payload(year: int, month: int, day: int, count: int) -> dict:
    try:
        period = apply_holiday_overrides(make_period(year, month, day, count))
    except ValueError as error:
        raise APIError(422, str(error)) from error
    period_year, period_month = period_identity(year, month, day, count)
    today = jdatetime.date(*availability_today())
    today_key = f"{today.year:04d}/{today.month:02d}/{today.day:02d}"
    return {
        "title": period.title,
        "days": [
            {
                **item.__dict__,
                "is_today": item.jalali == today_key,
                "is_past": item.jalali < today_key,
            }
            for item in period.days
        ],
        "holidays": [item.jalali for item in period.days if item.is_holiday],
        "period_year": period_year,
        "period_month": period_month,
        "submission_closed": submission_closed(period_year, period_month),
    }


def normalized_name(value: str) -> str:
    return canonical_name(value)


def download_headers(filename: str, *, cache: str = "no-store, private") -> dict[str, str]:
    encoded = quote(filename, safe="")
    return {
        "Content-Disposition": f'attachment; filename="download"; filename*=UTF-8\'\'{encoded}',
        "Cache-Control": cache,
    }


def period_fields(year: int, month: int, day: int, count: int) -> dict[str, int]:
    period_year, period_month = period_identity(year, month, day, count)
    return {"period_year": period_year, "period_month": period_month}


def availability_today() -> tuple[int, int, int]:
    today = jdatetime.date.fromgregorian(date=timezone.localdate())
    return today.year, today.month, today.day


def submission_closed(year: int, month: int) -> bool:
    return jdatetime.date(year, month, 15) < jdatetime.date(*availability_today())


def require_open_period(year: int, month: int) -> None:
    if submission_closed(year, month):
        raise APIError(409, "مهلت این ماه گزارش پایان یافته است؛ ارسال یا تأیید نسخه جدید و ثبت یا ارسال نهایی امکان‌پذیر نیست.")


def validate_availability_date(year: int, month: int, day: int) -> jdatetime.date:
    try:
        target = jdatetime.date(year, month, day)
    except (TypeError, ValueError) as error:
        raise APIError(422, "تاریخ درخواست عدم آنکالي معتبر نیست.") from error
    if target < jdatetime.date(*availability_today()):
        raise APIError(422, "تاریخ درخواست عدم آنکالي نمی‌تواند در گذشته باشد.")
    return target


def member_name(member: TeamMember) -> str:
    return canonical_name(" ".join(part for part in (member.first_name, member.last_name) if part))


def member_phone(member: TeamMember) -> tuple[str, str]:
    country_code = (member.country_code or "+98").strip() or "+98"
    phone = (member.phone or "").strip()
    if phone.startswith(country_code):
        phone = phone[len(country_code):].strip()
    return country_code, phone


def team_member_choices(team_id: str) -> dict[str, str]:
    groups = configured_member_groups(team_id)
    names = [name for role, values in groups.items() if role != PLANNER_GROUP for name in values]
    return {normalized_name(name): name for name in names if normalized_name(name)}


def configured_member_groups(team_id: str) -> dict[str, list[str]]:
    """Return persisted member groups, falling back to the bootstrap catalog."""
    groups = {role: [] for role in team_member_groups(team_id)}
    members = list(TeamMember.objects.filter(team_id=team_id).order_by("role", "id"))
    for member in members:
        if member.role in groups:
            groups[member.role].append(member_name(member))
    return {role: list(dict.fromkeys(values)) for role, values in groups.items()} if members else team_member_users(team_id)


def configured_assignment_users(team_id: str) -> dict[str, list[str]]:
    groups = configured_member_groups(team_id)
    return {
        role["id"]: list(groups.get(role["group"], ()))
        for role in team_schema(team_id)["assignment_roles"]
    }


def manual_assignment_users(team_id: str) -> dict[str, list[str]]:
    users = configured_assignment_users(team_id)
    if team_id == "monitoring":
        people = list(dict.fromkeys(name for names in users.values() for name in names))
        return {role: people for role in users}
    return users


def member_groups_payload(team_id: str) -> dict:
    groups = {role: [] for role in team_member_groups(team_id)}
    for member in TeamMember.objects.filter(team_id=team_id).order_by("role", "id"):
        if member.role not in groups:
            continue
        first, last = canonical_parts(member.first_name, member.last_name)
        country, phone = member_phone(member)
        groups[member.role].append({"id": member.id, "firstName": first, "lastName": last,
                                    "countryCode": country, "phone": phone, "email": member.email or "",
                                    "isAdmin": member.is_admin})
    return groups


def principal_member_names(principal: Principal, team_id: str) -> set[str]:
    email = normalize_email(principal.email)
    if not email:
        return set()
    return {
        normalized_name(member_name(member))
        for member in TeamMember.objects.filter(team_id=team_id, email__iexact=email)
    }


def availability_payload(item: AvailabilityNote, principal: Principal | None = None, admin_teams: frozenset[str] = frozenset()) -> dict:
    try:
        is_expired = jdatetime.date(item.year, item.month, item.day) < jdatetime.date(*availability_today())
    except (TypeError, ValueError):
        is_expired = True
    return {
        "id": item.id,
        "team_id": item.team_id,
        "team_name": TEAM_CATALOG[item.team_id]["name"],
        "member_name": canonical_name(item.member_name),
        "year": item.year,
        "month": item.month,
        "day": item.day,
        "date": f"{item.year:04d}/{item.month:02d}/{item.day:02d}",
        "shift": item.shift,
        "kind": item.kind,
        "description": item.description,
        "created_by_name": item.created_by_name,
        "created_at": item.created_at.isoformat(),
        "deleted_at": item.deleted_at.isoformat() if item.deleted_at else None,
        "is_expired": is_expired,
        "can_delete": bool(item.deleted_at is None and principal and (principal.is_admin or item.team_id in admin_teams or principal.subject == item.created_by_subject)),
    }


def template_payload(template: WorkbookTemplate, principal: Principal) -> dict:
    year, month, day = availability_today()
    if day < 16:
        year, month = (year - 1, 12) if month == 1 else (year, month - 1)
    defaults = {
        "year": year,
        "month": month,
        "day": 16,
        "count": standard_period_count(year, month),
    }
    team_ids = list(TEAM_CATALOG) if principal.is_admin else [key for key in TEAM_CATALOG if key in principal.team_ids]
    if not team_ids:
        raise APIError(403, "برای هیچ تیمی دسترسی ندارید.")
    default_team = "infra" if "infra" in team_ids else team_ids[0]
    return {
        "name_aliases": NAME_ALIASES,
        "defaults": defaults,
        "calendar": calendar_payload(**defaults),
        "months": list(enumerate(PERSIAN_MONTHS, 1)),
        "period_months": [(month, standard_period_month_label(month)) for month in range(1, 13)],
        "team_id": default_team,
        "teams": [
            {"id": key, "name": team["name"], "world": team["world"], "schema": team_schema(key)}
            for key, team in TEAM_CATALOG.items() if key in team_ids
        ],
        "users": {
            role: [{"value": name, "label": name} for name in names]
            for role, names in configured_assignment_users(default_team).items()
        },
        "assignments": {
            role: (
                template.initial_l1 if default_team == "infra" and role == "l1"
                else template.initial_l2 if default_team == "infra" and role == "l2"
                else []
            )
            for role in team_roles(default_team)
        },
    }


def validate_schedule_request(payload: dict):
    try:
        period = apply_holiday_overrides(make_period(payload["year"], payload["month"], payload["day"], payload["count"]))
    except ValueError as error:
        raise APIError(422, str(error)) from error
    if not set(payload["holidays"]).issubset({item.jalali for item in period.days}):
        raise APIError(422, "تاریخ تعطیل باید داخل بازه‌ی برنامه باشد.")
    return period


def effective_holidays(period) -> set[str]:
    return {item.jalali for item in period.days if item.is_holiday}


def availability_version(team_id: str) -> int:
    return DataRevision.objects.filter(key=f"availability:{team_id}").values_list("version", flat=True).first() or 0


def availability_requests(team_id: str, dates: set[str]) -> dict:
    result = {"unavailable": {}, "preferred": {}}
    if not dates:
        return result
    today = "/".join(f"{value:02d}" for value in availability_today())
    from app.monitoring import availability_month_filter
    for name, year, month, day, kind in AvailabilityNote.objects.filter(
        availability_month_filter(dates), team_id=team_id, deleted_at__isnull=True,
    ).values_list("member_name", "year", "month", "day", "kind"):
        date = f"{year:04d}/{month:02d}/{day:02d}"
        if kind in result and date in dates and date >= today:
            result[kind].setdefault(normalized_name(name), set()).add(date)
    return result


def availability_reservations(team_id: str, dates: set[str], *, kind="unavailable") -> dict[str, set[str]]:
    return availability_requests(team_id, dates)[kind]


def history_context(payload: dict) -> tuple[list[HistoryShift], list[HistoryShift]]:
    target_month_index = payload["year"] * 12 + payload["month"] - 1
    cutoff_year, cutoff_month_index = divmod(target_month_index - HISTORY_MONTH_LIMIT, 12)
    cutoff_month = cutoff_month_index + 1
    prior = Q(year__lt=payload["year"]) | Q(year=payload["year"], month__lt=payload["month"]) | Q(
        year=payload["year"], month=payload["month"], day__lt=payload["day"]
    )
    within_window = Q(year__gt=cutoff_year) | Q(year=cutoff_year, month__gte=cutoff_month)
    candidates = (
        Schedule.objects.prefetch_related("assignments")
        .filter(status="submitted", team_id=payload["team_id"])
        .filter(prior, within_window)
        .order_by("-year", "-month", "-day", "-revision")
    )
    schedules = []
    seen_months = set()
    for schedule in candidates:
        period = (schedule.year, schedule.month)
        if period in seen_months:
            continue
        seen_months.add(period)
        schedules.append(schedule)
        if len(schedules) == HISTORY_MONTH_LIMIT:
            break

    def shifts(items: list[Schedule]) -> list[HistoryShift]:
        return [
            HistoryShift(
                item.role,
                canonical_name(item.person_name),
                item.jalali_date,
                item.is_holiday,
                period_key=f"{item.schedule.year:04d}/{item.schedule.month:02d}/{item.schedule.day:02d}",
            )
            for schedule in reversed(items)
            for item in related(schedule.assignments)
        ]

    return shifts(schedules), shifts(schedules[:1])


def suggestion_payload(payload: dict) -> dict:
    version = availability_version(payload["team_id"])
    period = validate_schedule_request(payload)
    users = configured_assignment_users(payload["team_id"])
    dates = [item.jalali for item in period.days]
    options = options_for(payload, dates, users) if payload["team_id"] == "monitoring" else None
    recent, last = ([], []) if options and not options["use_history"] else history_context(payload)
    if options is not None:
        from app.scheduler import build_monitoring_suggestion
        try:
            assignments, notes = build_monitoring_suggestion(users, dates, effective_holidays(period), recent, last,
                                                            options=options, context=planning_context(dates))
        except ValueError as error:
            raise APIError(422, str(error)) from error
        return {"assignments": assignments, "notes": notes, "availability_version": version}
    requests = availability_requests(payload["team_id"], set(dates))
    known_members = {normalized_name(name) for names in users.values() for name in names}
    reservations = {name: values for name, values in requests["unavailable"].items() if name in known_members}
    preferred = {name: values for name, values in requests["preferred"].items() if name in known_members}
    builder = build_db_suggestion if payload["team_id"] == "db" else build_suggestion
    try:
        assignments, notes = builder(
            users,
            [item.jalali for item in period.days],
            effective_holidays(period),
            recent,
            last,
            reservations,
            preferred=preferred,
        )
    except ValueError as error:
        raise APIError(422, str(error)) from error
    notes.extend(preference_notes(assignments, dates, {name: [(date, ("oncall",)) for date in sorted(values)] for name, values in preferred.items()}))
    return {"assignments": assignments, "notes": notes, "availability_version": version}


def request_event_payload(event) -> dict:
    return {
        "id": event.id,
        "type": event.event_type,
        "actor_name": canonical_name(event.actor_name),
        "note": event.note,
        "created_at": event.created_at.isoformat(),
    }


def request_payload(item: OncallRequest, *, include_events: bool = False) -> dict:
    assignments = related(item.assignments)
    has_uploaded_workbook = getattr(item, "has_uploaded_workbook", None)
    if has_uploaded_workbook is None:
        has_uploaded_workbook = item.workbook_bytes is not None
    return {
        "id": item.id,
        "team_id": item.team_id,
        "team_name": TEAM_CATALOG[item.team_id]["name"],
        "title": item.title,
        "start": f"{item.year:04d}/{item.month:02d}/{item.day:02d}",
        "period_year": item.period_year,
        "period_month": item.period_month,
        "count": item.count,
        "status": item.status,
        "revision": item.revision,
        "submission_closed": submission_closed(item.period_year, item.period_month),
        "mattermost_sent_at": item.mattermost_sent_at.isoformat() if item.mattermost_sent_at else None,
        "mattermost_sent_channels": sent_channels(item),
        "monitoring_options": canonical_options(item.monitoring_options),
        "deleted_at": item.deleted_at.isoformat() if item.deleted_at else None,
        "requester_name": canonical_name(item.requester_name),
        "requester_email": item.requester_email,
        "created_at": item.created_at.isoformat(),
        "review_note": item.review_note,
        "source": "excel" if has_uploaded_workbook else "planner",
        "counts": {
            role: dict(Counter(canonical_name(a.person_name) for a in assignments if a.role == role and a.person_name))
            for role in dict.fromkeys((*team_roles(item.team_id), *(a.role for a in assignments)))
        },
        "holiday_count": len({a.jalali_date for a in assignments if a.is_holiday}),
        "download_url": f"/api/requests/{item.id}/export",
        "xlsx_filename": period_filename(item.year, item.month, item.day, item.count, "xlsx", team_name=TEAM_CATALOG[item.team_id]["name"]),
        "events": [request_event_payload(event) for event in related(item.events)] if include_events else [],
    }


def validate_request_assignments(payload: dict, period) -> dict:
    configured = manual_assignment_users(payload["team_id"])
    for role in team_roles(payload["team_id"]):
        selected = payload["assignments"].get(role, [])
        allowed = set(configured.get(role, []))
        if len(selected) != payload["count"] or any(name not in allowed for name in selected):
            raise APIError(422, f"انتخاب‌های {role.upper()} کامل یا معتبر نیست.")
    return validate_monitoring_plan(payload, period)


def validate_monitoring_plan(payload, period, *, partial=False):
    if payload["team_id"] != "monitoring":
        return {}
    dates = [item.jalali for item in period.days]
    options = options_for(payload, dates, configured_assignment_users("monitoring"))
    validate_plan(payload["assignments"], dates, options, planning_context(dates), partial=partial)
    return options


def request_workbook_entry(item: OncallRequest) -> tuple[str, object, list[str], list[str]]:
    period = make_period(item.year, item.month, item.day, item.count)
    assignments = related(item.assignments)
    holiday_dates = {value.jalali_date for value in assignments if value.is_holiday}
    period = replace(period, days=[
        replace(day, is_holiday=day.jalali in holiday_dates, holiday_reason=day.holiday_reason if day.jalali in holiday_dates else None)
        for day in period.days
    ])
    ordered = sorted(assignments, key=lambda value: value.position)
    return (
        item.team_id,
        period,
        [canonical_name(value.person_name) for value in ordered if value.role == "l1"],
        [canonical_name(value.person_name) for value in ordered if value.role == "l2"],
    )


def build_team_workbook(item: OncallRequest) -> bytes:
    if item.workbook_bytes:
        return bytes(item.workbook_bytes)
    if item.team_id == "monitoring":
        period = request_period(item)
        values = related(item.assignments)
        assignments = {
            role: [canonical_name(value.person_name) for value in sorted(values, key=lambda value: value.position) if value.role == role]
            for role in team_roles("monitoring")
        }
        return build_monitoring_workbook(period, assignments)
    return team_workbook_template.build_many([request_workbook_entry(item)])


def build_schedule_workbook(team_id: str, period, assignments: dict[str, list[str]], selected_template=None) -> bytes:
    assignments = canonical_assignments(assignments)
    if team_id == "monitoring":
        return build_monitoring_workbook(period, assignments)
    if selected_template:
        return selected_template.build(period, assignments["l1"], assignments.get("l2", []))
    return team_workbook_template.build(team_id, period, assignments["l1"], assignments.get("l2", []))


def build_requests_workbook(items: list[OncallRequest]) -> bytes:
    return build_merged_workbook(items)


def final_export_payload(item, *, team_id: str | None = None) -> dict:
    query = f"?{urlencode({'team_id': team_id})}" if team_id else ""
    return {
        "id": item.id,
        "year": item.year,
        "month": item.month,
        "title": item.title,
        "start": f"{item.year:04d}/{item.month:02d}/{item.day:02d}",
        "period_year": item.period_year,
        "period_month": item.period_month,
        "count": item.count,
        "revision": item.revision,
        "xlsx_placeholder": item.xlsx_placeholder,
        "created_at": item.created_at.isoformat(),
        "xlsx_download_url": f"/api/final-exports/{item.id}/xlsx{query}",
        "pdf_download_url": f"/api/final-exports/{item.id}/pdf{query}",
        "xlsx_filename": period_filename(item.year, item.month, item.day, item.count, "xlsx"),
        "pdf_filename": period_filename(item.year, item.month, item.day, item.count, "pdf"),
    }


def uploaded_xlsx_content(upload) -> bytes:
    if not upload or not upload.name.lower().endswith(".xlsx"):
        raise APIError(422, "فایل باید با پسوند xlsx باشد.")
    content = upload.read(MAX_WORKBOOK_SIZE + 1)
    if len(content) > MAX_WORKBOOK_SIZE:
        raise APIError(422, "حجم فایل اکسل باید کمتر از ۱۰ مگابایت باشد.")
    return content


def uploaded_template(upload) -> WorkbookTemplate:
    content = uploaded_xlsx_content(upload)
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2_000 or sum(entry.file_size for entry in entries) > MAX_WORKBOOK_UNCOMPRESSED_SIZE:
                raise APIError(422, "حجم بازشده‌ی فایل اکسل بیش از حد مجاز است.")
        return WorkbookTemplate(content)
    except APIError:
        raise
    except (BadZipFile, InvalidFileException, KeyError, OSError, TypeError, ValueError) as error:
        raise APIError(422, "ساختار فایل معتبر نیست؛ فایل قالب را بررسی کنید.") from error


def read_uploaded_assignments(content: bytes, team_id: str, count: int, period=None) -> dict[str, list[str]]:
    """Read standard assignment cells without validating or blocking an upload."""
    empty = {role: [""] * count for role in team_roles(team_id)}
    try:
        with ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > 2_000 or sum(entry.file_size for entry in entries) > MAX_WORKBOOK_UNCOMPRESSED_SIZE:
                if team_id == "monitoring":
                    raise APIError(422, "ساختار یا حجم بازشدهٔ فایل مانیتورینگ معتبر نیست.")
                return empty
        workbook = load_workbook(BytesIO(content), data_only=False, read_only=True)
        expected_sheet = TeamWorkbookTemplate.SHEETS.get(team_id, "Monitoring")
        sheet = next(
            (item for item in workbook.worksheets if clean_name(item.title).casefold() == expected_sheet.casefold()),
            workbook.worksheets[0],
        )
        if team_id == "monitoring":
            if period is None:
                raise APIError(422, "بازهٔ فایل مانیتورینگ مشخص نیست.")
            try:
                return read_monitoring_sheet(sheet, period, configured_assignment_users(team_id))
            finally:
                workbook.close()
        columns = {"l1": 3, "l2": 4}
        assignments = {
            role: [clean_name(str(sheet.cell(4 + index, columns[role]).value or "")) for index in range(count)]
            for role in ("l1", "l2")
        }
        workbook.close()
        return assignments
    except (BadZipFile, InvalidFileException, IndexError, KeyError, OSError, TypeError, ValueError) as error:
        if team_id == "monitoring":
            raise APIError(422, "ساختار فایل مانیتورینگ معتبر نیست؛ از قالب همین تیم استفاده کنید.") from error
        return empty
