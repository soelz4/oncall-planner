"""Compact, read-only statistics from the latest saved monthly schedules."""

from datetime import timedelta

import jdatetime
from django.db.models import Count

from app.models import Assignment, Schedule, TeamMember
from app.names import canonical_name
from app.services import member_name
from app.teams import MONITORING_GROUPS, PLANNER_GROUP, TEAM_CATALOG, monitoring_slot, team_schema
from app.workbook import period_month_label


METRICS = ("total", "holiday", "l1", "l2", "morning", "night")


def totals() -> dict[str, int]:
    return dict.fromkeys(METRICS, 0)


def add_counts(target: dict, values: dict) -> None:
    for key in METRICS:
        target[key] += values[key]


def person_key(name: str) -> str:
    return canonical_name(name)


def oncall_report(months: int, *, team_id: str | None = None) -> dict:
    catalog = TEAM_CATALOG if team_id is None else {team_id: TEAM_CATALOG[team_id]}
    report_name = catalog[team_id]["name"] if team_id is not None else "همه تیم‌ها"
    # Fetch metadata only: neither stored workbooks nor individual assignments
    # are loaded here. Revisions are collapsed by the reporting (ending) month.
    latest = {}
    schedules = Schedule.objects.filter(status="submitted", team_id__in=catalog).values(
        "id", "team_id", "year", "month", "day", "count",
    ).order_by("-created_at", "-revision", "-id")
    for schedule in schedules:
        end = jdatetime.date(schedule["year"], schedule["month"], schedule["day"]) + timedelta(days=schedule["count"] - 1)
        month_index = end.year * 12 + end.month - 1
        latest.setdefault((schedule["team_id"], month_index), schedule["id"])

    if latest:
        end_index = max(month_index for _, month_index in latest)
        indices = list(range(end_index - months + 1, end_index + 1))
    else:
        indices = []
    periods = []
    for index in indices:
        year, month_index = divmod(index, 12)
        month = month_index + 1
        periods.append({
            "key": f"{year:04d}/{month:02d}",
            "label": period_month_label(12 if month == 1 else month - 1, month, year=year),
        })

    def entity(name: str) -> dict:
        return {"name": name, "totals": totals(), "series": [{**totals(), "has_history": False} for _ in indices]}

    teams = {
        key: {
            **entity(value["name"]), "id": key, "people": {}, "schema": team_schema(key),
            "groups": {
                group_id: {**entity(group["label"]), "id": group_id, "people": {}}
                for group_id, group in MONITORING_GROUPS.items()
            } if key == "monitoring" else {},
        }
        for key, value in catalog.items()
    }
    selected = {}
    positions = {index: position for position, index in enumerate(indices)}
    for (team_id, index), schedule_id in latest.items():
        if index in positions:
            position = positions[index]
            selected[schedule_id] = (team_id, position)
            teams[team_id]["series"][position]["has_history"] = True
            for group in teams[team_id]["groups"].values():
                group["series"][position]["has_history"] = True

    def person(team: dict, name: str) -> dict:
        key = person_key(name)
        if key not in team["people"]:
            value = entity(key)
            for point, team_point in zip(value["series"], team["series"]):
                point["has_history"] = team_point["has_history"]
            team["people"][key] = value
        return team["people"][key]

    # Current members with no shifts still appear; former members found in
    # history are retained. Normalize imported spelling/spacing consistently.
    for member in TeamMember.objects.only("team_id", "role", "first_name", "last_name").filter(team_id__in=teams).exclude(role=PLANNER_GROUP):
        name = member_name(member)
        if person_key(name):
            team = teams[member.team_id]
            person(team, name)
            if member.role in team["groups"]:
                person(team["groups"][member.role], name)

    counts = Assignment.objects.filter(schedule_id__in=selected).exclude(person_name="").values(
        "schedule_id", "person_name", "role", "is_holiday",
    ).annotate(count=Count("id")).order_by()
    for row in counts:
        if not person_key(row["person_name"]):
            continue
        team_id, position = selected[row["schedule_id"]]
        team = teams[team_id]
        member = person(team, row["person_name"])
        values = totals()
        values["total"] = row["count"]
        values["holiday"] = row["count"] if row["is_holiday"] else 0
        slot = monitoring_slot(row["role"]) if team_id == "monitoring" else None
        if slot:
            values[slot["shift"]] = row["count"]
        elif row["role"] in {"l1", "l2"}:
            values[row["role"]] = row["count"]
        for target in (team["totals"], member["totals"], team["series"][position], member["series"][position]):
            add_counts(target, values)
        if slot:
            group = team["groups"][slot["group"]]
            group_member = person(group, row["person_name"])
            for target in (group["totals"], group_member["totals"], group["series"][position], group_member["series"][position]):
                add_counts(target, values)

    overall = entity(report_name)
    def sorted_people(value: dict) -> list:
        return sorted(value["people"].values(), key=lambda item: (-item["totals"]["total"], item["name"]))

    for team in teams.values():
        add_counts(overall["totals"], team["totals"])
        for target, point in zip(overall["series"], team["series"]):
            add_counts(target, point)
            target["has_history"] |= point["has_history"]
        team["people"] = sorted_people(team)
        for group in team["groups"].values():
            group["people"] = sorted_people(group)
        team["groups"] = list(team["groups"].values())
    return {
        **overall,
        "periods": periods,
        "history_months": sum(point["has_history"] for point in overall["series"]),
        "teams": sorted(teams.values(), key=lambda value: (-value["totals"]["total"], value["name"])),
    }
