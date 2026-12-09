from collections import Counter

import pytest
from rest_framework.test import APIClient

from app.auth import Principal
from app.scheduler import build_monitoring_suggestion
from app.teams import MONITORING_SLOTS, team_users
from app.workbook import make_period


def assert_coverage(schedule, names, count, parallel):
    totals = Counter()
    for day in range(count):
        morning, night = schedule['morning'][day], schedule['night'][day]
        assert len(morning) == len(night) == parallel
        assert len(set(morning + night)) == parallel * 2
        assert set(morning + night) <= set(names)
        totals.update(morning + night)
    total_values = [totals[name] for name in names]
    assert max(total_values) - min(total_values) <= 1
    for name in names:
        work = ''.join('1' if any(name in schedule[shift][day] for shift in ('morning', 'night')) else '0' for day in range(count))
        nights = ''.join('1' if name in schedule['night'][day] else '0' for day in range(count))
        assert '1111' not in work and '111' not in nights
        for day in range(count - 1):
            assert not (nights[day] == '1' and work[day + 1] == '1')
        assert abs(sum(name in row for row in schedule['morning']) - sum(name in row for row in schedule['night'])) <= 1


@pytest.mark.parametrize('size,parallel,count', [(9,2,30), (7,2,29), (3,1,28), (5,1,31), (9,1,30), (65,1,30)])
def test_variable_rosters_have_full_coverage_balanced_shifts_and_rest(size, parallel, count):
    names = [f'Member {i}' for i in range(size)]
    dates = [day.jalali for day in make_period(1405,7,16,count).days]
    users = team_users('monitoring')
    group = 'cm' if parallel == 2 else 'internal'
    for role, slot in MONITORING_SLOTS.items():
        if slot['group'] == group:
            users[role] = names
    assignments, _ = build_monitoring_suggestion(users, dates, set(), [], [])
    schedule = {shift:[[assignments[role][day] for role,slot in MONITORING_SLOTS.items() if slot['group']==group and slot['shift']==shift] for day in range(count)] for shift in ('morning','night')}
    assert_coverage(schedule, names, count, parallel)


def test_large_roster_explains_longer_off_gaps():
    users = team_users('monitoring')
    for role in ('internal_m', 'internal_n'):
        users[role] = [f'Extra member {i}' for i in range(9)]
    dates = [day.jalali for day in make_period(1405,7,16,30).days]
    assignments, notes = build_monitoring_suggestion(users, dates, set(), [], [])
    assert all(len(values) == 30 for values in assignments.values())
    assert any('بازهٔ چهارروزه بدون شیفت' in note for note in notes)


@pytest.mark.django_db(transaction=True)
def test_roster_save_accepts_each_group_size_and_autofill_uses_saved_members():
    client = APIClient()
    client.force_authenticate(user=Principal('test',frozenset(),frozenset(),is_admin=True))
    sizes = {'cm':9, 'cbs':5, 'crm':3, 'internal':9}
    body = {group:[{'first_name':group, 'last_name':f'Member {i}'} for i in range(size)] for group,size in sizes.items()}
    response = client.put('/api/teams/monitoring/members',body,format='json')
    assert response.status_code == 200, response.content
    loaded = client.get('/api/teams/monitoring/members').json()['members']
    assert {group:len(rows) for group,rows in loaded.items()} == {**sizes, 'planners': 0}
    period = dict(year=1499,month=7,day=16,count=30)
    response = client.post('/api/schedules/suggest',{'team_id':'monitoring',**period,'holidays':[], 'users':team_users('monitoring')},format='json')
    assert response.status_code == 200,response.json()
    assignments = response.json()['assignments']
    for group,size in sizes.items():
        roles = {shift:[role for role,slot in MONITORING_SLOTS.items() if slot['group']==group and slot['shift']==shift] for shift in ('morning','night')}
        schedule = {shift:[[assignments[role][day] for role in ids] for day in range(30)] for shift,ids in roles.items()}
        assert_coverage(schedule,[f'{group} Member {i}' for i in range(size)],30,2 if group=='cm' else 1)
    body['cm'].append(body['cbs'][0])
    assert client.put('/api/teams/monitoring/members',body,format='json').status_code == 422
