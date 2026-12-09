"""Supply fictional rosters for planner tests without shipping any seed data."""

import pytest

from app.teams import MONITORING_GROUPS, TEAM_CATALOG


@pytest.fixture(autouse=True)
def fictional_rosters(monkeypatch):
    layered_rosters = {
        ('infra', 'l1'): ['عضو نمونه 09', 'عضو نمونه 57', 'عضو نمونه 11', 'عضو نمونه 21', 'عضو نمونه 39', 'عضو نمونه 44', 'عضو نمونه 56', 'عضو نمونه 05'],
        ('infra', 'l2'): ['عضو نمونه 58', 'عضو نمونه 22', 'عضو نمونه 61', 'عضو نمونه 19', 'عضو نمونه 12'],
        ('db', 'l1'): ['عضو نمونه 63', 'عضو نمونه 32', 'عضو نمونه 04', 'عضو نمونه 38', 'عضو نمونه 52', 'عضو نمونه 16', 'عضو نمونه 60', 'عضو نمونه 10'],
        ('db', 'l2'): ['عضو نمونه 18', 'عضو نمونه 48', 'عضو نمونه 23'],
        ('cm', 'l1'): ['عضو نمونه 35', 'عضو نمونه 40', 'عضو نمونه 62', 'عضو نمونه 14', 'عضو نمونه 37', 'عضو نمونه 49'],
        ('cm', 'l2'): [],
        ('cbs', 'l1'): ['عضو نمونه 43', 'عضو نمونه 36'],
        ('cbs', 'l2'): [],
        ('crm', 'l1'): ['عضو نمونه 20', 'عضو نمونه 15', 'عضو نمونه 54'],
        ('crm', 'l2'): [],
        ('siebel', 'l1'): ['عضو نمونه 53', 'عضو نمونه 33'],
        ('siebel', 'l2'): [],
    }
    for (team, role), names in layered_rosters.items():
        monkeypatch.setitem(TEAM_CATALOG[team], role, names)

    monitoring_rosters = {
        'cm': ['عضو نمونه 24', 'عضو نمونه 42', 'عضو نمونه 34', 'عضو نمونه 51', 'عضو نمونه 08', 'عضو نمونه 25', 'عضو نمونه 59', 'عضو نمونه 55'],
        'cbs': ['عضو نمونه 28', 'عضو نمونه 01', 'عضو نمونه 45', 'عضو نمونه 47'],
        'crm': ['عضو نمونه 27', 'عضو نمونه 29', 'عضو نمونه 03', 'عضو نمونه 30'],
        'internal': ['عضو نمونه 50', 'عضو نمونه 07', 'عضو نمونه 46', 'عضو نمونه 06', 'عضو نمونه 02'],
    }
    for group, names in monitoring_rosters.items():
        monkeypatch.setitem(MONITORING_GROUPS[group], "members", names)
