"""DB-specific rotation and COUNTIF/SUM fairness, without runtime Excel reads."""

from collections import Counter
from itertools import groupby

import jdatetime
import pytest

from app.db_scheduler import _fairness_cost, _rotation_blocks, build_db_suggestion
from app.scheduler import HistoryShift, build_suggestion
from app.teams import team_users
from app.workbook import make_period


def planning(count=30, month=7):
    period = make_period(1405, month, 16, count)
    return [day.jalali for day in period.days], {day.jalali for day in period.days if day.is_holiday}


@pytest.mark.parametrize("maximize", [False, True])
def test_db_linear_fairness_cost_is_exact_for_all_integer_counts(maximize):
    from ortools.sat.python import cp_model

    for previous in (0, 2, 17):
        for current in range(7):
            model = cp_model.CpModel()
            variables = {(0, day): model.NewConstant(int(day < current)) for day in range(6)}
            cost = _fairness_cost(model, variables, ["الف"], [[i] for i in range(6)], set(range(6)), Counter({"الف": previous}), "test")
            model.Minimize(-cost if maximize else cost)
            solver = cp_model.CpSolver()
            solver.parameters.num_search_workers = 1

            assert solver.Solve(model) == cp_model.OPTIMAL
            assert solver.Value(cost) == (previous + current) ** 2


def test_db_considers_lower_priorities_after_a_time_limited_feasible_stage(monkeypatch):
    from ortools.sat.python import cp_model

    original_solve = cp_model.CpSolver.Solve
    calls = []

    def solve(solver, model):
        status = original_solve(solver, model)
        calls.append(status)
        return cp_model.FEASIBLE if len(calls) == 1 else status

    monkeypatch.setattr(cp_model.CpSolver, "Solve", solve)
    dates = ["1405/08/02", "1405/08/03", "1405/08/04"]
    recent = [HistoryShift("l1", "الف", "1405/01/01", False)] * 8
    recent += [HistoryShift("l1", "ب", "1405/06/01", False)] * 4

    assignments, _ = build_db_suggestion({"l1": ["الف", "ب"]}, dates, set(), recent, [])

    assert len(calls) > 1
    assert Counter(assignments["l1"]) == {"الف": 1, "ب": 2}


@pytest.mark.parametrize("count", [1, 2, 6, 7, 8, 21, 28, 29, 30, 31])
def test_db_daily_l1_and_weekly_l2_rotation(count):
    dates, holidays = planning(count)
    users = team_users("db")

    assignments, notes = build_db_suggestion(users, dates, holidays, [], [])

    assert assignments.keys() == users.keys()
    for role, names in users.items():
        sequence = assignments[role]
        assert len(sequence) == count
        assert set(sequence) <= set(names)
        blocks = _rotation_blocks(role, dates)
        owners = [sequence[block[0]] for block in blocks]
        assert all(len({sequence[index] for index in block}) == 1 for block in blocks)
        assert all(left != right for left, right in zip(owners, owners[1:]))
        counts = Counter(owners)
        assert max(counts[name] for name in names) - min(counts[name] for name in names) <= 1
        if role == "l2":
            weeks = count // 7
            for selected in (owners[:weeks], owners[weeks:]):
                shares = Counter(selected)
                assert max(shares[name] for name in names) - min(shares[name] for name in names) <= 1
    assert "۰ برنامه ماهانه" in " ".join(notes)
    assert "تعطیل" in " ".join(notes) and "عادی" in " ".join(notes)


def test_db_weeks_start_at_period_boundary_and_extra_days_are_individual():
    dates, _ = planning()

    assert [len(block) for block in _rotation_blocks("l2", dates)] == [7] * 4 + [1, 1]
    dates, _ = planning(31, month=6)
    assert [len(block) for block in _rotation_blocks("l2", dates)] == [7] * 4 + [1, 1, 1]


@pytest.mark.parametrize("count, totals", [(28, [7, 7, 14]), (29, [7, 8, 14]), (30, [8, 8, 14]), (31, [8, 8, 15])])
def test_db_extra_days_stay_equal_despite_unequal_history(count, totals):
    dates, holidays = planning(count)
    names = ["الف", "ب", "پ"]
    recent = [HistoryShift("l2", "الف", "1405/01/01", False)] * 30

    assignments, _ = build_db_suggestion({"l2": names}, dates, holidays, recent, [])

    sequence = assignments["l2"]
    assert sorted(Counter(sequence).values()) == totals
    assert len(set(sequence[28:])) == count - 28


@pytest.mark.parametrize("members", [1, 2, 4, 5])
@pytest.mark.parametrize("count", [10, 30, 31])
def test_db_weekly_rotation_and_tail_support_changed_roster_sizes(members, count):
    dates, holidays = planning(count)
    names = [f"عضو {index}" for index in range(members)]
    assignments, _ = build_db_suggestion({"l2": names}, dates, holidays, [], [])
    sequence = assignments["l2"]
    weeks = count // 7
    owners = [sequence[day] for day in range(0, weeks * 7, 7)]
    assert all(len(set(sequence[day:day + 7])) == 1 for day in range(0, weeks * 7, 7))
    tail = sequence[weeks * 7:]
    for selected in (owners, tail, owners + tail):
        shares = Counter(selected)
        assert max(shares[name] for name in names) - min(shares[name] for name in names) <= 1
    if members > 1:
        assert all(left != right for left, right in zip(owners + tail, (owners + tail)[1:]))


def test_db_extra_week_rotates_across_months_using_registered_history():
    names = ["الف", "ب", "پ"]
    recent, last, extra_owners = [], [], []
    for month in (7, 8, 9):
        dates, _ = planning(30, month=month)
        assignments, _ = build_db_suggestion({"l2": names}, dates, set(), recent, last)
        sequence = assignments["l2"]
        extra_owners.append(next(name for name, count in Counter(sequence).items() if count == 14))
        last = [HistoryShift("l2", name, date, False) for name, date in zip(sequence, dates)]
        recent.extend(last)
    assert set(extra_owners) == set(names)
    assert Counter(item.person for item in recent) == {name: 30 for name in names}


def test_db_extra_day_preferences_respect_equal_shares_and_unavailability():
    dates, _ = planning(31)
    names = ["الف", "ب", "پ"]
    assignments, _ = build_db_suggestion(
        {"l2": names}, dates, set(), [], [],
        {"الف": {dates[0], dates[28]}},
        preferred={"الف": {dates[7], dates[28]}, "ب": {dates[28]}, "پ": {dates[29]}},
    )
    sequence = assignments["l2"]
    assert sequence[0] != "الف" and sequence[7] == "الف"
    assert sequence[28:] == ["ب", "پ", "الف"]
    assert sorted(Counter(sequence).values()) == [8, 8, 15]


@pytest.mark.parametrize('members', [4, 5, 7, 8])
def test_db_l1_minimum_four_day_intervals_preserve_equal_shares(members):
    dates, holidays = planning(30)
    names = [f'عضو {index}' for index in range(members)]
    assignments, _ = build_db_suggestion({'l1': names}, dates, holidays, [], [])
    sequence = assignments['l1']
    gaps = []
    for name in names:
        days = [index for index, person in enumerate(sequence) if person == name]
        gaps.extend(second-first for first,second in zip(days,days[1:]))
    assert gaps and min(gaps) >= 4
    assert any(gap in (4,5) for gap in gaps)
    counts = Counter(sequence)
    assert max(counts.values())-min(counts.values()) <= 1


def test_db_l1_keeps_four_day_spacing_across_registered_month_boundary():
    dates, holidays = planning(30)
    names = ['A','B','C','D','E']
    last = [HistoryShift('l1','A','1405/07/15',False), HistoryShift('l1','B','1405/07/14',False)]
    assignments, _ = build_db_suggestion({'l1':names}, dates, holidays, last, last, preferred={'A':{dates[0]}})
    assert 'A' not in assignments['l1'][:3]
    assert 'B' not in assignments['l1'][:2]


def test_db_l1_small_roster_has_explicit_best_possible_spacing_explanation():
    dates, holidays = planning(8)
    assignments, notes = build_db_suggestion({'l1':['A','B','C']}, dates, holidays, [], [])
    assert len(assignments['l1']) == 8
    assert all(len(set(assignments['l1'][start:start+3])) == 3 for start in range(6))
    assert any('حداقل ۴ عضو' in note for note in notes)


def test_db_uses_raw_cumulative_counts_not_generic_recency_weights():
    dates = ["1405/08/02", "1405/08/03", "1405/08/04"]
    older = [HistoryShift("l1", "الف", "1405/01/01", False)] * 8
    last = [HistoryShift("l1", "ب", "1405/06/01", False)] * 4

    assignments, notes = build_db_suggestion({"l1": ["الف", "ب"]}, dates, set(), older + last, last)

    assert Counter(assignments["l1"]) == {"الف": 1, "ب": 2}
    assert "الف — مجموع سابقه و پیشنهاد: 0 تعطیل، 9 عادی، 9 کل" in " ".join(notes)
    assert "ب — مجموع سابقه و پیشنهاد: 0 تعطیل، 6 عادی، 6 کل" in " ".join(notes)


def test_db_balances_historical_holidays_before_ordinary_days():
    dates, _ = planning(6)
    history = [HistoryShift("l1", "الف", "1405/01/01", True)] * 5
    users = {"l1": ["الف", "ب", "پ"]}

    assignments, _ = build_db_suggestion(users, dates, {dates[2]}, history, [])

    assert assignments["l1"][2] != "الف"
    assert Counter(assignments["l1"]) == {"الف": 2, "ب": 2, "پ": 2}


def test_db_official_holiday_priority_cannot_be_outweighed_by_weekends():
    # Friday then Saturday: one weekend and one official holiday.
    dates = ["1405/07/17", "1405/07/18"]
    assert jdatetime.date(1405, 7, 17).weekday() == 6
    recent = [HistoryShift("l1", "الف", "1405/01/01", True)]
    recent += [HistoryShift("l1", "ب", "1405/07/10", True)] * 20

    assignments, _ = build_db_suggestion({"l1": ["الف", "ب"]}, dates, set(dates), recent, [])

    assert assignments["l1"] == ["الف", "ب"]


def test_db_reservation_precedes_history_and_unavoidable_conflicts_are_explained():
    dates, _ = planning(6)
    users = {"l1": ["الف", "ب", "پ"]}
    recent = [HistoryShift("l1", "ب", "1405/01/01", True)] * 20
    recent += [HistoryShift("l1", "پ", "1405/01/01", True)] * 20
    reservations = {"الف": {dates[2]}}

    assignments, notes = build_db_suggestion(users, dates, {dates[2]}, recent, [], reservations)

    assert assignments["l1"][2] != "الف"
    assert "درخواست‌های عدم آنکالي اعضا رعایت شد" in " ".join(notes)
    blocked = {name: {dates[2]} for name in users["l1"]}
    assignments, notes = build_db_suggestion(users, dates, set(), [], [], blocked)
    assert all(assignments["l1"])
    assert "استثنای درخواست عدم آنکالي" in " ".join(notes)


def test_db_last_program_breaks_equal_cumulative_totals():
    dates = ["1405/08/02", "1405/08/03", "1405/08/04"]
    last = [HistoryShift("l1", "الف", "1405/06/01", False)] * 3
    recent = last + [HistoryShift("l1", "ب", "1405/05/01", False)] * 3

    assignments, _ = build_db_suggestion({"l1": ["الف", "ب"]}, dates, set(), recent, last)

    assert Counter(assignments["l1"]) == {"الف": 1, "ب": 2}


def test_db_history_and_reservations_are_role_scoped():
    dates, _ = planning(6)
    users = {"l1": ["الف", "ب", "پ"], "l2": ["ت", "ث"]}
    foreign = [HistoryShift("l2", "الف", "1405/01/01", True)] * 30
    foreign += [HistoryShift("l1", "عضو سابق", "1405/01/01", True)] * 30

    expected = build_db_suggestion(users, dates, {dates[2]}, [], [])
    actual = build_db_suggestion(users, dates, {dates[2]}, foreign, [], {"عضو سابق": set(dates)})

    assert actual == expected


def test_db_supports_single_empty_and_whitespace_duplicate_pools():
    dates, holidays = planning(6)

    assignments, _ = build_db_suggestion({"l1": ["الف", " الف "], "l2": []}, dates, holidays, [], [])

    assert len(list(groupby(assignments["l1"]))) == 1
    assert len(assignments["l1"]) == len(dates)
    assert assignments["l2"] == []
    assert build_db_suggestion({"l1": ["الف"]}, [], set(), [], [])[0] == {"l1": []}


def test_generic_os_policy_still_uses_one_contiguous_block_per_person():
    dates, holidays = planning()
    users = team_users("infra")

    assignments, notes = build_suggestion(users, dates, holidays, [], [])

    for role in users:
        assert len(list(groupby(assignments[role]))) == len(users[role])
    assert "الگوی DB" not in " ".join(notes)
