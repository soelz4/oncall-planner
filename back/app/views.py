from __future__ import annotations

import json

import jdatetime
from django.db import connection, transaction
from django.db.models import BooleanField, Case, Max, Value, When
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from app.auth import (
    is_team_admin,
    normalize_email,
    require_any_team_admin,
    require_team_access,
    require_team_admin,
    team_admin_ids,
)
from app.exceptions import APIError
from app.data_updates import mark_changed
from app.mattermost import (
    MattermostConfigurationError, MattermostError, channel_options, configured_channels,
    default_channel_id, send_final_export, sent_channels,
)
from app.history import delete_final_history
from app.models import (
    Assignment,
    AvailabilityNote,
    CalendarHolidayOverride,
    FinalExport,
    OncallRequest,
    RequestAssignment,
    RequestEvent,
    Schedule,
    ScheduleDraft,
    ScheduleNote,
    TeamMember,
)
from app.pdf_export import build_requests_pdf
from app.reports import oncall_report
from app.serializers import (
    AvailabilityNoteSerializer,
    ExportSerializer,
    HolidayOverrideSerializer,
    MattermostSendSerializer,
    RequestIdsSerializer,
    ReviewSerializer,
    ScheduleDraftSerializer,
    SubmitSerializer,
    SuggestSerializer,
    MonitoringTeamMembersSerializer,
    TeamMembersSerializer,
    UploadRequestSerializer,
)
from app.services import (
    availability_payload,
    availability_today,
    availability_version,
    build_requests_workbook,
    build_schedule_workbook,
    build_team_workbook,
    calendar_payload,
    download_headers,
    effective_holidays,
    final_export_payload,
    member_groups_payload,
    manual_assignment_users,
    normalized_name,
    read_uploaded_assignments,
    period_fields,
    principal_member_names,
    related,
    require_open_period,
    request_payload,
    suggestion_payload,
    team_member_choices,
    template_payload,
    uploaded_xlsx_content,
    uploaded_template,
    validate_availability_date,
    validate_request_assignments,
    validate_monitoring_plan,
    validate_schedule_request,
    workbook_template,
)
from app.teams import PLANNER_GROUP, TEAM_CATALOG, team_member_groups, team_roles, team_schema
from app.names import canonical_assignments, canonical_name, canonical_options, canonical_parts
from app.monitoring import availability_month_filter
from app.workbook import make_period, period_filename, period_identity, standard_period_count


DAY_REQUEST_LIMIT = 4


def validated(serializer_class, data) -> dict:
    serializer = serializer_class(data=data)
    if not serializer.is_valid():
        raise APIError(422, "اطلاعات ارسال‌شده معتبر نیست.")
    return serializer.validated_data


def no_store(response: Response) -> Response:
    response["Cache-Control"] = "no-store"
    return response


def binary_response(content: bytes, content_type: str, filename: str, *, cache: str = "no-store, private") -> HttpResponse:
    response = HttpResponse(content, content_type=content_type)
    for key, value in download_headers(filename, cache=cache).items():
        response[key] = value
    return response


def int_query(request, name: str, *, default: int | None = None, minimum: int, maximum: int) -> int:
    raw = request.query_params.get(name, default)
    try:
        value = int(raw)
    except (TypeError, ValueError) as error:
        raise APIError(422, "پارامترهای درخواست معتبر نیستند.") from error
    if not minimum <= value <= maximum:
        raise APIError(422, "پارامترهای درخواست معتبر نیستند.")
    return value


def lock_reporting_period(year: int, month: int) -> None:
    # Covers the first revision too, when there is no existing row to lock.
    # Submission, approval, finalization and sending share this lock.
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s, %s)", [724019, year * 12 + month])


def save_draft_record(payload, principal, period, options, version):
    team_id = payload["team_id"]
    assignments = {role: payload["assignments"].get(role, [""] * payload["count"]) for role in team_roles(team_id)}
    holidays = sorted(effective_holidays(period))
    notes = payload.get("notes", []) if (
        all(all(values) for values in assignments.values())
        and sorted(set(payload.get("holidays", []))) == holidays
        and payload.get("availability_version", 0) == version
    ) else []
    item, _ = ScheduleDraft.objects.update_or_create(
        team_id=team_id, year=payload["year"], month=payload["month"], day=payload["day"],
        defaults={
            "count": payload["count"], "assignments": assignments,
            "distribution_notes": {"notes": notes, "holidays": holidays, "availability_version": version} if notes else {},
            "monitoring_options": options,
            "updated_by_subject": principal.subject, "updated_by_name": principal.name,
        },
    )
    mark_changed("draft", [team_id])
    return {
        "status": "saved", "assignments": assignments, "notes": notes, "monitoring_options": options,
        "availability_version": version, "updated_at": item.updated_at.isoformat(), "updated_by_name": item.updated_by_name,
    }


def create_request_record(
    payload: dict,
    principal,
    *,
    workbook_bytes: bytes | None = None,
    event_note: str,
    validate_assignments: bool = True,
) -> tuple[OncallRequest, dict]:
    period = validate_schedule_request(payload)
    reporting = period_fields(payload["year"], payload["month"], payload["day"], payload["count"])
    require_open_period(reporting["period_year"], reporting["period_month"])
    options = validate_request_assignments(payload, period) if validate_assignments else validate_monitoring_plan(payload, period)
    holidays = effective_holidays(period)
    with transaction.atomic():
        lock_reporting_period(reporting["period_year"], reporting["period_month"])
        require_open_period(reporting["period_year"], reporting["period_month"])
        revision = (OncallRequest.objects.filter(team_id=payload["team_id"], **reporting).aggregate(value=Max("revision"))["value"] or 0) + 1
        item = OncallRequest.objects.create(
            team_id=payload["team_id"],
            requester_subject=principal.subject,
            requester_name=principal.name,
            requester_email=principal.email,
            year=payload["year"],
            month=payload["month"],
            day=payload["day"],
            count=payload["count"],
            title=period.title,
            revision=revision,
            workbook_bytes=workbook_bytes,
            holidays_json=json.dumps(sorted(holidays), ensure_ascii=False),
            monitoring_options=options,
            status="pending",
        )
        RequestAssignment.objects.bulk_create([
            RequestAssignment(
                request=item,
                role=role,
                position=position,
                jalali_date=calendar_day.jalali,
                person_name=person,
                is_holiday=calendar_day.jalali in holidays,
            )
            for role in team_roles(payload["team_id"])
            for position, (calendar_day, person) in enumerate(zip(period.days, payload["assignments"][role]))
        ])
        RequestEvent.objects.create(
            request=item,
            event_type="created",
            actor_subject=principal.subject,
            actor_name=principal.name,
            note=event_note,
        )
        draft = save_draft_record(payload, principal, period, options, availability_version(item.team_id))
        mark_changed("requests", [item.team_id])
    return OncallRequest.objects.prefetch_related("assignments").get(pk=item.pk), draft


@api_view(["GET", "POST"])
def requests_view(request):
    principal = request.user
    if request.method == "GET":
        team_id = request.query_params.get("team_id")
        queryset = (
            OncallRequest.objects.defer("workbook_bytes")
            .annotate(has_uploaded_workbook=Case(
                When(workbook_bytes__isnull=False, then=Value(True)),
                default=Value(False),
                output_field=BooleanField(),
            ))
            .prefetch_related("assignments")
            .order_by("-created_at", "-id")
        )
        if team_id:
            require_team_access(team_id, principal)
            queryset = queryset.filter(team_id=team_id)
        elif not principal.is_admin:
            queryset = queryset.filter(team_id__in=principal.team_ids)
        result = {"items": [request_payload(item) for item in queryset]}
        if principal.is_admin:
            result["mattermost"] = channel_options()
        return no_store(Response(result))

    payload = validated(SubmitSerializer, request.data)
    require_team_admin(payload["team_id"], principal)
    item, draft = create_request_record(payload, principal, event_note="درخواست توسط تیم ارسال شد.")
    return Response({**request_payload(item), "draft": draft}, status=201)


@api_view(["POST"])
def request_upload_view(request):
    payload = validated(UploadRequestSerializer, request.data)
    require_team_admin(payload["team_id"], request.user)
    period = validate_schedule_request({**payload, "holidays": []})
    require_open_period(*period_identity(payload["year"], payload["month"], payload["day"], payload["count"]))
    workbook_bytes = uploaded_xlsx_content(payload.pop("workbook"))
    assignments = read_uploaded_assignments(workbook_bytes, payload["team_id"], payload["count"], period)
    payload.update({
        "holidays": sorted(effective_holidays(period)),
        "assignments": assignments,
    })
    item, draft = create_request_record(
        payload,
        request.user,
        workbook_bytes=workbook_bytes,
        event_note="درخواست با فایل اکسل تکمیل‌شده‌ی تیم ارسال شد.",
        validate_assignments=False,
    )
    return Response({**request_payload(item), "draft": draft}, status=201)


@api_view(["DELETE"])
def request_detail_view(request, request_id: int):
    item = OncallRequest.objects.filter(pk=request_id).first()
    if not item:
        raise APIError(404, "درخواست پیدا نشد.")
    require_team_admin(item.team_id, request.user)
    with transaction.atomic():
        lock_reporting_period(item.period_year, item.period_month)
        item.refresh_from_db()
        if item.status != "pending":
            raise APIError(409, "فقط درخواست در انتظار بررسی قابل حذف است.")
        item.status = "deleted"
        item.deleted_at = timezone.now()
        item.deleted_by = request.user.subject
        item.save(update_fields=("status", "deleted_at", "deleted_by"))
        RequestEvent.objects.create(
            request=item,
            event_type="deleted",
            actor_subject=request.user.subject,
            actor_name=request.user.name,
            note="درخواست حذف شد و برای مدیر قابل مشاهده باقی ماند.",
        )
        mark_changed("requests", [item.team_id])
    return Response(status=204)


@api_view(["POST"])
def request_review_view(request, request_id: int):
    principal = request.user
    if not principal.is_admin:
        raise APIError(403, "فقط مدیر سامانه می‌تواند درخواست را بررسی کند.")
    payload = validated(ReviewSerializer, request.data)
    with transaction.atomic():
        item = OncallRequest.objects.filter(pk=request_id).first()
        if not item:
            raise APIError(404, "درخواست پیدا نشد.")
        lock_reporting_period(item.period_year, item.period_month)
        item.refresh_from_db()
        require_open_period(item.period_year, item.period_month)
        if item.status == payload["status"] or (item.status == "completed" and payload["status"] == "approved"):
            return Response(request_payload(item))
        if item.status != "pending":
            raise APIError(409, "فقط نسخه در انتظار بررسی قابل تأیید یا رد است.")
        explanation = payload["explanation"].strip()
        if payload["status"] == "rejected" and not explanation:
            raise APIError(422, "برای رد درخواست، توضیح وارد کنید.")
        if payload["status"] == "approved":
            existing = OncallRequest.objects.filter(
                team_id=item.team_id, period_year=item.period_year, period_month=item.period_month,
            ).exclude(pk=item.pk)
            if existing.filter(revision__gt=item.revision, status__in=("approved", "completed")).exists():
                raise APIError(409, "نسخه جدیدتری از این برنامه تأیید شده است.")
            previous = list(existing.filter(revision__lt=item.revision, status__in=("pending", "approved", "completed")).only("id"))
            OncallRequest.objects.filter(pk__in=[value.pk for value in previous]).update(status="superseded")
            RequestEvent.objects.bulk_create([
                RequestEvent(request=value, event_type="superseded", actor_subject=principal.subject,
                             actor_name=principal.name, note=f"نسخه {item.revision} جایگزین این نسخه شد.")
                for value in previous
            ])
        item.status = payload["status"]
        item.review_note = explanation
        item.reviewer_subject = principal.subject
        item.reviewed_at = timezone.now()
        item.save(update_fields=("status", "review_note", "reviewer_subject", "reviewed_at"))
        RequestEvent.objects.create(
            request=item,
            event_type=payload["status"],
            actor_subject=principal.subject,
            actor_name=principal.name,
            note=explanation or "درخواست تأیید شد.",
        )
        mark_changed("requests", [item.team_id])
    item = OncallRequest.objects.prefetch_related("assignments").get(pk=item.pk)
    return Response(request_payload(item))


@api_view(["GET"])
def request_events_view(request, request_id: int):
    item = OncallRequest.objects.prefetch_related("assignments", "events").filter(pk=request_id).first()
    if not item:
        raise APIError(404, "درخواست پیدا نشد.")
    require_team_access(item.team_id, request.user)
    return Response({"request": request_payload(item, include_events=True)})


@api_view(["GET"])
def request_export_view(request, request_id: int):
    item = OncallRequest.objects.prefetch_related("assignments").filter(pk=request_id).first()
    if not item:
        raise APIError(404, "درخواست پیدا نشد.")
    require_team_access(item.team_id, request.user)
    return binary_response(
        build_team_workbook(item),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        period_filename(item.year, item.month, item.day, item.count, "xlsx", team_name=TEAM_CATALOG[item.team_id]["name"]),
        cache="no-store",
    )


def approved_requests(payload: dict) -> list[OncallRequest]:
    request_ids = list(dict.fromkeys(payload["request_ids"]))
    items = list(
        OncallRequest.objects.only("id", "period_year", "period_month")
        .filter(id__in=request_ids, status__in=("approved", "completed"))
    )
    if len(items) != len(request_ids):
        raise APIError(409, "نسخه‌های انتخاب‌شده تغییر کرده‌اند؛ فهرست درخواست‌ها را به‌روز و خروجی را دوباره بسازید.")
    periods = {(item.period_year, item.period_month) for item in items}
    if len(periods) != 1:
        raise APIError(422, "خروجی نهایی باید برای یک ماه گزارش ساخته شود.")
    year, month = periods.pop()
    # Always carry forward the latest approved version of every team. A pending
    # replacement must not remove a team's previously approved plan.
    candidates = OncallRequest.objects.defer("workbook_bytes").prefetch_related("assignments").filter(
        period_year=year, period_month=month, status__in=("approved", "completed"),
    ).order_by("team_id", "-revision")
    latest = {}
    for item in candidates:
        latest.setdefault(item.team_id, item)
    return list(latest.values())


@api_view(["POST"])
def requests_export_view(request):
    if not request.user.is_admin:
        raise APIError(403, "فقط مدیر سامانه می‌تواند خروجی نهایی بسازد.")
    items = approved_requests(validated(RequestIdsSerializer, request.data))
    if len({period_identity(item.year, item.month, item.day, item.count) for item in items}) != 1:
        raise APIError(422, "خروجی نهایی باید برای یک ماه گزارش ساخته شود.")
    workbook = build_requests_workbook(items)
    first = min(items, key=lambda value: (value.year, value.month, value.day, value.id))
    xlsx_name = period_filename(first.year, first.month, first.day, first.count, "xlsx")
    pdf_name = period_filename(first.year, first.month, first.day, first.count, "pdf")
    return Response({
        "xlsx": workbook.hex(),
        "pdf": build_requests_pdf(items, workbook_bytes=workbook).hex(),
        "filename": xlsx_name,
        "xlsx_filename": xlsx_name,
        "pdf_filename": pdf_name,
        "request_ids": [item.id for item in items],
    })


def locked_approved_requests(payload: dict) -> list[OncallRequest]:
    first = OncallRequest.objects.filter(pk=payload["request_ids"][0]).only("period_year", "period_month").first()
    if not first:
        raise APIError(404, "درخواست پیدا نشد.")
    lock_reporting_period(first.period_year, first.period_month)
    require_open_period(first.period_year, first.period_month)
    return approved_requests(payload)


@api_view(["POST"])
@transaction.atomic
def mattermost_send_view(request):
    if not request.user.is_admin:
        raise APIError(403, "فقط مدیر سامانه می‌تواند به Mattermost ارسال کند.")
    payload = validated(MattermostSendSerializer, request.data)
    try:
        channels = configured_channels()
    except MattermostConfigurationError as error:
        raise APIError(503, str(error)) from error
    if not channels:
        raise APIError(503, "کانالی برای Mattermost تنظیم نشده است.")
    channel_id = payload.get("channel_id", default_channel_id(channels))
    channel_name = next((name for name, value in channels.items() if value == channel_id), None)
    if channel_name is None:
        raise APIError(422, "کانال انتخاب‌شده برای Mattermost مجاز نیست.")
    items = locked_approved_requests(payload)
    first = min(items, key=lambda value: (value.day, value.id))
    period = make_period(first.year, first.month, first.day, first.count)
    workbook = build_requests_workbook(items)
    try:
        result = send_final_export(
            channel_id=channel_id,
            pdf_bytes=build_requests_pdf(items, workbook_bytes=workbook),
            period_label=period.title,
            request_count=len(items),
            filename_stem=period_filename(first.year, first.month, first.day, first.count, "pdf").rsplit(".", 1)[0],
        )
    except MattermostConfigurationError as error:
        raise APIError(503, str(error)) from error
    except MattermostError as error:
        raise APIError(502, str(error)) from error
    request_ids = [item.id for item in items]
    sent_at = timezone.now()
    for item in items:
        item.mattermost_sent_channels = {**sent_channels(item), channel_id: sent_at.isoformat()}
        item.mattermost_sent_at = sent_at
    OncallRequest.objects.bulk_update(items, ["mattermost_sent_at", "mattermost_sent_channels"])
    RequestEvent.objects.bulk_create([
        RequestEvent(request=item, event_type="mattermost_sent", actor_subject=request.user.subject,
                     actor_name=request.user.name, note=f"خروجی این نسخه به کانال {channel_name} در Mattermost ارسال شد.")
        for item in items
    ])
    mark_changed("requests", [item.team_id for item in items])
    return Response({"request_ids": request_ids, "mattermost_sent_at": sent_at.isoformat(),
                     "channel_id": channel_id, "channel_name": channel_name, **result})


@api_view(["POST"])
@transaction.atomic
def requests_finalize_view(request):
    if not request.user.is_admin:
        raise APIError(403, "فقط مدیر سامانه می‌تواند تاریخچه را ثبت کند.")
    items = locked_approved_requests(validated(RequestIdsSerializer, request.data))
    first = min(items, key=lambda value: (value.day, value.id))
    request_ids = sorted(item.id for item in items)
    finals = FinalExport.objects.filter(period_year=first.period_year, period_month=first.period_month)
    latest = finals.defer("xlsx_bytes", "pdf_bytes").order_by("-revision").first()
    if latest and latest.request_ids == request_ids:
        return Response({"request_ids": request_ids, "final_export": final_export_payload(latest)})

    workbook = build_requests_workbook(items)
    final = FinalExport.objects.create(
        year=first.year, month=first.month, day=first.day, count=first.count,
        title=make_period(first.year, first.month, first.day, first.count).title,
        revision=(latest.revision if latest else 0) + 1, request_ids=request_ids,
        xlsx_bytes=workbook, pdf_bytes=build_requests_pdf(items, workbook_bytes=workbook),
    )
    for item in items:
        if item.status == "completed":
            continue
        schedules = Schedule.objects.filter(
            team_id=item.team_id, period_year=item.period_year, period_month=item.period_month,
        )
        revision = max(item.revision, (schedules.aggregate(value=Max("revision"))["value"] or 0) + 1)
        schedules.filter(status="submitted").update(status="superseded")
        schedule = Schedule.objects.create(
            team_id=item.team_id, year=item.year, month=item.month, day=item.day,
            count=item.count, title=item.title, revision=revision,
            workbook_bytes=build_team_workbook(item), final_export=final,
        )
        Assignment.objects.bulk_create([
            Assignment(schedule=schedule, role=value.role, position=value.position,
                       jalali_date=value.jalali_date, person_name=canonical_name(value.person_name), is_holiday=value.is_holiday)
            for value in related(item.assignments)
        ])
        item.status = "completed"
        item.save(update_fields=("status",))
        RequestEvent.objects.create(
            request=item, event_type="finalized", actor_subject=request.user.subject,
            actor_name=request.user.name, note=f"ثبت در نسخه {final.revision} تاریخچه ماه.",
        )
    mark_changed("requests", [item.team_id for item in items])
    mark_changed("history")
    return Response({"request_ids": request_ids, "final_export": final_export_payload(final)})


@api_view(["GET"])
def oncall_report_view(request):
    if not request.user.is_admin:
        raise APIError(403, "گزارش‌ها فقط برای مدیران سامانه در دسترس هستند.")
    months = int_query(request, "months", default=6, minimum=1, maximum=24)
    return no_store(Response(oncall_report(months)))


@api_view(["GET"])
def team_report_view(request, team_id: str):
    require_team_access(team_id, request.user)
    months = int_query(request, "months", default=6, minimum=1, maximum=24)
    return no_store(Response(oncall_report(months, team_id=team_id)))


@api_view(["GET"])
def final_exports_view(request):
    team_id = final_history_access(request)
    queryset = FinalExport.objects.defer("xlsx_bytes", "pdf_bytes")
    periods = list(queryset.values("period_year", "period_month").distinct().order_by("-period_year", "-period_month"))
    items = queryset.order_by("-period_year", "-period_month", "-revision", "-id")
    if "period_year" in request.query_params or "period_month" in request.query_params:
        items = items.filter(
            period_year=int_query(request, "period_year", minimum=1300, maximum=1500),
            period_month=int_query(request, "period_month", minimum=1, maximum=12),
        )
    else:
        items = items[:int_query(request, "limit", default=100, minimum=1, maximum=100)]
    return no_store(Response({"items": [final_export_payload(item, team_id=team_id) for item in items], "periods": periods}))


def final_history_access(request) -> str | None:
    team_id = request.query_params.get("team_id")
    if request.method == "GET" and team_id:
        require_team_access(team_id, request.user)
        return team_id
    if not request.user.is_admin:
        raise APIError(403, "مدیریت تاریخچه نهایی فقط در دسترس مدیر سامانه است.")
    return None


@api_view(["GET", "DELETE"])
def final_export_detail_view(request, export_id: int, extension: str | None = None):
    final_history_access(request)
    queryset = FinalExport.objects.defer("xlsx_bytes", "pdf_bytes") if request.method == "DELETE" else FinalExport.objects.all()
    item = queryset.filter(pk=export_id).first()
    if not item:
        raise APIError(404, "خروجی نهایی پیدا نشد.")
    if request.method == "DELETE":
        with transaction.atomic():
            lock_reporting_period(item.period_year, item.period_month)
            item = FinalExport.objects.defer("xlsx_bytes", "pdf_bytes").filter(pk=export_id).first()
            if not item:
                raise APIError(404, "خروجی نهایی پیدا نشد.")
            delete_final_history(item, request.user)
        return Response(status=204)
    if extension == "xlsx":
        return binary_response(item.xlsx_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", period_filename(item.year, item.month, item.day, item.count, "xlsx"))
    if extension == "pdf":
        return binary_response(item.pdf_bytes, "application/pdf", period_filename(item.year, item.month, item.day, item.count, "pdf"))
    raise APIError(404, "مسیر API پیدا نشد.")


@api_view(["GET"])
def config_view(request):
    return no_store(Response(template_payload(workbook_template, request.user)))


@api_view(["GET"])
def teams_view(request):
    return Response({"items": [
        {"id": key, "name": team["name"], "world": team["world"]}
        for key, team in TEAM_CATALOG.items()
        if request.user.is_admin or key in request.user.team_ids
    ]})


@api_view(["GET"])
def profile_view(request):
    return Response({
        "subject": request.user.subject,
        "name": canonical_name(request.user.name),
        "email": request.user.email,
        "is_admin": request.user.is_admin,
        "teams": sorted(request.user.team_ids),
        "admin_teams": sorted(team_admin_ids(request.user)),
    })


@api_view(["GET", "POST"])
@transaction.atomic
def availability_notes_view(request):
    principal = request.user
    if request.method == "GET":
        team_id = request.query_params.get("team_id")
        include_deleted = request.query_params.get("include_deleted", "false").lower() in {"1", "true", "yes"}
        kind = request.query_params.get("kind", "unavailable")
        if kind not in {"all", "unavailable", "preferred"}:
            raise APIError(422, "نوع درخواست روز معتبر نیست.")
        queryset = AvailabilityNote.objects.all()
        if kind != "all":
            queryset = queryset.filter(kind=kind)
        if team_id:
            require_team_access(team_id, principal)
            queryset = queryset.filter(team_id=team_id)
        elif not principal.is_admin:
            queryset = queryset.filter(team_id__in=principal.team_ids)
        if not include_deleted:
            queryset = queryset.filter(deleted_at__isnull=True)
        queryset = queryset.order_by("year", "month", "day", "-created_at", "-id")
        year, month, day = availability_today()
        admins = team_admin_ids(principal)
        version = availability_version(team_id) if team_id else 0
        return no_store(Response({
            "items": [availability_payload(item, principal, admins) for item in queryset],
            "today": {"year": year, "month": month, "day": day},
            "availability_version": version,
            "limit_per_kind": DAY_REQUEST_LIMIT,
        }))

    payload = validated(AvailabilityNoteSerializer, request.data)
    if payload["team_id"] != "monitoring" and payload["shift"] != "all":
        raise APIError(422, "انتخاب شیفت درخواست فقط برای مانیتورینگ فعال است.")
    require_team_access(payload["team_id"], principal)
    target = validate_availability_date(payload["year"], payload["month"], payload["day"])
    description = payload["description"].strip()
    choices = team_member_choices(payload["team_id"])
    selected = choices.get(normalized_name(payload["member_name"]))
    if not selected:
        raise APIError(422, "عضو انتخاب‌شده در این تیم وجود ندارد.")
    if not is_team_admin(payload["team_id"], principal) and normalized_name(selected) not in principal_member_names(principal, payload["team_id"]):
        raise APIError(403, "کاربران عادی فقط می‌توانند برای خودشان درخواست روز ثبت کنند.")
    if target.day >= 16:
        start_year, start_month = target.year, target.month
    elif target.month == 1:
        start_year, start_month = target.year - 1, 12
    else:
        start_year, start_month = target.year, target.month - 1
    period = make_period(start_year, start_month, 16, standard_period_count(start_year, start_month))
    period_dates = {item.jalali for item in period.days}
    if connection.vendor == "postgresql":
        # Keep the quota check and insert together across concurrent submissions.
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", [f"availability:{payload['team_id']}"])
    existing = [(year, month, day, shift, kind) for name, year, month, day, shift, kind in AvailabilityNote.objects.filter(
        availability_month_filter(period_dates), team_id=payload["team_id"], deleted_at__isnull=True,
    ).values_list("member_name", "year", "month", "day", "shift", "kind") if canonical_name(name) == selected]
    used_dates = {
        f"{year:04d}/{month:02d}/{day:02d}"
        for year, month, day, shift, kind in existing
        if kind == payload["kind"] and f"{year:04d}/{month:02d}/{day:02d}" in period_dates
    }
    selected_date = f"{target.year:04d}/{target.month:02d}/{target.day:02d}"
    shifts_for = lambda shift: {"morning", "night"} if shift == "all" else {shift}
    same_day = [(shift, kind) for year, month, day, shift, kind in existing if (year, month, day) == (target.year, target.month, target.day)]
    if any(kind == payload["kind"] and shifts_for(shift) & shifts_for(payload["shift"]) for shift, kind in same_day):
        raise APIError(409, "برای این همکار و شیفت، درخواست هم‌پوشان ثبت شده است؛ ابتدا درخواست قبلی را حذف کنید.")
    combined = [*same_day, (payload["shift"], payload["kind"])]
    blocked = {value for shift, kind in combined if kind == "unavailable" for value in shifts_for(shift)}
    if any(shifts_for(shift) <= blocked for shift, kind in combined if kind == "preferred"):
        raise APIError(409, "درخواست آنکالی با عدم آنکالی همین روز تعارض دارد؛ ابتدا درخواست قبلی را حذف کنید.")
    if selected_date not in used_dates and len(used_dates) >= DAY_REQUEST_LIMIT:
        label = "عدم آنکالی" if payload["kind"] == "unavailable" else "درخواست آنکالی"
        raise APIError(422, f"برای هر همکار حداکثر ۴ روز {label} در هر دورهٔ ۱۶ تا ۱۵ قابل ثبت است؛ برای تغییر روز، ابتدا یک درخواست قبلی را حذف کنید.")
    item = AvailabilityNote.objects.create(
        team_id=payload["team_id"],
        member_name=selected,
        year=payload["year"],
        month=payload["month"],
        day=payload["day"],
        shift=payload["shift"],
        kind=payload["kind"],
        description=description,
        created_by_subject=principal.subject,
        created_by_name=principal.name,
        created_by_email=principal.email,
    )
    mark_changed("availability", [item.team_id])
    return Response({**availability_payload(item, principal, team_admin_ids(principal)), "availability_version": availability_version(item.team_id)}, status=201)


@api_view(["DELETE"])
@transaction.atomic
def availability_note_detail_view(request, note_id: int):
    item = AvailabilityNote.objects.filter(pk=note_id).first()
    if not item:
        raise APIError(404, "درخواست روز پیدا نشد.")
    require_team_access(item.team_id, request.user)
    if not is_team_admin(item.team_id, request.user) and item.created_by_subject != request.user.subject:
        raise APIError(403, "فقط ثبت‌کننده یا مدیر همین تیم می‌تواند این درخواست را حذف کند.")
    if item.deleted_at is None:
        item.deleted_at = timezone.now()
        item.deleted_by = request.user.subject
        item.save(update_fields=("deleted_at", "deleted_by"))
        mark_changed("availability", [item.team_id])
    return Response(status=204)


@api_view(["GET", "PUT"])
def team_members_view(request, team_id: str):
    if team_id not in TEAM_CATALOG:
        raise APIError(404, "تیم پیدا نشد.")
    principal = request.user
    groups = team_member_groups(team_id)
    if request.method == "GET":
        require_team_access(team_id, principal)
        return Response({
            "team_id": team_id,
            "schema": team_schema(team_id),
            "members": member_groups_payload(team_id),
        })

    require_team_admin(team_id, principal)
    serializer = MonitoringTeamMembersSerializer if team_id == "monitoring" else TeamMembersSerializer
    payload = validated(serializer, request.data)
    # Old clients do not know the optional non-rostered group; retain it.
    if PLANNER_GROUP not in request.data:
        payload[PLANNER_GROUP] = list(TeamMember.objects.filter(team_id=team_id, role=PLANNER_GROUP).values(
            "first_name", "last_name", "country_code", "phone", "email", "is_admin",
        ))
    for role in groups:
        for member in payload[role]:
            member["first_name"], member["last_name"] = canonical_parts(member["first_name"], member["last_name"])
            if role == PLANNER_GROUP:
                member["is_admin"] = True
        names = [normalized_name(f"{member['first_name']} {member['last_name']}") for member in payload[role]]
        if len(names) != len(set(names)):
            raise APIError(422, "یک همکار با چند نگارش نام در یک گروه ثبت شده است.")
    if team_id == "monitoring":
        names = [
            normalized_name(f"{member['first_name']} {member['last_name']}")
            for group in groups for member in payload[group]
        ]
        if len(set(names)) != len(names):
            raise APIError(422, "هر عضو مانیتورینگ باید فقط در یک گروه ثبت شود.")
    if not principal.is_admin:
        admin_emails = {
            normalize_email(member["email"])
            for role in groups
            for member in payload[role]
            if member["is_admin"] and normalize_email(member["email"])
        }
        if normalize_email(principal.email) not in admin_emails:
            raise APIError(422, "مدیر تیم نمی‌تواند دسترسی مدیریت خودش را حذف کند.")
    if any(member["is_admin"] and not normalize_email(member["email"]) for role in groups for member in payload[role]):
        raise APIError(422, "برای مدیر تیم باید ایمیل ثبت شود.")
    with transaction.atomic():
        TeamMember.objects.filter(team_id=team_id).delete()
        TeamMember.objects.bulk_create([
            TeamMember(
                team_id=team_id,
                role=role,
                first_name=member["first_name"].strip(),
                last_name=member["last_name"].strip(),
                country_code=member["country_code"].strip() or "+98",
                phone=member["phone"].strip(),
                email=member["email"].strip().lower(),
                is_admin=member["is_admin"],
            )
            for role in groups
            for member in payload[role]
        ])
        mark_changed("members", [team_id])
    return Response({"status": "saved", "members": member_groups_payload(team_id)})


@api_view(["GET", "PUT"])
@transaction.atomic
def schedule_draft_view(request, team_id: str):
    if team_id not in TEAM_CATALOG:
        raise APIError(404, "تیم پیدا نشد.")
    require_team_access(team_id, request.user)
    if request.method == "GET":
        payload = {
            "team_id": team_id,
            "year": int_query(request, "year", minimum=1300, maximum=1499),
            "month": int_query(request, "month", minimum=1, maximum=12),
            "day": int_query(request, "day", minimum=1, maximum=31),
            "count": int_query(request, "count", minimum=1, maximum=31),
        }
    else:
        require_team_admin(team_id, request.user)
        payload = validated(ScheduleDraftSerializer, {**request.data, "team_id": team_id})
    period = validate_schedule_request({**payload, "holidays": []})
    holidays = sorted(effective_holidays(period))
    roles = team_roles(team_id)
    item = ScheduleDraft.objects.filter(
        team_id=team_id,
        year=payload["year"],
        month=payload["month"],
        day=payload["day"],
    ).first()
    version = availability_version(team_id)
    if request.method == "GET":
        stored = canonical_assignments(item.assignments) if item else {}
        allowed = {role: set(values) for role, values in manual_assignment_users(team_id).items()}
        assignments = {
            role: [value if value in allowed[role] else "" for value in stored.get(role, [])]
            if len(stored.get(role, [])) == payload["count"] else [""] * payload["count"]
            for role in roles
        }
        distribution = item.distribution_notes if item else {}
        notes = distribution.get("notes", []) if (
            item and item.count == payload["count"] and assignments == stored
            and all(all(values) for values in assignments.values())
            and distribution.get("holidays") == holidays
            and distribution.get("availability_version", 0) == version
        ) else []
        return no_store(Response({
            "exists": item is not None,
            "assignments": assignments,
            "notes": notes,
            "monitoring_options": canonical_options(item.monitoring_options) if item else {},
            "availability_version": version,
            "updated_at": item.updated_at.isoformat() if item else None,
            "updated_by_name": item.updated_by_name if item else "",
        }))

    assignments = payload["assignments"]
    if item and "monitoring_options" not in request.data:
        payload["monitoring_options"] = item.monitoring_options
    if set(assignments) != set(roles):
        raise APIError(422, "ساختار برنامه با تیم انتخاب‌شده هماهنگ نیست.")
    allowed = manual_assignment_users(team_id)
    for role in roles:
        values = assignments[role]
        if len(values) != payload["count"] or any(value and value not in set(allowed[role]) for value in values):
            raise APIError(422, "برنامه ذخیره‌شده شامل انتخاب ناقص یا نامعتبر است.")
    options = validate_monitoring_plan(payload, period, partial=not all(all(values) for values in assignments.values()))
    return no_store(Response(save_draft_record(payload, request.user, period, options, version)))


@api_view(["GET"])
def team_template_view(request, team_id: str):
    require_team_access(team_id, request.user)
    year = int_query(request, "year", minimum=1300, maximum=1499)
    month = int_query(request, "month", minimum=1, maximum=12)
    day = int_query(request, "day", minimum=1, maximum=31)
    count = int_query(request, "count", minimum=1, maximum=31)
    try:
        period = validate_schedule_request({"year": year, "month": month, "day": day, "count": count, "holidays": []})
    except ValueError as error:
        raise APIError(422, str(error)) from error
    content = build_schedule_workbook(
        team_id,
        period,
        {role: [""] * len(period.days) for role in team_roles(team_id)},
    )
    return binary_response(
        content,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        period_filename(year, month, day, count, "xlsx", team_name=f"قالب {TEAM_CATALOG[team_id]['name']}"),
    )


@api_view(["POST"])
def workbook_view(request):
    require_any_team_admin(request.user)
    uploaded_template(request.FILES.get("workbook"))
    return no_store(Response(template_payload(workbook_template, request.user)))


@api_view(["GET", "PUT"])
@permission_classes([AllowAny])
@transaction.atomic
def calendar_view(request):
    if request.method == "GET":
        return Response(calendar_payload(
            int_query(request, "year", minimum=1300, maximum=1499),
            int_query(request, "month", minimum=1, maximum=12),
            int_query(request, "day", minimum=1, maximum=31),
            int_query(request, "count", minimum=1, maximum=31),
        ))
    if request.user is None:
        raise APIError(401, "ورود به سامانه الزامی است.")
    if not request.user.is_admin:
        raise APIError(403, "فقط مدیر سامانه می‌تواند تقویم تعطیلات را تغییر دهد.")
    payload = validated(HolidayOverrideSerializer, request.data)
    year, month, day = (int(value) for value in payload["date"].split("/"))
    try:
        default_day = make_period(year, month, day, 1).days[0]
    except ValueError as error:
        raise APIError(422, str(error)) from error
    if payload["is_holiday"] == default_day.is_holiday:
        CalendarHolidayOverride.objects.filter(pk=payload["date"]).delete()
    else:
        CalendarHolidayOverride.objects.update_or_create(
            jalali_date=payload["date"],
            defaults={"is_holiday": payload["is_holiday"], "updated_by_subject": request.user.subject},
        )
    mark_changed("calendar")
    return Response(calendar_payload(year, month, day, 1)["days"][0])


@api_view(["POST"])
def export_view(request):
    try:
        raw = json.loads(request.data.get("schedule", ""))
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise APIError(422, "اطلاعات برنامه معتبر نیست.") from error
    payload = validated(ExportSerializer, raw)
    require_team_admin(payload["team_id"], request.user)
    selected_template = uploaded_template(request.FILES.get("workbook")) if request.FILES.get("workbook") else None
    period = validate_schedule_request({**payload, "holidays": []})
    assignments = payload["assignments"] or {"l1": payload["l1"], "l2": payload["l2"]}
    roles = team_roles(payload["team_id"])
    if any(len(assignments.get(role, [])) != payload["count"] for role in roles):
        raise APIError(422, "برای تمام روزها باید مسئول هر لایه انتخاب شود.")
    users = manual_assignment_users(payload["team_id"])
    for role in roles:
        if any(name not in set(users.get(role, [])) for name in assignments[role]):
            raise APIError(422, f"یکی از اعضای انتخاب‌شده برای {role.upper()} معتبر نیست.")
    validate_monitoring_plan({**payload, "assignments": assignments}, period)
    content = build_schedule_workbook(payload["team_id"], period, assignments, selected_template)
    response = binary_response(
        content,
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        period_filename(
            payload["year"], payload["month"], payload["day"], payload["count"], "xlsx",
            team_name=TEAM_CATALOG[payload["team_id"]]["name"],
        ),
        cache="no-store, private, max-age=0",
    )
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


@api_view(["POST"])
def schedule_suggest_view(request):
    payload = validated(SuggestSerializer, request.data)
    require_team_admin(payload["team_id"], request.user)
    return no_store(Response(suggestion_payload(payload)))


@api_view(["POST"])
def schedule_insights_view(request):
    payload = validated(SuggestSerializer, request.data)
    require_team_access(payload["team_id"], request.user)
    return no_store(Response({"notes": suggestion_payload(payload)["notes"]}))


@api_view(["GET", "POST"])
def schedules_view(request):
    principal = request.user
    if request.method == "GET":
        limit = int_query(request, "limit", default=100, minimum=1, maximum=100)
        team_id = request.query_params.get("team_id")
        queryset = Schedule.objects.defer("workbook_bytes").prefetch_related("assignments", "notes").order_by("-created_at", "-id")
        if team_id:
            require_team_access(team_id, principal)
            queryset = queryset.filter(team_id=team_id)
        elif not principal.is_admin:
            queryset = queryset.filter(team_id__in=principal.team_ids)
        schedules = list(queryset[:limit])
        items = []
        for schedule in schedules:
            assignments = related(schedule.assignments)
            items.append({
                "id": schedule.id,
                "team_id": schedule.team_id,
                "team_name": TEAM_CATALOG[schedule.team_id]["name"],
                "title": schedule.title,
                "start": f"{schedule.year:04d}/{schedule.month:02d}/{schedule.day:02d}",
                "period_year": schedule.period_year,
                "period_month": schedule.period_month,
                "count": schedule.count,
                "revision": schedule.revision,
                "status": schedule.status,
                "created_at": schedule.created_at.isoformat(),
                "holiday_count": len({value.jalali_date for value in assignments if value.is_holiday}),
                "notes": [note.message for note in related(schedule.notes) if note.message and note.code not in {"real-import", "request"}],
                "download_url": f"/api/schedules/{schedule.id}/export",
                "has_final_export": schedule.final_export_id is not None,
                "xlsx_filename": period_filename(schedule.year, schedule.month, schedule.day, schedule.count, "xlsx"),
            })
        return no_store(Response({"items": items}))

    payload = validated(SubmitSerializer, request.data)
    if not principal.is_admin:
        raise APIError(403, "ثبت تاریخچه فقط در دسترس مدیر سامانه است؛ برنامه تیم را به‌صورت درخواست ارسال کنید.")
    require_team_admin(payload["team_id"], principal)
    period = validate_schedule_request(payload)
    reporting = period_fields(payload["year"], payload["month"], payload["day"], payload["count"])
    require_open_period(reporting["period_year"], reporting["period_month"])
    validate_request_assignments(payload, period)
    suggested = suggestion_payload(payload)
    manual_changes = sum(
        actual != expected
        for role in team_roles(payload["team_id"])
        for actual, expected in zip(payload["assignments"][role], suggested["assignments"][role])
    )
    notes = list(suggested["notes"])
    if manual_changes:
        notes.append(f"پیش از ثبت نهایی، {manual_changes} انتخاب نسبت به پیشنهاد خودکار تغییر دستی داشت.")
    with transaction.atomic():
        lock_reporting_period(reporting["period_year"], reporting["period_month"])
        require_open_period(reporting["period_year"], reporting["period_month"])
        schedules = Schedule.objects.select_for_update().filter(
            team_id=payload["team_id"], **reporting,
        )
        revision = (schedules.aggregate(value=Max("revision"))["value"] or 0) + 1
        schedules.filter(status="submitted").update(status="superseded")
        schedule = Schedule.objects.create(
            team_id=payload["team_id"],
            year=payload["year"],
            month=payload["month"],
            day=payload["day"],
            count=payload["count"],
            title=period.title,
            revision=revision,
            workbook_bytes=build_schedule_workbook(payload["team_id"], period, payload["assignments"]),
        )
        holidays = effective_holidays(period)
        Assignment.objects.bulk_create([
            Assignment(
                schedule=schedule,
                role=role,
                position=position,
                jalali_date=day.jalali,
                person_name=person,
                is_holiday=day.jalali in holidays,
            )
            for role in team_roles(payload["team_id"])
            for position, (day, person) in enumerate(zip(period.days, payload["assignments"][role]))
        ])
        ScheduleNote.objects.bulk_create([ScheduleNote(schedule=schedule, code="fairness", message=note) for note in notes])
        mark_changed("history")
    return Response({"id": schedule.id, "revision": schedule.revision, "notes": notes}, status=201)


@api_view(["GET"])
def schedule_detail_view(request, schedule_id: int):
    schedule = Schedule.objects.prefetch_related("assignments", "notes").filter(pk=schedule_id).first()
    if not schedule:
        raise APIError(404, "این سابقه پیدا نشد." if request.method == "DELETE" else "فایل این سابقه در دسترس نیست.")
    require_team_access(schedule.team_id, request.user)
    final_export = schedule.final_export
    if not final_export:
        if schedule.workbook_bytes:
            return binary_response(bytes(schedule.workbook_bytes),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                period_filename(schedule.year, schedule.month, schedule.day, schedule.count, "xlsx", team_name=TEAM_CATALOG[schedule.team_id]["name"]),
            )
        raise APIError(409, "فایل این نسخه در دسترس نیست.")
    return binary_response(
        bytes(final_export.xlsx_bytes),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        period_filename(final_export.year, final_export.month, final_export.day, final_export.count, "xlsx"),
    )


@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def health_view(request):
    return Response({"status": "ok"})


@api_view(["GET"])
@authentication_classes([])
@permission_classes([])
def readiness_view(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception as error:
        raise APIError(503, "database unavailable") from error
    return Response({"status": "ready"})
