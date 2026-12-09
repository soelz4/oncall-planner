from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache

import jdatetime
from ortools.sat.python import cp_model

from app.names import canonical_name
from app.preferences import preference_notes, preference_objectives
from app.teams import MONITORING_GROUPS, MONITORING_SLOTS, monitoring_rule_shifts, monitoring_slot


@dataclass(frozen=True)
class HistoryShift:
    role: str
    person: str
    date: str
    holiday: bool
    period_key: str | None = None


def display_name(value: str) -> str:
    return canonical_name(value)


@lru_cache(maxsize=512)
def _is_weekend(date: str) -> bool:
    year, month, day = (int(part) for part in date.split("/"))
    return jdatetime.date(year, month, day).togregorian().weekday() in {3, 4}


def _counts_text(counts: Counter[str], unit: str = "روز") -> str:
    return "، ".join(
        f"{display_name(name)} ({count} {unit})" for name, count in counts.items()
    )


ReservationMap = Mapping[str, set[str]]
HISTORY_RECENT_WEIGHT = 0.15
HISTORY_LAST_BONUS = 0.45
HISTORY_MONTH_LIMIT = 6
MONITORING_HISTORY_SCALE = 20
MONITORING_STAGE_SECONDS = 0.5
MONITORING_SHIFTS = ("morning", "night")
PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _persian_number(value: int) -> str:
    return str(value).translate(PERSIAN_DIGITS)


def _history_period_count(items: list[HistoryShift]) -> int:
    """Count actual submitted periods, not Jalali month numbers in their dates."""
    return len({item.period_key or item.date[:7] for item in items})


def _history_policy_note(recent: list[HistoryShift], *, cumulative: bool = False) -> str:
    count = _history_period_count(recent)
    emphasis = "برنامه آخر برای شکستن تساوی استفاده می‌شود" if cumulative else "برنامه آخر وزن بیشتری دارد"
    return (
        f"سابقه مورد استفاده: {_persian_number(count)} برنامه ماهانه از پنجره حداکثر "
        f"{_persian_number(HISTORY_MONTH_LIMIT)} برنامه اخیر؛ {emphasis} "
        "و اولویت با درخواست عدم آنکالي، تعطیلات رسمی و سپس پایان‌هفته است."
    )


def _counter(items: list[HistoryShift], *, kind: str | None = None) -> Counter[str]:
    result: Counter[str] = Counter()
    for item in items:
        if kind == "specific" and (not item.holiday or _is_weekend(item.date)):
            continue
        if kind == "weekend" and (not item.holiday or not _is_weekend(item.date)):
            continue
        result[display_name(item.person)] += 1
    return result


def _history_burden(
    recent: list[HistoryShift], last: list[HistoryShift], *, kind: str | None = None
) -> dict[str, float]:
    """Return a compact six-period burden with extra emphasis on the latest period."""
    recent_counts = _counter(recent, kind=kind)
    last_counts = _counter(last, kind=kind)
    return {
        name: recent_counts[name] * HISTORY_RECENT_WEIGHT + last_counts[name] * HISTORY_LAST_BONUS
        for name in recent_counts.keys() | last_counts.keys()
    }


def _burden_cost(current: Counter[str], history: Mapping[str, float], names: set[str]) -> float:
    return sum((current[name] + history.get(name, 0.0)) ** 2 for name in names)


def _reservation_dates(name: str, reservations: ReservationMap | None) -> set[str]:
    if not reservations:
        return set()
    return set(reservations.get(name) or reservations.get(display_name(name)) or ())


def _holiday_sets(dates: list[str], holidays: set[str]) -> tuple[set[str], set[str]]:
    """Return (specific holidays, Thursday/Friday holidays) for this period."""
    date_set = set(dates)
    weekend = {date for date in date_set if _is_weekend(date)}
    selected = date_set & holidays
    return selected - weekend, selected & weekend


def _targets(
    users: list[str],
    days: int,
    recent: list[HistoryShift],
    last: list[HistoryShift],
    dates: list[str] | None = None,
    reservations: ReservationMap | None = None,
) -> dict[str, int]:
    if not users:
        return {}
    base, extras = divmod(days, len(users))
    history_total = _history_burden(recent, last)
    history_specific = _history_burden(recent, last, kind="specific")
    history_weekend = _history_burden(recent, last, kind="weekend")
    current_dates = set(dates or ())
    targets = {name: base for name in users}
    tie_breakers = {name: random.random() for name in users}

    def burden(name: str) -> tuple:
        key = display_name(name)
        reserved = len(_reservation_dates(name, reservations) & current_dates)
        return (
            reserved,
            history_specific.get(key, 0.0),
            history_weekend.get(key, 0.0),
            history_total.get(key, 0.0),
            tie_breakers[name],
        )

    ranked = sorted(users, key=burden)
    for name in ranked[:extras]:
        targets[name] += 1
    return targets


def _sequence_score(
    sequence: list[str],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
) -> tuple[int, float, float, float, int]:
    specific_dates, weekend_dates = _holiday_sets(dates, holidays)
    current_total = Counter(display_name(name) for name in sequence)
    current_specific = Counter(
        display_name(name)
        for name, date in zip(sequence, dates)
        if date in specific_dates
    )
    current_weekend = Counter(
        display_name(name)
        for name, date in zip(sequence, dates)
        if date in weekend_dates
    )
    history_total = _history_burden(recent, last)
    history_specific = _history_burden(recent, last, kind="specific")
    history_weekend = _history_burden(recent, last, kind="weekend")
    reserved_violations = sum(
        date in _reservation_dates(name, reservations)
        for name, date in zip(sequence, dates)
    )
    names = set(current_total) | set(history_total)
    boundary_repeat = int(bool(last and sequence and display_name(last[-1].person) == display_name(sequence[0])))
    # Tuple comparison makes the priority explicit and prevents a lower-level
    # improvement from ever outweighing a reserved or official-holiday issue.
    return (
        reserved_violations,
        _burden_cost(current_specific, history_specific, names),
        _burden_cost(current_weekend, history_weekend, names),
        _burden_cost(current_total, history_total, names),
        boundary_repeat,
    )


def _greedy_order(
    users: list[str],
    targets: dict[str, int],
    dates: list[str],
    holidays: set[str],
    last: list[HistoryShift],
    reservations: ReservationMap | None,
) -> list[str]:
    """Build one strong candidate before random exploration.

    Choosing each contiguous block by its local weighted cost makes a reserved
    date easy to avoid even when the team has many members. Random candidates
    below still provide a different valid order on every auto-fill click.
    """
    specific_dates, weekend_dates = _holiday_sets(dates, holidays)
    last_total = _counter(last)
    remaining = list(users)
    order: list[str] = []
    offset = 0
    while remaining:
        scored: list[tuple[tuple[int, int, int, float, float], str]] = []
        for name in remaining:
            segment = dates[offset:offset + targets[name]]
            reserved = _reservation_dates(name, reservations)
            priority = (
                sum(date in reserved for date in segment),
                sum(date in specific_dates for date in segment),
                sum(date in weekend_dates for date in segment),
                last_total[display_name(name)] * 5,
                random.random(),
            )
            scored.append((priority, name))
        _, selected = min(scored)
        order.append(selected)
        remaining.remove(selected)
        offset += targets[selected]
    return order


def _reservation_notes(
    sequence: list[str], dates: list[str], reservations: ReservationMap | None
) -> list[str]:
    if not reservations:
        return []
    current_dates = set(dates)
    relevant = {
        display_name(name): sorted(set(values) & current_dates)
        for name, values in reservations.items()
        if set(values) & current_dates
    }
    if not relevant:
        return []
    violations = [
        date
        for name, date in zip(sequence, dates)
        if date in _reservation_dates(name, reservations)
    ]
    if violations:
        return [
            "استثنای درخواست عدم آنکالي: "
            + "، ".join(f"{name} ({len(days)} روز)" for name, days in relevant.items())
            + "؛ به‌دلیل محدودیت توزیع، برخی درخواست‌های عدم آنکالي رعایت نشدند."
        ]
    return [
        "درخواست‌های عدم آنکالي اعضا رعایت شد: "
        + "، ".join(f"{name} ({len(days)} روز)" for name, days in relevant.items())
        + "."
    ]


def role_history_notes(
    label: str,
    users: list[str],
    sequence: list[str],
    dates: list[str],
    holidays: set[str],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
    *,
    unit: str = "روز",
) -> list[str]:
    """Explain the actual chosen sequence; never rerun a scheduling algorithm."""
    keys = {display_name(name) for name in users}
    previous = [item for item in last if display_name(item.person) in keys]
    scoped_reservations = {name: _reservation_dates(name, reservations) for name in users}
    notes = _reservation_notes(sequence, dates, scoped_reservations)
    previous_counts = _counter(previous)
    previous_weekend = _counter(previous, kind="weekend")
    previous_specific = _counter(previous, kind="specific")
    specific, weekend = _holiday_sets(dates, holidays)
    current_counts = Counter(display_name(name) for name in sequence if name)
    current_weekend = Counter(display_name(name) for name, date in zip(sequence, dates) if name and date in weekend)
    current_specific = Counter(display_name(name) for name, date in zip(sequence, dates) if name and date in specific)
    previous_parts = []
    if previous_weekend:
        previous_parts.append(f"پایان‌هفته: {_counts_text(previous_weekend, unit)}")
    if previous_specific:
        previous_parts.append(f"تعطیلات رسمی: {_counts_text(previous_specific, unit)}")
    if previous_parts:
        notes.append(f"نمونه برنامه قبلی {label} — " + "؛ ".join(previous_parts) + ".")
    elif previous_counts:
        notes.append(f"نمونه برنامه قبلی {label} — مجموع آنکال: {_counts_text(previous_counts, unit)}.")
    for name in dict.fromkeys(display_name(name) for name in users):
        before, current = previous_counts[name], current_counts[name]
        if before > current:
            notes.append(f"{name} در آخرین برنامه {before} {unit} آنکال داشت؛ با در نظر گرفتن سابقه، این دوره {current} {unit} دریافت کرد.")
        details = []
        if previous_weekend[name]:
            details.append(f"{previous_weekend[name]} {unit} پایان‌هفته")
        if previous_specific[name]:
            details.append(f"{previous_specific[name]} تعطیلی رسمی")
        if details:
            notes.append(
                f"{name} در برنامه‌ی قبل {' و '.join(details)} آنکال داشت؛ سهم این دوره: "
                f"{current_weekend[name]} {unit} پایان‌هفته و {current_specific[name]} تعطیلی رسمی."
            )
    if current_weekend:
        notes.append(f"تعطیلات پایان‌هفته {label} این دوره: {_counts_text(current_weekend, unit)}.")
    if current_specific:
        notes.append(f"تعطیلات رسمی {label} این دوره: {_counts_text(current_specific, unit)}.")
    return notes


def suggest_role(
    role: str,
    users: list[str],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
    *, preferred: ReservationMap | None = None,
) -> tuple[list[str], list[str]]:
    users = list(dict.fromkeys(users))
    if not users:
        return [], []
    user_keys = {display_name(name) for name in users}
    role_recent = [item for item in recent if item.role == role and display_name(item.person) in user_keys]
    role_last = [item for item in last if item.role == role and display_name(item.person) in user_keys]
    targets = _targets(users, len(dates), role_recent, role_last, dates, reservations)
    if any(_reservation_dates(name, preferred) & set(dates) for name in users):
        sequence = _preferred_sequence(users, targets, dates, holidays, role_recent, role_last, reservations, preferred)
        return sequence, role_history_notes(role.upper(), users, sequence, dates, holidays, role_last, reservations)
    candidates: list[tuple[tuple[int, float, float, float, int], list[str]]] = []
    base_order = _greedy_order(users, targets, dates, holidays, role_last, reservations)
    for attempt in range(max(192, len(users) * 64)):
        order = base_order if attempt == 0 else random.sample(users, len(users))
        sequence = [name for name in order for _ in range(targets[name])]
        candidates.append((_sequence_score(sequence, dates, holidays, role_recent, role_last, reservations), sequence))
    best_score = min(score for score, _ in candidates)
    sequence = random.choice([item for score, item in candidates if score == best_score])

    notes = role_history_notes(role.upper(), users, sequence, dates, holidays, role_last, reservations)
    if role_last and sequence and display_name(role_last[-1].person) == display_name(sequence[0]):
        notes.append(
            f"تکرار {display_name(sequence[0])} در مرز دو برنامه برای حفظ توازن تعطیلات و مجموع آنکال انتخاب شد."
        )
    return sequence, notes


def _preferred_sequence(users, targets, dates, holidays, recent, last, reservations, preferred):
    """Place existing contiguous, quota-sized blocks with requested-day costs."""
    model = cp_model.CpModel()
    variables = {(name, day, "oncall"): model.NewBoolVar(f"work_{person}_{day}")
                 for person, name in enumerate(users) for day in range(len(dates))}
    intervals, opportunities = [], {}
    for person, name in enumerate(users):
        count = targets[name]
        model.Add(sum(variables[name, day, "oncall"] for day in range(len(dates))) == count)
        if count:
            start = model.NewIntVar(0, len(dates) - count, f"start_{person}")
            intervals.append(model.NewFixedSizeIntervalVar(start, count, f"block_{person}"))
            for day in range(len(dates)):
                model.Add(start <= day).OnlyEnforceIf(variables[name, day, "oncall"])
                model.Add(start + count > day).OnlyEnforceIf(variables[name, day, "oncall"])
        opportunities[name] = [variables[name, day, "oncall"] for day, date in enumerate(dates)
                               if date in _reservation_dates(name, preferred)]
    model.AddNoOverlap(intervals)
    for day in range(len(dates)):
        model.AddExactlyOne(variables[name, day, "oncall"] for name in users)
    avoid = sum(variables[name, day, "oncall"] for name in users for day, date in enumerate(dates)
                if date in _reservation_dates(name, reservations))
    stages = [avoid, *preference_objectives(model, opportunities)]
    official, weekend = _holiday_sets(dates, holidays)
    for days, burden, label in (([i for i, date in enumerate(dates) if date in official], _history_burden(recent, last, kind="specific"), "official"),
                                ([i for i, date in enumerate(dates) if date in weekend], _history_burden(recent, last, kind="weekend"), "weekend"),
                                (list(range(len(dates))), _history_burden(recent, last), "total")):
        stages.append(_monitoring_fairness_cost(model, variables, users, days, ("oncall",), burden, label))
    if last:
        stages.append(sum(variables[name, 0, "oncall"] for name in users if display_name(name) == display_name(last[-1].person)))
    _, values = _solve_monitoring_stages(model, variables, stages)
    if values is None:
        raise ValueError("چیدمان درخواست‌های روز در زمان مجاز کامل نشد؛ دوباره تلاش کنید.")
    return [next(name for name in users if values[name, day, "oncall"]) for day in range(len(dates))]


def build_suggestion(
    users: dict[str, list[str]],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
    *, preferred: ReservationMap | None = None,
) -> tuple[dict[str, list[str]], list[str]]:
    if set(MONITORING_SLOTS).issubset(users):
        context = {"previous_nights": set(), "next_workers": set(), "unavailable": {},
                   "preferred": {name: [(date, MONITORING_SHIFTS) for date in values if date in dates] for name, values in preferred.items()}} if preferred else None
        return build_monitoring_suggestion(users, dates, holidays, recent, last, reservations, context=context)
    assignments: dict[str, list[str]] = {}
    notes: list[str] = []
    remaining = {name: set(values) for name, values in (preferred or {}).items()}
    for role, role_users in users.items():
        assignments[role], role_notes = suggest_role(role, role_users, dates, holidays, recent, last, reservations, preferred=remaining)
        for date, name in zip(dates, assignments[role]):
            remaining.get(display_name(name), set()).discard(date)
        notes.extend(note for note in role_notes if note not in notes)
    notes.insert(0, _history_policy_note(recent))
    if not notes:
        notes.append("توزیع این دوره با سابقه‌ی اخیر متعادل است و استثنای مهمی ندارد.")
    return assignments, notes


def _monitoring_shift_burden(
    recent: list[HistoryShift], last: list[HistoryShift], shift: str
) -> dict[str, float]:
    return _history_burden(
        [item for item in recent if monitoring_slot(item.role).get("shift") == shift],
        [item for item in last if monitoring_slot(item.role).get("shift") == shift],
    )


def _new_monitoring_model(
    names: list[str],
    dates: list[str],
    parallel: int,
    *,
    limit_work_streak: bool = True,
    limit_night_streak: bool = True,
    model: cp_model.CpModel | None = None,
    balanced: bool = True,
) -> tuple[cp_model.CpModel, dict[tuple[str, int, str], cp_model.IntVar]]:
    model = model if model is not None else cp_model.CpModel()
    assignments = {
        (name, day, shift): model.NewBoolVar(f"shift_{person}_{day}_{shift_index}")
        for person, name in enumerate(names)
        for day in range(len(dates))
        for shift_index, shift in enumerate(MONITORING_SHIFTS)
    }

    for day in range(len(dates)):
        for shift in MONITORING_SHIFTS:
            model.Add(sum(assignments[name, day, shift] for name in names) == parallel)

    minimum, remainder = divmod(len(dates) * parallel * 2, len(names))
    maximum = minimum + bool(remainder)
    for name in names:
        for day in range(len(dates)):
            model.Add(sum(assignments[name, day, shift] for shift in MONITORING_SHIFTS) <= 1)

        total = sum(
            assignments[name, day, shift]
            for day in range(len(dates))
            for shift in MONITORING_SHIFTS
        )
        morning = sum(assignments[name, day, "morning"] for day in range(len(dates)))
        night = sum(assignments[name, day, "night"] for day in range(len(dates)))
        if balanced:
            model.AddLinearConstraint(total, minimum, maximum)
            model.Add(morning - night <= 1)
            model.Add(night - morning <= 1)
        for day in range(len(dates) - 1):
            model.Add(assignments[name, day, "night"] + sum(
                assignments[name, day + 1, shift] for shift in MONITORING_SHIFTS
            ) <= 1)

        if limit_work_streak:
            for start in range(max(0, len(dates) - 3)):
                model.Add(
                    sum(
                        assignments[name, day, shift]
                        for day in range(start, start + 4)
                        for shift in MONITORING_SHIFTS
                    )
                    <= 3
                )
        if limit_night_streak:
            for start in range(max(0, len(dates) - 2)):
                model.Add(sum(assignments[name, day, "night"] for day in range(start, start + 3)) <= 2)

    return model, assignments


def _monitoring_fairness_cost(
    model: cp_model.CpModel,
    assignments: Mapping[tuple[str, int, str], cp_model.IntVar],
    names: list[str],
    day_indexes: list[int],
    shifts: tuple[str, ...],
    history: Mapping[str, float],
    label: str,
):
    if not day_indexes:
        return None
    costs = []
    for person, name in enumerate(names):
        current = model.NewIntVar(0, len(day_indexes), f"{label}_count_{person}")
        model.Add(
            current
            == sum(assignments[name, day, shift] for day in day_indexes for shift in shifts)
        )
        history_value = round(history.get(display_name(name), 0.0) * MONITORING_HISTORY_SCALE)
        values = [
            (history_value + count * MONITORING_HISTORY_SCALE) ** 2
            for count in range(len(day_indexes) + 1)
        ]
        cost = model.NewIntVar(min(values), max(values), f"{label}_cost_{person}")
        model.AddElement(current, values, cost)
        costs.append(cost)
    return sum(costs)


def _monitoring_solver(seconds: float = MONITORING_STAGE_SECONDS) -> cp_model.CpSolver:
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = seconds
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 0
    return solver


def _solve_monitoring_stages(
    model: cp_model.CpModel,
    assignments: Mapping[tuple[str, int, str], cp_model.IntVar],
    stages: list,
    *, first_seconds: float = 2.0, stage_seconds: float = MONITORING_STAGE_SECONDS,
) -> tuple[int, dict[tuple[str, int, str], int] | None]:
    # Find coverage before optimizing preferences, so a difficult objective
    # cannot discard an otherwise valid roster.
    solver = _monitoring_solver(first_seconds)
    status = solver.Solve(model)
    if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
        return status, None
    values = {key: solver.Value(variable) for key, variable in assignments.items()}
    active_stages = [stage for stage in stages if stage is not None]
    if not active_stages:
        active_stages = [0]

    for index, objective in enumerate(active_stages):
        solver = _monitoring_solver(stage_seconds)
        model.ClearHints()
        for key, value in values.items():
            model.AddHint(assignments[key], value)
        model.Minimize(objective)
        status = solver.Solve(model)
        if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
            return (cp_model.FEASIBLE, values) if values is not None else (status, None)
        values = {key: solver.Value(variable) for key, variable in assignments.items()}
        if status != cp_model.OPTIMAL or index == len(active_stages) - 1:
            break
        model.Add(objective == round(solver.ObjectiveValue()))
    return status, values


def _monitoring_history_details(
    assignments: dict[str, list[str]],
    dates: list[str],
    holidays: set[str],
    last: list[HistoryShift],
) -> list[str]:
    notes: list[str] = []
    for group, definition in MONITORING_GROUPS.items():
        roles = [role for role, slot in MONITORING_SLOTS.items() if slot["group"] == group]
        members = list(dict.fromkeys(
            display_name(name)
            for role in roles
            for name in assignments.get(role, [])
            if display_name(name)
        ))
        member_keys = set(members)
        group_last = [
            item for item in last
            if item.role in roles and display_name(item.person) in member_keys
        ]
        if not group_last:
            continue
        label = definition["label"]
        for shift, shift_label in (("morning", "صبح"), ("night", "شب")):
            shift_roles = [role for role in roles if MONITORING_SLOTS[role]["shift"] == shift]
            previous_shift = _counter([item for item in group_last if item.role in shift_roles])
            if previous_shift:
                notes.append(
                    f"نمونه برنامه قبلی {label} · شیفت {shift_label} — {_counts_text(previous_shift, 'شیفت')}."
                )
        entries = [(name, date) for role in roles for name, date in zip(assignments.get(role, []), dates)]
        notes.extend(role_history_notes(
            label, members, [name for name, _ in entries], [date for _, date in entries],
            holidays, group_last, unit="شیفت",
        ))
    return notes


def _monitoring_component(users, dates, holidays, recent, last, reservations, options, context, group_ids):
    model = cp_model.CpModel()
    variables, groups = {}, {}
    workload, off_windows, official, weekend, nights, history = [], [], [], [], [], []
    official_dates, weekend_dates = _holiday_sets(dates, holidays)
    indexes = list(range(len(dates)))
    for group, definition in MONITORING_GROUPS.items():
        if group not in group_ids:
            continue
        roles = [role for role, slot in MONITORING_SLOTS.items() if slot["group"] == group]
        names = list(dict.fromkeys(display_name(name) for role in roles for name in users.get(role, [])))
        parallel = 2 if group == "cm" else 1
        if len(names) < parallel * 2:
            raise ValueError(f"گروه {definition['label']} برای پوشش صبح و شب حداقل {parallel * 2} عضو متفاوت نیاز دارد.")
        if any(name in existing for existing, _ in groups.values() for name in names):
            raise ValueError("هر عضو مانیتورینگ باید فقط در یک گروه باشد.")
        groups[group] = (names, roles)
        model, current = _new_monitoring_model(names, dates, parallel, model=model, balanced=not options["pairs"])
        variables.update(current)
        minimum, remainder = divmod(len(dates) * parallel * 2, len(names))
        maximum = minimum + bool(remainder)
        for person, name in enumerate(names):
            total = sum(current[name, day, shift] for day in indexes for shift in MONITORING_SHIFTS)
            morning = sum(current[name, day, "morning"] for day in indexes)
            night = sum(current[name, day, "night"] for day in indexes)
            if options["pairs"]:
                for label, expression in (("under", minimum - total), ("over", total - maximum),
                                          ("morning", morning - night - 1), ("night", night - morning - 1)):
                    deviation = model.NewIntVar(0, len(dates), f"{group}_{label}_{person}")
                    model.AddMaxEquality(deviation, [0, expression])
                    workload.append(deviation)
            for day, date in enumerate(dates):
                for shift in MONITORING_SHIFTS:
                    if ((date, shift) in context["unavailable"].get(name, set())
                            or date in _reservation_dates(name, reservations)):
                        model.Add(current[name, day, shift] == 0)
                if day == 0 and name in context["previous_nights"]:
                    model.Add(current[name, day, "morning"] + current[name, day, "night"] == 0)
                if day == len(dates) - 1 and name in context["next_workers"]:
                    model.Add(current[name, day, "night"] == 0)
            for start in range(max(0, len(dates) - 3)):
                idle = model.NewBoolVar(f"{group}_off_{person}_{start}")
                work = sum(current[name, day, shift] for day in range(start, start + 4) for shift in MONITORING_SHIFTS)
                model.Add(work == 0).OnlyEnforceIf(idle)
                model.Add(work >= 1).OnlyEnforceIf(idle.Not())
                off_windows.append(idle)
        group_recent = [item for item in recent if display_name(item.person) in names]
        group_last = [item for item in last if display_name(item.person) in names]
        for output, days, shifts, burden, label in (
            (official, [i for i, date in enumerate(dates) if date in official_dates], MONITORING_SHIFTS, _history_burden(group_recent, group_last, kind="specific"), "official"),
            (weekend, [i for i, date in enumerate(dates) if date in weekend_dates], MONITORING_SHIFTS, _history_burden(group_recent, group_last, kind="weekend"), "weekend"),
            (nights, indexes, ("night",), _monitoring_shift_burden(group_recent, group_last, "night"), "night"),
            (history, indexes, MONITORING_SHIFTS, _history_burden(group_recent, group_last), "total"),
        ):
            cost = _monitoring_fairness_cost(model, current, names, days, shifts, burden, f"{group}_{label}")
            if cost is not None:
                output.append(cost)
    for rule in options["pairs"]:
        shifts = monitoring_rule_shifts(rule)
        if rule["kind"] == "together":
            days = [index for index, date in enumerate(dates) if not rule["date"] or date == rule["date"]]
            model.Add(sum(variables[rule["first"], day, shift] for day in days for shift in shifts) >= 1)
        for day, date in enumerate(dates):
            if rule["date"] and rule["date"] != date:
                continue
            for shift in shifts:
                first, second = variables[rule["first"], day, shift], variables[rule["second"], day, shift]
                model.Add(first == second) if rule["kind"] == "together" else model.Add(first + second <= 1)
    opportunities = {name: [sum(variables[name, dates.index(date), shift] for shift in shifts)
                            for date, shifts in context.get("preferred", {}).get(name, []) if date in dates]
                     for name in {name for names, _ in groups.values() for name in names}}
    stages = ([sum(workload)] if workload else []) + preference_objectives(model, opportunities)
    stages += [sum(values) for values in (history, official, weekend, nights, off_windows) if values]
    status, values = _solve_monitoring_stages(model, variables, stages, first_seconds=2.0 if len(group_ids) == 1 else 6.0, stage_seconds=0.75)
    if values is None:
        if status == cp_model.INFEASIBLE:
            raise ValueError("چیدمان ممکن نیست؛ پوشش گروه‌ها، استراحت روز پس از شب، عدم آنکالی و قوانین کنار هم بودن/نبودن را بررسی کنید.")
        raise ValueError("چیدمان در زمان مجاز کامل نشد؛ تعداد قوانین همراهی را کاهش دهید یا دوباره تلاش کنید.")
    return values, groups


def build_monitoring_suggestion(
    users: dict[str, list[str]],
    dates: list[str],
    holidays: set[str],
    recent: list[HistoryShift],
    last: list[HistoryShift],
    reservations: ReservationMap | None = None,
    *, options: dict | None = None, context: dict | None = None,
) -> tuple[dict[str, list[str]], list[str]]:
    options = options or {"use_history": True, "pairs": []}
    context = context or {"previous_nights": set(), "next_workers": set(), "unavailable": {}}
    if not options["use_history"]:
        recent, last = [], []
    member_groups = {}
    for role, slot in MONITORING_SLOTS.items():
        for raw in users.get(role, []):
            name = display_name(raw)
            if name in member_groups and member_groups[name] != slot["group"]:
                raise ValueError("هر عضو مانیتورینگ باید فقط در یک گروه باشد.")
            member_groups[name] = slot["group"]
    # Only groups linked by pair rules share a model. Independent groups stay
    # small, so holiday/history optimization remains fast as the roster grows.
    edges = {group: set() for group in MONITORING_GROUPS}
    for rule in options["pairs"]:
        first, second = member_groups[rule["first"]], member_groups[rule["second"]]
        edges[first].add(second)
        edges[second].add(first)
    remaining, groups, values = set(MONITORING_GROUPS), {}, {}
    while remaining:
        pending = [next(group for group in MONITORING_GROUPS if group in remaining)]
        component = set()
        while pending:
            group = pending.pop()
            if group in component:
                continue
            component.add(group)
            remaining.discard(group)
            pending.extend(edges[group] - component)
        local_options = {**options, "pairs": [rule for rule in options["pairs"] if member_groups[rule["first"]] in component]}
        result, definitions = _monitoring_component(users, dates, holidays, recent, last, reservations, local_options, context, component)
        values.update(result)
        groups.update(definitions)
    indexes = list(range(len(dates)))
    assignments = {role: [""] * len(dates) for role in MONITORING_SLOTS}
    unbalanced = 0
    for names, roles in groups.values():
        for shift in MONITORING_SHIFTS:
            shift_roles = [role for role in roles if MONITORING_SLOTS[role]["shift"] == shift]
            for day in indexes:
                selected = [name for name in names if values[name, day, shift]]
                for role, name in zip(shift_roles, selected):
                    assignments[role][day] = name
        counts = [sum(values[name, day, shift] for day in indexes for shift in MONITORING_SHIFTS) for name in names]
        unbalanced += int(max(counts) - min(counts) > 1)
    notes = [_history_policy_note(recent) if recent else
             ("استفاده از سابقه خاموش است؛ چیدمان فقط با شرایط این دوره انجام شد." if not options["use_history"] else "سابقه‌ای برای این گروه موجود نبود؛ چیدمان با شرایط این دوره انجام شد.")]
    notes.append("پوشش کامل صبح و شب، حداکثر یک شیفت در روز، استراحت کامل روز پس از شب و حداکثر ۳ روز کاری متوالی رعایت شد.")
    if options["pairs"]:
        notes.append(f"{len(options['pairs'])} قانون کنار هم بودن/نبودن در شیفت‌های تعیین‌شده رعایت شد.")
    if context["unavailable"] or reservations:
        notes.append("درخواست‌های عدم آنکالی برای شیفت‌های انتخاب‌شده رعایت شد.")
    if unbalanced:
        notes.append("برای رعایت قوانین همراهی و پوشش شیفت‌ها، سهم بعضی اعضا بیش از یک شیفت تفاوت دارد.")
    idle_count = sum(not any(values[name, day, shift] for day in range(start, start + 4) for shift in MONITORING_SHIFTS)
                     for names, _ in groups.values() for name in names for start in range(max(0, len(dates) - 3)))
    notes.append(f"{idle_count} بازهٔ چهارروزه بدون شیفت برای اعضا وجود دارد؛ فاصلهٔ شیفت‌ها تا حد امکان کوتاه شد." if idle_count else "سقف ۳ روز OFF متوالی نیز رعایت شد.")
    notes.extend(_monitoring_history_details(assignments, dates, holidays, last))
    notes.extend(preference_notes(assignments, dates, {name: values for name, values in context.get("preferred", {}).items() if name in member_groups}))
    return assignments, notes
