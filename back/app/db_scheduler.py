"""DB rotation and cumulative counts from the team's local planning workbook."""

from __future__ import annotations

from collections import Counter

import jdatetime
from ortools.sat.python import cp_model
from app.preferences import preference_objectives

from app.scheduler import (
    HISTORY_MONTH_LIMIT,
    HistoryShift,
    ReservationMap,
    _counter,
    _counts_text,
    _history_policy_note,
    _holiday_sets,
    _persian_number,
    _reservation_dates,
    display_name,
    role_history_notes,
)


def _rotation_blocks(role: str, dates: list[str]) -> list[list[int]]:
    """L1 rotates daily; L2 rotates weekly, with individual extra days."""
    weekly_days = len(dates) // 7 * 7 if role == "l2" else 0
    return [list(range(start, start + 7)) for start in range(0, weekly_days, 7)] + [
        [day] for day in range(weekly_days, len(dates))
    ]


def _fairness_cost(
    model: cp_model.CpModel,
    variables: dict[tuple[int, int], cp_model.IntVar],
    names: list[str],
    blocks: list[list[int]],
    indexes: set[int],
    history: Counter[str],
    label: str,
) -> cp_model.LinearExpr | None:
    """Balance the workbook's cumulative counts using a convex fairness cost."""
    if not indexes:
        return None
    costs = []
    for person, name in enumerate(names):
        current = model.NewIntVar(0, len(indexes), f"{label}_count_{person}")
        model.Add(current == sum(
            len(indexes.intersection(block)) * variables[person, unit]
            for unit, block in enumerate(blocks)
        ))
        previous = history[display_name(name)]
        cost = model.NewIntVar(previous ** 2, (previous + len(indexes)) ** 2, f"{label}_cost_{person}")
        # Exact on integer counts, with stronger linear bounds than a lookup
        # table: adjacent square values define each supporting line.
        model.AddMaxEquality(cost, [
            (2 * (previous + count) + 1) * current + previous ** 2 - count * (count + 1)
            for count in range(len(indexes))
        ])
        costs.append(cost)
    return sum(costs)


def _l1_spacing(model, variables, names, dates, last):
    """Enforce four-day intervals and prefer four/five-day returns within fair shares."""
    gap = min(4, len(names))
    first = jdatetime.date(*map(int, dates[0].split("/")))
    previous = {}
    for item in last:
        date = jdatetime.date(*map(int, item.date.split("/")))
        if date < first:
            key = display_name(item.person)
            previous[key] = max(previous.get(key, date), date)
    returns = []
    for person, name in enumerate(names):
        for start in range(max(1, len(dates) - gap + 1)):
            model.Add(sum(variables[person, day] for day in range(start, min(start + gap, len(dates)))) <= 1)
        before = previous.get(display_name(name))
        if before:
            remaining = max(0, gap - (first - before).days)
            for day in range(min(remaining, len(dates))):
                model.Add(variables[person, day] == 0)
        if len(names) >= 4:
            for interval in (4, 5):
                for day in range(len(dates) - interval):
                    close = model.NewBoolVar(f"return_{person}_{day}_{interval}")
                    model.AddMinEquality(close, [variables[person, day], variables[person, day + interval]])
                    returns.append(close)
                if before:
                    day = interval - (first - before).days
                    if 0 <= day < len(dates):
                        returns.append(variables[person, day])
    return -sum(returns)


def _suggest_role(
    role: str,
    names: list[str],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None,
    preferred: ReservationMap | None = None,
) -> list[str]:
    blocks = _rotation_blocks(role, dates)
    model = cp_model.CpModel()
    variables = {
        (person, unit): model.NewBoolVar(f"assignment_{person}_{unit}")
        for person in range(len(names))
        for unit in range(len(blocks))
    }
    for unit in range(len(blocks)):
        model.AddExactlyOne(variables[person, unit] for person in range(len(names)))
    # Balance weekly turns, extra days and overall turns. This also gives an
    # extra day to someone with fewer full weeks whenever possible.
    weeks = len(dates) // 7 if role == "l2" else 0
    unit_groups = [range(len(blocks))]
    if 0 < weeks < len(blocks):
        unit_groups.extend((range(weeks), range(weeks, len(blocks))))
    for units in unit_groups:
        if not units:
            continue
        base, extras = divmod(len(units), len(names))
        for person in range(len(names)):
            count = sum(variables[person, unit] for unit in units)
            model.Add(count >= base)
            model.Add(count <= base + bool(extras))
    spacing = _l1_spacing(model, variables, names, dates, last) if role == "l1" else 0
    if role != "l1" and len(names) > 1:
        for person in range(len(names)):
            for unit in range(1, len(blocks)):
                model.Add(variables[person, unit - 1] + variables[person, unit] <= 1)

    reserved = {
        name: _reservation_dates(name, reservations) for name in names
    }
    reservation_cost = sum(
        sum(dates[index] in reserved[name] for index in block) * variables[person, unit]
        for person, name in enumerate(names)
        for unit, block in enumerate(blocks)
    )
    specific, weekend = _holiday_sets(dates, holidays)
    categories = (
        ("official", {i for i, date in enumerate(dates) if date in specific}, _counter(recent, kind="specific")),
        ("weekend", {i for i, date in enumerate(dates) if date in weekend}, _counter(recent, kind="weekend")),
        ("ordinary", {i for i, date in enumerate(dates) if date not in holidays}, _counter([item for item in recent if not item.holiday])),
        ("total", set(range(len(dates))), _counter(recent)),
        ("last", set(range(len(dates))), _counter(last)),
    )
    opportunities = {name: [variables[person, unit] for unit, block in enumerate(blocks) for index in block
                            if dates[index] in _reservation_dates(name, preferred)] for person, name in enumerate(names)}
    stages = [reservation_cost, *preference_objectives(model, opportunities)] + [
        cost for label, indexes, history in categories
        if (cost := _fairness_cost(model, variables, names, blocks, indexes, history, label)) is not None
    ]
    if role == "l1" and len(names) >= 4:
        stages.append(spacing)
    if last:
        stages.append(sum(
            variables[person, 0] for person, name in enumerate(names)
            if display_name(name) == display_name(last[-1].person)
        ))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 0.5
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    values = None
    for objective in stages:
        model.Minimize(objective)
        status = solver.Solve(model)
        if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
            break
        values = {key: solver.Value(variable) for key, variable in variables.items()}
        # Protect the best higher-priority score even when its time budget
        # ends before proof of optimality; still consider every lower priority.
        model.Add(objective <= round(solver.ObjectiveValue()))
        model.ClearHints()
        for key, variable in variables.items():
            model.AddHint(variable, values[key])
    if values is None:
        raise ValueError(f"محاسبه برنامه DB · {role.upper()} در زمان مجاز کامل نشد.")
    sequence = [""] * len(dates)
    for unit, block in enumerate(blocks):
        name = next(name for person, name in enumerate(names) if values[person, unit])
        for index in block:
            sequence[index] = name
    return sequence


def build_db_suggestion(
    users: dict[str, list[str]],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
    *, preferred: ReservationMap | None = None,
) -> tuple[dict[str, list[str]], list[str]]:
    assignments: dict[str, list[str]] = {}
    notes = [
        "الگوی DB: هدف فاصلهٔ نوبت‌های L1 حداقل ۴ روز است؛ فاصلهٔ ۴ یا ۵ روز با حفظ سهم عادلانه ترجیح دارد. L2 نوبت‌های ۷ روزه دارد و روزهای اضافه برابر تقسیم می‌شوند.",
        f"توازن DB بر اساس شمارش تجمعی تعطیل، عادی و کل در حداکثر {_persian_number(HISTORY_MONTH_LIMIT)} برنامه اخیر است؛ "
        "اولویت با درخواست عدم آنکالي، تعطیلات رسمی و سپس پایان‌هفته است. برنامه آخر برای شکستن تساوی استفاده می‌شود.",
    ]
    if 0 < len({display_name(name) for name in users.get("l1", [])}) < 4:
        notes.append("برای فاصلهٔ ۴ روزه حداقل ۴ عضو L1 لازم است؛ با اعضای فعلی، بیشترین فاصلهٔ ممکن با حفظ پوشش روزانه اعمال شد.")
    relevant_history = []
    remaining = {name: set(values) for name, values in (preferred or {}).items()}
    for role, role_names in users.items():
        # Keep the configured spelling, but do not assign a whitespace duplicate
        # as though it were another person.
        names = list({display_name(name): name for name in role_names}.values())
        if not names or not dates:
            assignments[role] = []
            continue
        keys = {display_name(name) for name in names}
        role_recent = [item for item in recent if item.role == role and display_name(item.person) in keys]
        role_last = [item for item in last if item.role == role and display_name(item.person) in keys]
        role_reservations = {name: _reservation_dates(name, reservations) for name in names}
        relevant_history.extend(role_recent)
        sequence = _suggest_role(role, names, dates, holidays, role_recent, role_last, role_reservations, remaining)
        for date, name in zip(dates, sequence):
            remaining.get(display_name(name), set()).discard(date)
        assignments[role] = sequence
        notes.extend(role_history_notes(role.upper(), names, sequence, dates, holidays, role_last, role_reservations))
        current_holiday = Counter(display_name(name) for name, date in zip(sequence, dates) if date in holidays)
        current_total = Counter(display_name(name) for name in sequence)
        previous_holiday = _counter([item for item in role_recent if item.holiday])
        previous_total = _counter(role_recent)
        notes.append(f"{role.upper()} · سهم پیشنهادی این دوره: {_counts_text(current_total)}.")
        for name in names:
            key = display_name(name)
            holiday = previous_holiday[key] + current_holiday[key]
            total = previous_total[key] + current_total[key]
            notes.append(
                f"{role.upper()} · {key} — مجموع سابقه و پیشنهاد: {holiday} تعطیل، {total - holiday} عادی، {total} کل."
            )
    notes.insert(0, _history_policy_note(relevant_history, cumulative=True))
    return assignments, notes
