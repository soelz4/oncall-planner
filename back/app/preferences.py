"""Small shared objectives and explanations for requested on-call days."""
from app.names import canonical_name
from app.teams import monitoring_slot


def preference_objectives(model, opportunities):
    """Serve different people first, then requests, then spread equal totals."""
    reached, counts, squares = [], [], []
    for index, hits in enumerate(opportunities.values()):
        if not hits:
            continue
        total = model.NewIntVar(0, len(hits), f"preferred_total_{index}")
        model.Add(total == sum(hits))
        served = model.NewBoolVar(f"preferred_person_{index}")
        model.Add(total >= 1).OnlyEnforceIf(served)
        model.Add(total == 0).OnlyEnforceIf(served.Not())
        square = model.NewIntVar(0, len(hits) ** 2, f"preferred_square_{index}")
        model.AddMultiplicationEquality(square, [total, total])
        reached.append(served)
        counts.append(total)
        squares.append(square)
    return [-sum(reached), -sum(counts), sum(squares)] if reached else []


def preference_notes(assignments, dates, preferences):
    if not preferences:
        return []
    scheduled = {
        (canonical_name(name), date, monitoring_slot(role).get("shift", "oncall"))
        for role, values in assignments.items() for date, name in zip(dates, values) if name
    }
    missed, matched = {}, 0
    for name, requests in preferences.items():
        for date, shifts in requests:
            if any((name, date, shift) in scheduled for shift in shifts):
                matched += 1
            else:
                label = "صبح یا شب" if len(shifts) > 1 else {"morning": "صبح", "night": "شب", "oncall": ""}[shifts[0]]
                missed.setdefault(name, []).append(f"{date} {label}".strip())
    total = sum(map(len, preferences.values()))
    notes = [f"درخواست آنکالی: {matched} از {total} درخواست رعایت شد؛ درخواست، شیفت اضافه خارج از سهم عادلانه ایجاد نمی‌کند."]
    for name, days in missed.items():
        suffix = f" و {len(days)-6} مورد دیگر" if len(days) > 6 else ""
        notes.append(f"درخواست آنکالی رعایت‌نشده برای {name}: {'، '.join(days[:6])}{suffix}؛ پوشش، عدم آنکالی، استراحت و سهم عادلانه اولویت دارند.")
    return notes
