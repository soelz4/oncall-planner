import json

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import AvailabilityNote, RequestAssignment, ScheduleDraft, TeamMember
from app.monitoring import options_for, planning_context, validate_plan
from app.names import canonical_name, canonical_parts
from app.scheduler import HistoryShift, _counter
from app.services import configured_assignment_users, manual_assignment_users
from app.teams import MONITORING_SLOTS, TEAM_CATALOG, team_member_groups, team_roles
from app.workbook import clean_name, make_period

pytestmark = pytest.mark.django_db


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr('app.services.availability_today', lambda: (1405, 7, 10))
    client = APIClient()
    client.force_authenticate(user=Principal('system', frozenset(), frozenset(), is_admin=True))
    return client


def body(count=4):
    return {'team_id': 'monitoring', 'year': 1405, 'month': 7, 'day': 16, 'count': count,
            'users': manual_assignment_users('monitoring'), 'holidays': [], 'monitoring_options': {}}


def suggest(client, payload):
    response = client.post('/api/schedules/suggest', payload, format='json')
    assert response.status_code == 200, response.content
    return response.json()['assignments']


def test_cross_group_substitutes_survive_draft_request_and_excel_roundtrip(client):
    payload = body()
    payload['assignments'] = suggest(client, payload)
    assignments = payload['assignments']
    original = assignments['cbs_m'][0]
    assignments['cm_m1'][0], assignments['cbs_m'][0] = assignments['cbs_m'][0], assignments['cm_m1'][0]
    assert client.put('/api/teams/monitoring/draft', payload, format='json').status_code == 200
    period = {key: payload[key] for key in ('year', 'month', 'day', 'count')}
    assert client.get('/api/teams/monitoring/draft', period).json()['assignments'] == assignments
    response = client.post('/api/requests', payload, format='json')
    assert response.status_code == 201, response.content
    assert RequestAssignment.objects.get(request_id=response.json()['id'], role='cm_m1', position=0).person_name == original
    exported = client.post('/api/export', {'schedule': json.dumps(payload)})
    assert exported.status_code == 200, exported.content
    uploaded = client.post('/api/requests/upload', {'team_id': 'monitoring', **period,
        'workbook': SimpleUploadedFile('substitutes.xlsx', exported.content)}, format='multipart')
    assert uploaded.status_code == 201, uploaded.content
    result = {role: list(RequestAssignment.objects.filter(request_id=uploaded.json()['id'], role=role).order_by('position').values_list('person_name', flat=True)) for role in MONITORING_SLOTS}
    assert result == assignments
    assignments['crm_m'][1] = assignments['cm_n1'][0]
    invalid = client.put('/api/teams/monitoring/draft', payload, format='json')
    assert invalid.status_code == 422 and 'استراحت' in invalid.json()['detail']


def test_shift_specific_pairs_drive_cp_sat_and_do_not_conflict_across_shifts(client):
    payload = body(8)
    users = configured_assignment_users('monitoring')
    first, second = users['cm_m1'][0], users['cbs_m'][0]
    payload['monitoring_options'] = {'pairs': [
        {'kind': 'together', 'first': first, 'second': second, 'date': '1405/07/18', 'shift': 'morning'},
        {'kind': 'apart', 'first': first, 'second': second, 'date': '', 'shift': 'night'},
    ]}
    assignments = suggest(client, payload)
    morning = {values[2] for role, values in assignments.items() if MONITORING_SLOTS[role]['shift'] == 'morning'}
    assert {first, second} <= morning
    for day in range(8):
        night = {values[day] for role, values in assignments.items() if MONITORING_SLOTS[role]['shift'] == 'night'}
        assert not {first, second} <= night
    dates = [day.jalali for day in make_period(1405, 7, 16, 8).days]
    options = options_for(payload, dates, users)
    validate_plan(assignments, dates, options, planning_context(dates))
    payload['assignments'] = assignments
    assert client.put('/api/teams/monitoring/draft', payload, format='json').status_code == 200
    assert ScheduleDraft.objects.get(team_id='monitoring').monitoring_options == options
    payload['monitoring_options']['pairs'][1]['shift'] = 'morning'
    assert client.post('/api/schedules/suggest', payload, format='json').status_code == 422


def test_selected_shift_pair_validation_and_legacy_default(client):
    users = configured_assignment_users('monitoring')
    first, second = users['cm_m1'][0], users['cbs_m'][0]
    dates = ['1405/07/16']
    rule = {'kind': 'together', 'first': first, 'second': second, 'date': dates[0], 'shift': 'morning'}
    context = {'previous_nights': set(), 'next_workers': set(), 'unavailable': {}}
    with pytest.raises(Exception, match='شیفت'):
        validate_plan({'cm_n1': [first], 'cbs_n': [second]}, dates, {'pairs': [rule]}, context)
    validate_plan({'cm_m1': [first], 'cbs_m': [second]}, dates, {'pairs': [rule]}, context)
    apart = {**rule, 'kind': 'apart'}
    validate_plan({'cm_n1': [first], 'cbs_n': [second]}, dates, {'pairs': [apart]}, context)
    del rule['shift']
    assert options_for({'monitoring_options': {'pairs': [rule]}}, dates, users)['pairs'][0]['shift'] == 'all'


@pytest.mark.parametrize('team', list(TEAM_CATALOG))
def test_non_rostered_planners_have_only_own_team_admin_access_and_survive_legacy_saves(client, team):
    for role in team_member_groups(team):
        if role != 'planners' and not TeamMember.objects.filter(team_id=team, role=role).exists():
            TeamMember.objects.create(team_id=team, role=role, first_name=f'Working {role}')
    members = client.get(f'/api/teams/{team}/members').json()['members']
    payload = {role: [{'first_name': member['firstName'], 'last_name': member['lastName'],
                       'email': member['email'], 'is_admin': member['isAdmin']} for member in values]
               for role, values in members.items()}
    payload['planners'] = [{'first_name': 'Planning', 'last_name': 'Only', 'email': 'planner@example.test', 'is_admin': False}]
    response = client.put(f'/api/teams/{team}/members', payload, format='json')
    assert response.status_code == 200, response.content
    assert response.json()['members']['planners'][0]['isAdmin'] is True
    assert all('Planning Only' not in names for names in manual_assignment_users(team).values())
    assert all('Planning Only' not in names for names in configured_assignment_users(team).values())
    client.force_authenticate(user=Principal('planner', frozenset(), frozenset({team}), email='PLANNER@example.test'))
    assert client.get('/api/profile').json()['admin_teams'] == [team]
    config = client.get('/api/config').json()
    assert config['team_id'] == team
    assert {role: [person['value'] for person in people] for role, people in config['users'].items()} == configured_assignment_users(team)
    legacy = {key: value for key, value in payload.items() if key != 'planners'}
    assert client.put(f'/api/teams/{team}/members', legacy, format='json').status_code == 200
    assert TeamMember.objects.filter(team_id=team, role='planners', is_admin=True).exists()
    plan = {**body(1), 'team_id': team, 'assignments': {role: [''] for role in team_roles(team)}}
    assert client.put(f'/api/teams/{team}/draft', plan, format='json').status_code == 200
    plan['assignments'][team_roles(team)[0]][0] = 'Planning Only'
    assert client.put(f'/api/teams/{team}/draft', plan, format='json').status_code == 422
    other = 'db' if team != 'db' else 'infra'
    assert client.put(f'/api/teams/{other}/draft', plan, format='json').status_code == 403
    report = client.get(f'/api/teams/{team}/report').json()['teams'][0]
    assert not any(person['name'] == 'Planning Only' for person in report['people'])


def test_planner_email_is_required_and_empty_working_pools_are_not_invented(client):
    payload = client.get('/api/teams/monitoring/members').json()['members']
    payload = {role: [{'first_name': m['firstName'], 'last_name': m['lastName']} for m in values] for role, values in payload.items()}
    payload['planners'] = [{'first_name': 'Planner'}]
    assert client.put('/api/teams/monitoring/members', payload, format='json').status_code == 422
    TeamMember.objects.filter(team_id='monitoring').delete()
    TeamMember.objects.create(team_id='monitoring', role='planners', first_name='Planning only', email='planner@example.test', is_admin=True)
    assert all(not names for names in configured_assignment_users('monitoring').values())


def test_one_normalizer_covers_arabic_letters_spacing_and_history_burden():
    variants = ["كاربر آزمايشي", "کاربر آزمایشی", "\u200fكاربر\u200c آزمایشی\u200e"]
    assert {canonical_name(name) for name in variants} == {"کاربر آزمایشی"}
    assert {clean_name(name) for name in variants} == {"کاربر آزمایشی"}
    assert canonical_parts("كاربر", "آزمايشي") == ("کاربر", "آزمایشی")
    assert canonical_name("علی رضا") != canonical_name("علیرضا")
    assert _counter([HistoryShift("crm_m", name, "1405/07/16", False) for name in variants]) == {"کاربر آزمایشی": 3}


def test_normalized_name_matches_notes_and_new_requests(client):
    TeamMember.objects.create(team_id="monitoring", role="crm", first_name="کاربر", last_name="آزمایشی")
    AvailabilityNote.objects.create(team_id="monitoring", member_name="كاربر آزمايشي", year=1405, month=7, day=18, shift="morning")
    payload = {"team_id": "monitoring", "member_name": "کاربر آزمایشی", "year": 1405, "month": 7, "day": 18, "description": "Time off"}
    assert client.post("/api/availability-notes", {**payload, "shift": "morning"}, format="json").status_code == 409
    response = client.post("/api/availability-notes", {**payload, "member_name": "كاربر آزمايشي", "shift": "night"}, format="json")
    assert response.status_code == 201 and response.json()["member_name"] == "کاربر آزمایشی"
