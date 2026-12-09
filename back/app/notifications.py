"""A small inbox derived from the existing request audit trail; no delivery jobs."""

from datetime import timedelta
from urllib.parse import urlencode

from django.db.models import Count, Max, Q, Value
from django.db.models.functions import Greatest
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import api_view
from rest_framework.response import Response

from app.auth import team_admin_ids
from app.data_updates import data_versions
from app.models import NotificationState, OncallRequest, RequestEvent
from app.services import availability_today
from app.teams import TEAM_CATALOG
from app.workbook import standard_period_count


TEAM_EVENTS = ("created", "approved", "rejected", "finalized", "history_deleted", "mattermost_sent")
TITLES = {
    "created": "درخواست ارسال شد",
    "approved": "درخواست تأیید شد",
    "rejected": "درخواست نیاز به اصلاح دارد",
    "finalized": "برنامه در تاریخچه ثبت شد",
    "history_deleted": "نسخه‌ای از تاریخچه حذف شد",
    "mattermost_sent": "برنامه به Mattermost ارسال شد",
    "deleted": "درخواست پس گرفته شد",
}


class ReadNotificationsSerializer(serializers.Serializer):
    through_event_id = serializers.IntegerField(min_value=0, max_value=2**63 - 1)
    reminder_day = serializers.CharField(max_length=10, allow_blank=True, default="")


def scoped_events(principal, admin_teams):
    events = RequestEvent.objects.filter(created_at__gte=timezone.now() - timedelta(days=30))
    if principal.is_admin:
        return events.filter(event_type__in=("created", "deleted"))
    return events.filter(request__team_id__in=admin_teams, event_type__in=TEAM_EVENTS)


def submission_reminder(principal, admin_teams, read_day):
    year, month, day = availability_today()  # Persian calendar, Asia/Tehran.
    if principal.is_admin or not admin_teams or not 10 <= day <= 15:
        return None
    submitted = set(OncallRequest.objects.filter(
        team_id__in=admin_teams, period_year=year, period_month=month,
        status__in=("pending", "approved", "completed"),
    ).values_list("team_id", flat=True))
    missing = sorted(admin_teams - submitted)
    if not missing:
        return None
    date = f"{year:04d}-{month:02d}-{day:02d}"
    names = "، ".join(TEAM_CATALOG[team]["name"] for team in missing)
    start_year, start_month = (year, month - 1) if month > 1 else (year - 1, 12)
    return {
        "id": f"reminder:{date}", "event_id": None, "reminder_day": date,
        "title": "آخرین روز ارسال برنامه" if day == 15 else "یادآوری ارسال برنامه",
        "body": f"{names}: برنامه ماه {year}/{month:02d} هنوز ارسال نشده است. مهلت ارسال تا پایان روز ۱۵ است.",
        "href": "/?" + urlencode({"team": missing[0], "year": start_year, "month": start_month,
                                    "day": 16, "count": standard_period_count(start_year, start_month)}),
        "created_at": timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0).isoformat(),
        "unread": read_day < date, "notify": True,
    }


def event_payload(event, principal, read_event_id):
    kind = event["event_type"]
    team = event["request__team_id"]
    year, month = event["request__period_year"], event["request__period_month"]
    revision = event["request__revision"]
    title = TITLES[kind]
    if principal.is_admin and kind == "created":
        title = "نسخه اصلاح‌شده دریافت شد" if revision > 1 else "درخواست جدید دریافت شد"
    body = f"{TEAM_CATALOG[team]['name']} · ماه {year}/{month:02d} · نسخه {revision}"
    if kind in ("rejected", "history_deleted") and event["note"]:
        body += f" — {event['note']}"
    query = {"period_year": year, "period_month": month, "request": event["request_id"]}
    if not principal.is_admin:
        query.update(team=team, tab="requests")
        query.update({field: event[f"request__{field}"] for field in ("year", "month", "day", "count")})
    return {
        "id": f"event:{event['id']}", "event_id": event["id"], "reminder_day": "",
        "title": title, "body": body,
        "href": ("/admin?" if principal.is_admin else "/?") + urlencode(query),
        "created_at": event["created_at"].isoformat(),
        "unread": event["id"] > read_event_id,
        "notify": event["actor_subject"] != principal.subject,
    }


@api_view(["GET", "POST"])
def notifications_view(request):
    principal = request.user
    admin_teams = team_admin_ids(principal)
    events = scoped_events(principal, admin_teams)
    if request.method == "POST":
        payload = ReadNotificationsSerializer(data=request.data)
        payload.is_valid(raise_exception=True)
        through = events.filter(id__lte=payload.validated_data["through_event_id"]).aggregate(value=Max("id"))["value"] or 0
        reminder = submission_reminder(principal, admin_teams, "")
        day = payload.validated_data["reminder_day"]
        day = day if reminder and day == reminder["reminder_day"] else ""
        NotificationState.objects.get_or_create(subject=principal.subject)
        # Concurrent tabs may acknowledge older snapshots; never move backwards.
        NotificationState.objects.filter(subject=principal.subject).update(
            read_event_id=Greatest("read_event_id", Value(through)),
            reminder_read_day=Greatest("reminder_read_day", Value(day)),
        )
        return Response(status=204)

    state = NotificationState.objects.filter(subject=principal.subject).first()
    read_id = state.read_event_id if state else 0
    totals = events.aggregate(latest=Max("id"), unread=Count("id", filter=Q(id__gt=read_id)))
    # Bound the snapshot so a newly committed event is not acknowledged unseen.
    rows = events.filter(id__lte=totals["latest"] or 0).order_by("-id").values(
        "id", "event_type", "actor_subject", "note", "created_at", "request_id",
        "request__team_id", "request__period_year", "request__period_month", "request__revision",
        "request__year", "request__month", "request__day", "request__count",
    )[:50]
    items = [event_payload(row, principal, read_id) for row in rows]
    reminder = submission_reminder(principal, admin_teams, state.reminder_read_day if state else "")
    if reminder:
        items.insert(0, reminder)
    response = Response({
        "data_versions": data_versions(principal),
        "items": items, "unread_count": totals["unread"] + int(bool(reminder and reminder["unread"])),
        "latest_event_id": totals["latest"] or 0,
        "reminder_day": reminder["reminder_day"] if reminder else "",
    })
    response["Cache-Control"] = "no-store, private"
    return response
