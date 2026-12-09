"""Small bootstrap catalog for the on-call teams."""

from __future__ import annotations

from app.names import canonical_name


SINGLE_LAYER_TEAMS = frozenset({"cm", "cbs", "crm", "siebel", "monitoring"})
PLANNER_GROUP = "planners"

MONITORING_GROUPS = {
    "cm": {"label": "C&M", "members": []},
    "cbs": {"label": "CBS", "members": []},
    "crm": {"label": "CRM", "members": []},
    "internal": {"label": "Internal", "members": []},
}

MONITORING_SLOTS = {
    "cm_m1": {"group": "cm", "shift": "morning", "label": "C&M ۱"},
    "cm_m2": {"group": "cm", "shift": "morning", "label": "C&M ۲"},
    "cbs_m": {"group": "cbs", "shift": "morning", "label": "CBS"},
    "crm_m": {"group": "crm", "shift": "morning", "label": "CRM"},
    "internal_m": {"group": "internal", "shift": "morning", "label": "Internal"},
    "cm_n1": {"group": "cm", "shift": "night", "label": "C&M ۱"},
    "cm_n2": {"group": "cm", "shift": "night", "label": "C&M ۲"},
    "cbs_n": {"group": "cbs", "shift": "night", "label": "CBS"},
    "crm_n": {"group": "crm", "shift": "night", "label": "CRM"},
    "internal_n": {"group": "internal", "shift": "night", "label": "Internal"},
}


def monitoring_slot(role: str) -> dict:
    """Resolve current slots and additional shifts found in historical sources."""
    if role in MONITORING_SLOTS:
        return MONITORING_SLOTS[role]
    group, _, suffix = role.rpartition("_")
    if group in MONITORING_GROUPS and len(suffix) > 1 and suffix[0] in "mn" and suffix[1:].isdigit():
        return {"group": group, "shift": "morning" if suffix[0] == "m" else "night"}
    return {}


def monitoring_rule_shifts(rule: dict) -> tuple[str, ...]:
    return ("morning", "night") if rule.get("shift", "all") == "all" else (rule["shift"],)


TEAM_CATALOG = {
    "infra": {"name": "زیرساخت OS", "world": "OS و زیرساخت", "l1": [], "l2": []},
    "db": {"name": "زیرساخت DB", "world": "پایگاه داده", "l1": [], "l2": []},
    "cm": {"name": "زیرساخت C&M", "world": "C&M", "l1": [], "l2": []},
    "cbs": {"name": "زیرساخت CBS", "world": "CBS", "l1": [], "l2": []},
    "crm": {"name": "زیرساخت CRM", "world": "CRM", "l1": [], "l2": []},
    "siebel": {"name": "زیرساخت Siebel", "world": "Siebel", "l1": [], "l2": []},
    "monitoring": {"name": "مانیتورینگ", "world": "Monitoring"},
}


def team_users(team_id: str) -> dict[str, list[str]]:
    team = TEAM_CATALOG.get(team_id)
    if not team:
        raise KeyError(team_id)
    if team_id == "monitoring":
        return {
            role: [canonical_name(name) for name in MONITORING_GROUPS[slot["group"]]["members"]]
            for role, slot in MONITORING_SLOTS.items()
        }
    return {role: [canonical_name(name) for name in team[role]] for role in ("l1", "l2")}


def team_roles(team_id: str) -> tuple[str, ...]:
    """Return the layers that are actually used by a team."""
    if team_id == "monitoring":
        return tuple(MONITORING_SLOTS)
    return ("l1",) if team_id in SINGLE_LAYER_TEAMS else ("l1", "l2")


def team_member_groups(team_id: str) -> tuple[str, ...]:
    working = tuple(MONITORING_GROUPS) if team_id == "monitoring" else team_roles(team_id)
    return (*working, PLANNER_GROUP)


def team_member_users(team_id: str) -> dict[str, list[str]]:
    if team_id == "monitoring":
        return {**{key: [canonical_name(name) for name in value["members"]] for key, value in MONITORING_GROUPS.items()}, PLANNER_GROUP: []}
    return {**team_users(team_id), PLANNER_GROUP: []}


def team_schema(team_id: str) -> dict:
    if team_id == "monitoring":
        return {
            "kind": "monitoring",
            "member_groups": [{"id": key, "label": value["label"]} for key, value in MONITORING_GROUPS.items()] + [{"id": PLANNER_GROUP, "label": "برنامه‌ریزان", "participates": False}],
            "assignment_roles": [{"id": key, **value} for key, value in MONITORING_SLOTS.items()],
        }
    roles = team_roles(team_id)
    return {
        "kind": "layers",
        "member_groups": [{"id": role, "label": role.upper()} for role in roles] + [{"id": PLANNER_GROUP, "label": "برنامه‌ریزان", "participates": False}],
        "assignment_roles": [{"id": role, "group": role, "shift": "oncall", "label": role.upper()} for role in roles],
    }
