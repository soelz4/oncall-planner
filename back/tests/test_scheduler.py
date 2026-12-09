import random

import jdatetime
import pytest

from app.scheduler import HistoryShift, build_suggestion
from app.teams import MONITORING_GROUPS, team_users
from app.workbook import make_period


def test_reserved_days_are_avoided_before_holiday_balancing():
    period = make_period(1405, 6, 16, 6)
    dates = [day.jalali for day in period.days]
    holidays = {day.jalali for day in period.days if day.is_holiday}
    users = {"l1": ["الف", "ب", "پ"], "l2": ["ت", "ث"]}

    random.seed(7)
    assignments, notes = build_suggestion(
        users,
        dates,
        holidays,
        [],
        [],
        {"الف": {dates[2]}, "ب": {dates[3]}},
    )

    assert all(
        date not in {dates[2], dates[3]}
        for date, person in zip(dates, assignments["l1"])
        if person in {"الف", "ب"}
    )
    assert "درخواست‌های عدم آنکالي اعضا رعایت شد" in " ".join(notes)
    assert max(assignments["l1"].count(name) for name in users["l1"]) - min(
        assignments["l1"].count(name) for name in users["l1"]
    ) <= 1


def test_monitoring_uses_history_for_current_load_and_official_holidays():
    period = make_period(1405, 6, 16, 29)
    dates = [day.jalali for day in period.days]
    official_date = next(
        date for date in dates
        if jdatetime.date(*(int(part) for part in date.split("/"))).togregorian().weekday() not in {3, 4}
    )
    users = team_users("monitoring")
    member = MONITORING_GROUPS["cbs"]["members"][0]
    recent = [HistoryShift("cbs_m", member, "1405/01/01", True) for _ in range(12)]
    last = recent[:4]

    random.seed(19)
    assignments, notes = build_suggestion(users, dates, {official_date}, recent, last)

    cbs_counts = {
        name: assignments["cbs_m"].count(name) + assignments["cbs_n"].count(name)
        for name in MONITORING_GROUPS["cbs"]["members"]
    }
    holiday_index = dates.index(official_date)
    assert cbs_counts[member] == min(cbs_counts.values())
    assert member not in {assignments["cbs_m"][holiday_index], assignments["cbs_n"][holiday_index]}
    assert "۱ برنامه ماهانه از پنجره حداکثر ۶ برنامه" in " ".join(notes)
    assert "نمونه برنامه قبلی CBS · شیفت صبح" in " ".join(notes)
    assert member in " ".join(notes)


def test_monitoring_solver_rejects_unavailability_conflicts():
    users = team_users("monitoring")
    dates = [f"1405/01/{day:02d}" for day in range(1, 5)]
    reservations = {name: {dates[0]} for name in users["cbs_m"]}
    with pytest.raises(ValueError, match="چیدمان ممکن نیست"):
        build_suggestion(users, dates, set(), [], [], reservations)


def test_history_note_counts_cross_month_period_as_one_monthly_program():
    users = {"l1": ["الف"], "l2": []}
    recent = [
        HistoryShift("l1", "الف", "1405/06/16", False, period_key="1405/06/16"),
        HistoryShift("l1", "الف", "1405/07/15", False, period_key="1405/06/16"),
    ]

    _, notes = build_suggestion(users, ["1405/08/16"], set(), recent, recent[:1])

    assert "۱ برنامه ماهانه از پنجره حداکثر ۶ برنامه" in " ".join(notes)
