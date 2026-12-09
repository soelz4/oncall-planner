from datetime import datetime, timedelta, timezone as dt_timezone

import jdatetime
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from app.auth import Principal
from app.services import calendar_payload


pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('today', [(1405, 8, 20), (1405, 9, 1), (1405, 1, 1), (1404, 1, 1)])
def test_calendar_marks_only_previous_days_across_month_and_year_boundaries(monkeypatch, today):
    monkeypatch.setattr('app.services.availability_today', lambda: today)
    start = jdatetime.date(*today) - timedelta(days=1)
    days = calendar_payload(start.year, start.month, start.day, 3)['days']
    assert [day['is_past'] for day in days] == [True, False, False]
    assert [day['is_today'] for day in days] == [False, True, False]


def test_past_and_future_periods_keep_history_and_holidays_readable(monkeypatch):
    monkeypatch.setattr('app.services.availability_today', lambda: (1405, 8, 20))
    past = calendar_payload(1405, 7, 16, 30)
    future = calendar_payload(1405, 9, 16, 30)
    assert all(day['is_past'] for day in past['days'])
    assert not any(day['is_past'] for day in future['days'])
    assert past['holidays'] == [day['jalali'] for day in past['days'] if day['is_holiday']]
    assert all(day['label'] for day in past['days'])


def test_calendar_day_changes_at_tehran_midnight_for_team_members(monkeypatch):
    client = APIClient()
    client.force_authenticate(user=Principal('member', frozenset(), frozenset({'cbs'})))
    current = datetime(2026, 11, 9, 20, 29, tzinfo=dt_timezone.utc)
    monkeypatch.setattr(timezone, 'now', lambda: current)
    with timezone.override('Asia/Tehran'):
        day = jdatetime.date.fromgregorian(date=timezone.localdate())
        query = {'year': day.year, 'month': day.month, 'day': day.day, 'count': 2}
        before = client.get('/api/calendar', query)
        current += timedelta(minutes=2)
        after = client.get('/api/calendar', query)
    assert before.status_code == after.status_code == 200
    assert [day['is_past'] for day in before.json()['days']] == [False, False]
    assert [day['is_past'] for day in after.json()['days']] == [True, False]
    assert [day['is_today'] for day in after.json()['days']] == [False, True]
