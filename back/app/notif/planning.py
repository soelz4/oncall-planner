"""Turn registered assignment dates into actual duty periods."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo

import jdatetime

from app.names import canonical_name

TEHRAN = ZoneInfo("Asia/Tehran")
TEAMS = {"infra": "زیرساخت OS", "db": "زیرساخت DB", "cm": "زیرساخت C&M",
         "cbs": "زیرساخت CBS", "crm": "زیرساخت CRM", "siebel": "زیرساخت Siebel", "monitoring": "مانیتورینگ"}
GROUPS = {"cm": "C&M", "cbs": "CBS", "crm": "CRM", "internal": "Internal"}
MONTHS = "فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند".split()


def persian_number(value) -> str:
    return str(value).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def persian_date(value: date) -> str:
    day = jdatetime.date.fromgregorian(date=value)
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}".translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def slot(team: str, role: str) -> tuple[str, str]:
    if team != "monitoring":
        if role not in {"l1", "l2", "l3"}:
            raise ValueError(f"Unsupported assignment role {team}/{role}")
        return "all", role.upper()
    match = re.fullmatch(r"(cm|cbs|crm|internal)_([mn])([1-9]\d*)?", role)
    if not match or (match[1] == "cm" and not match[3]):
        raise ValueError(f"Unsupported Monitoring role {role}")
    return ("morning" if match[2] == "m" else "night"), GROUPS[match[1]]


@dataclass(frozen=True)
class Duty:
    team: str
    shift: str
    labels: tuple[str, ...]
    start: date
    end: date

@dataclass(frozen=True)
class Reminder:
    email: str
    name: str
    start: date
    duties: tuple[Duty, ...]

    @property
    def delivery_id(self) -> str:
        from hashlib import sha256
        return sha256(f"notif-job:{self.email}:{self.start.isoformat()}".encode()).hexdigest()[:32]

    def message(self) -> str:
        end = max(duty.end for duty in self.duties)
        if self.start == end:
            return f"شما در روز {persian_date(self.start)} آنکال هستید."
        return f"شما از {persian_date(self.start)} تا {persian_date(end)} آنکال هستید."


@dataclass(frozen=True)
class HistoryUpdate:
    email: str
    name: str
    start: date
    dates: tuple[date, ...]
    history_id: int
    revision: int
    period_year: int
    period_month: int
    kind = 'update'

    @property
    def delivery_id(self) -> str:
        from hashlib import sha256
        return sha256(f'notif-job:history:{self.history_id}:{self.email}'.encode()).hexdigest()[:32]

    def message(self) -> str:
        title = (f'برنامهٔ آنکالی شما در نسخهٔ {persian_number(self.revision)} '
                 f'ماه {MONTHS[self.period_month - 1]} {persian_number(self.period_year)}:')
        if not self.dates:
            return title + '\nآنکالی دیگری تا پایان این دوره برای شما ثبت نشده است.'
        ranges = []
        for day in self.dates:
            if ranges and ranges[-1][1] + timedelta(days=1) == day:
                ranges[-1][1] = day
            else:
                ranges.append([day, day])
        return title + '\n' + '\n'.join(
            persian_date(start) if start == end else f'از {persian_date(start)} تا {persian_date(end)}'
            for start, end in ranges)


def history_updates(assignments: list[dict], members: list[dict], histories: list[dict],
                    now: datetime) -> tuple[list[HistoryUpdate], list[str]]:
    """Broadcast the latest registered نسخه 2+ to all working members, once per version."""
    today = now.astimezone(TEHRAN).date()
    contacts, names = defaultdict(set), {}
    for member in members:
        if member['role'] == 'planners':
            continue
        name = canonical_name(f"{member['first_name']} {member['last_name']}")
        email = member['email'].strip().lower()
        if email and '@' in email and not any(char.isspace() for char in email):
            contacts[member['team_id'], name].add(email)
            names.setdefault(email, name)
    by_period = defaultdict(list)
    for row in assignments:
        by_period[row['period_year'], row['period_month']].append(row)
    result, errors = [], set()
    for history in histories:
        start = jdatetime.date(history['year'], history['month'], history['day']).togregorian()
        end = start + timedelta(days=history['count'] - 1)
        if history['revision'] < 2 or end < today:
            continue
        teams = set(history['teams'])
        recipients, unsafe = set(), set()
        for member in members:
            if member['team_id'] not in teams or member['role'] == 'planners':
                continue
            name = canonical_name(f"{member['first_name']} {member['last_name']}")
            emails = contacts.get((member['team_id'], name), set())
            if len(emails) != 1:
                errors.add(f"Missing or ambiguous roster email for {member['team_id']}/{name}")
                unsafe.update(emails)
            else:
                recipients.update(emails)
        dates = defaultdict(set)
        for row in by_period[history['period_year'], history['period_month']]:
            name = canonical_name(row['person_name'])
            if row['team_id'] not in teams or row['role'] == 'onsite' or name in {'', '-', '_', '—'}:
                continue
            day = jdatetime.date(*map(int, row['jalali_date'].split('/'))).togregorian()
            if not max(start, today) <= day <= end:
                continue
            try:
                slot(row['team_id'], row['role'])
            except ValueError as error:
                errors.add(str(error))
                unsafe.update(contacts.get((row['team_id'], name), set()))
                continue
            emails = contacts.get((row['team_id'], name), set())
            if len(emails) != 1:
                errors.add(f"Missing or ambiguous roster email for {row['team_id']}/{name}")
                continue
            dates[next(iter(emails))].add(day)
        for email in sorted(recipients - unsafe):
            result.append(HistoryUpdate(email, names[email], start, tuple(sorted(dates[email])),
                history['id'], history['revision'], history['period_year'], history['period_month']))
    return result, sorted(errors)


def reminders(assignments: list[dict], members: list[dict], now: datetime,
              reminder_time: time) -> tuple[list[Reminder], list[str]]:
    """One DM per email/block start, combining simultaneous roles and teams."""
    now = now.astimezone(TEHRAN)
    today, tomorrow = now.date(), now.date() + timedelta(days=1)
    contacts, dates, names, errors = defaultdict(set), defaultdict(dict), {}, []
    for member in members:
        if member["role"] == "planners":
            continue
        name = canonical_name(f"{member['first_name']} {member['last_name']}")
        email = member["email"].strip().lower()
        if email and "@" in email and not any(char.isspace() for char in email):
            contacts[member["team_id"], name].add(email)
    for row in assignments:
        if row["role"] == "onsite":
            continue  # The secretary's presence column is not on-call duty.
        name = canonical_name(row["person_name"])
        if name in {"", "-", "_", "—"}:
            continue
        day = jdatetime.date(*map(int, row["jalali_date"].split("/"))).togregorian()
        try:
            shift, label = slot(row["team_id"], row["role"])
        except ValueError as error:
            if day in {today, tomorrow}:
                errors.append(str(error))
            continue
        # Monitoring seats/groups can change without changing a person's shift.
        key = (row["team_id"], name, shift, "" if shift != "all" else label)
        dates[key].setdefault(day, set()).add(label)

    grouped = defaultdict(list)
    for (team, name, shift, _), days in sorted(dates.items()):
        ranges = []
        for day in sorted(days):
            if ranges and ranges[-1][1] + timedelta(days=1) == day:
                ranges[-1][1] = day
                ranges[-1][2].update(days[day])
            else:
                ranges.append([day, day, set(days[day])])
        for start, end, labels in ranges:
            duty = Duty(team, shift, tuple(sorted(labels)), start, end)
            if start > tomorrow or end < today or (start == tomorrow and now.time() < reminder_time):
                continue
            emails = contacts.get((team, name), set())
            if len(emails) != 1:
                errors.append(f"Missing or ambiguous roster email for {team}/{name}")
                continue
            email = next(iter(emails))
            names.setdefault(email, name)
            grouped[email, start].append(duty)
    result = [Reminder(email, names[email], start, tuple(duties)) for (email, start), duties in sorted(grouped.items())]
    return result, sorted(set(errors))
