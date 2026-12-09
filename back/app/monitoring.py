"""Monitoring planning rules shared by auto-fill and write validation."""
from datetime import timedelta

import jdatetime
from django.db.models import Q

from app.exceptions import APIError
from app.models import Assignment, AvailabilityNote
from app.serializers import MonitoringOptionsSerializer
from app.teams import monitoring_rule_shifts as rule_shifts, monitoring_slot
from app.workbook import clean_name


def availability_month_filter(dates):
    scope = Q()
    for year, month in {tuple(map(int, date.split("/")[:2])) for date in dates}:
        scope |= Q(year=year, month=month)
    return scope


def options_for(payload, dates, users):
    serializer = MonitoringOptionsSerializer(data=payload.get("monitoring_options", {}))
    if not serializer.is_valid():
        raise APIError(422, "تنظیمات چیدمان مانیتورینگ معتبر نیست؛ دو همکار متفاوت و بازه را انتخاب کنید.")
    options = dict(serializer.validated_data)
    names = {clean_name(name) for values in users.values() for name in values}
    pairs = []
    for rule in options["pairs"]:
        rule = dict(rule)
        first, second = clean_name(rule["first"]), clean_name(rule["second"])
        if first == second or first not in names or second not in names:
            raise APIError(422, "در هر قانون، دو عضو متفاوت از مانیتورینگ را انتخاب کنید.")
        if rule["date"] and rule["date"] not in dates:
            raise APIError(422, "روز قانون همراهی باید داخل دورهٔ انتخاب‌شده باشد.")
        rule.update(first=first, second=second)
        if rule not in pairs:
            pairs.append(rule)
    blocked = {
        (tuple(sorted((rule["first"], rule["second"]))), date, shift)
        for rule in pairs if rule["kind"] == "apart"
        for date in ([rule["date"]] if rule["date"] else dates) for shift in rule_shifts(rule)
    }
    for rule in pairs:
        key = tuple(sorted((rule["first"], rule["second"])))
        if rule["kind"] == "together" and all(
            (key, date, shift) in blocked
            for date in ([rule["date"]] if rule["date"] else dates) for shift in rule_shifts(rule)
        ):
            raise APIError(422, f"قوانین کنار هم بودن و نبودن برای {rule['first']} و {rule['second']} متناقض است.")
    options["pairs"] = pairs
    return options


def planning_context(dates):
    first = jdatetime.date(*(int(value) for value in dates[0].split("/")))
    last = jdatetime.date(*(int(value) for value in dates[-1].split("/")))
    previous, following = str(first - timedelta(days=1)).replace("-", "/"), str(last + timedelta(days=1)).replace("-", "/")
    previous_nights, next_workers = set(), set()
    for role, name, date in Assignment.objects.filter(
        schedule__team_id="monitoring", schedule__status="submitted", jalali_date__in=(previous, following),
    ).values_list("role", "person_name", "jalali_date"):
        if date == previous and monitoring_slot(role).get("shift") == "night":
            previous_nights.add(clean_name(name))
        if date == following:
            next_workers.add(clean_name(name))
    unavailable, preferred = {}, {}
    for name, year, month, day, shift, kind in AvailabilityNote.objects.filter(
        availability_month_filter(dates), team_id="monitoring", deleted_at__isnull=True,
    ).values_list("member_name", "year", "month", "day", "shift", "kind"):
        date = f"{year:04d}/{month:02d}/{day:02d}"
        if date in dates:
            if kind == "preferred":
                preferred.setdefault(clean_name(name), []).append((date, ("morning", "night") if shift == "all" else (shift,)))
                continue
            for value in (("morning", "night") if shift == "all" else (shift,)):
                unavailable.setdefault(clean_name(name), set()).add((date, value))
    return dict(previous_nights=previous_nights, next_workers=next_workers, unavailable=unavailable, preferred=preferred)


def validate_plan(assignments, dates, options, context, *, partial=False):
    daily = {(date, shift): set() for date in dates for shift in ("morning", "night")}
    for role, values in assignments.items():
        shift = monitoring_slot(role).get("shift")
        if shift not in ("morning", "night"):
            continue
        for date, raw in zip(dates, values):
            name = clean_name(raw)
            if not name:
                continue
            if name in daily[date, "morning"] | daily[date, "night"]:
                raise APIError(422, f"{name} در {date} بیش از یک شیفت دارد.")
            if (date, shift) in context["unavailable"].get(name, set()):
                label = "صبح" if shift == "morning" else "شب"
                raise APIError(422, f"{name} در شیفت {label} روز {date} عدم آنکالی دارد.")
            daily[date, shift].add(name)
    previous_nights = context["previous_nights"]
    for date in dates:
        conflict = previous_nights & (daily[date, "morning"] | daily[date, "night"])
        if conflict:
            raise APIError(422, f"{sorted(conflict)[0]} در {date} باید پس از شیفت شب روز قبل استراحت کند.")
        previous_nights = daily[date, "night"]
    if previous_nights & context["next_workers"]:
        raise APIError(422, "شیفت شب روز آخر با برنامهٔ ثبت‌شدهٔ روز بعد تعارض دارد.")
    if not partial:
        for rule in options["pairs"]:
            if rule["kind"] == "together" and not any(
                rule["first"] in daily[date, shift]
                for date in ([rule["date"]] if rule["date"] else dates) for shift in rule_shifts(rule)
            ):
                raise APIError(422, f"برای قانون همراهی، {rule['first']} و {rule['second']} باید در یک شیفت قرار بگیرند.")
            for date in ([rule["date"]] if rule["date"] else dates):
                for shift in rule_shifts(rule):
                    first, second = rule["first"] in daily[date, shift], rule["second"] in daily[date, shift]
                    if (rule["kind"] == "together" and first != second) or (rule["kind"] == "apart" and first and second):
                        raise APIError(422, f"قانون همراهی {rule['first']} و {rule['second']} در {date} رعایت نشده است.")


def read_monitoring_sheet(sheet, period, users):
    """Read the standard FO template (five M and five N entries per date)."""
    from datetime import date as Date, datetime
    from itertools import islice
    from app.teams import MONITORING_SLOTS
    from app.workbook import ascii_digits
    dates = [day.jalali for day in period.days]
    members = {clean_name(name) for names in users.values() for name in names}
    result = {role: [''] * len(dates) for role in MONITORING_SLOTS}
    counts = {}
    rows = list(islice(sheet.iter_rows(min_row=3, max_col=8, values_only=True), 2001))
    if len(rows) > 2000:
        raise APIError(422, "فایل مانیتورینگ بیش از اندازهٔ قالب است.")
    for date_column, shift_column, name_column, start in ((2,3,4,0),(6,7,8,16)):
        index = None
        for row, cells in enumerate(rows, 3):
            raw_date, raw_shift, raw_name = (cells[column - 1] for column in (date_column,shift_column,name_column))
            if raw_date is not None:
                if isinstance(raw_date, (Date, datetime)):
                    value = jdatetime.date.fromgregorian(date=raw_date.date() if isinstance(raw_date,datetime) else raw_date)
                    date = f'{value.year:04d}/{value.month:02d}/{value.day:02d}'
                    index = dates.index(date) if date in dates else None
                else:
                    text = ascii_digits(str(raw_date)).strip()
                    matches = [i for i in range(start,min(start+16,len(dates))) if int(dates[i].split('/')[2])==int(text)] if text.isdigit() else []
                    index = matches[0] if len(matches)==1 else None
            shift = {'M':'morning','N':'night'}.get(clean_name(str(raw_shift or '')).upper())
            if not shift:
                continue
            name = clean_name(str(raw_name or ''))
            if index is None or name not in members:
                raise APIError(422, f'تاریخ یا همکار ردیف {row} فایل مانیتورینگ معتبر نیست؛ از قالب همین تیم استفاده کنید.')
            # Slot order is fixed by the FO template; a substitute keeps the
            # chosen slot even when their home group is different.
            roles = [role for role,slot in MONITORING_SLOTS.items() if slot['shift']==shift]
            key = (index,shift)
            position = counts.get(key,0)
            if position >= len(roles):
                raise APIError(422, 'تعداد همکاران در یک شیفت فایل بیش از پنج نفر است.')
            result[roles[position]][index] = name
            counts[key] = position+1
    if any(not all(values) for values in result.values()):
        raise APIError(422, 'شیفت‌های فایل مانیتورینگ کامل نیست؛ برای هر روز پنج همکار صبح و پنج همکار شب لازم است.')
    return result
