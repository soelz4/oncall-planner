from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import pytest
from django.db import close_old_connections, connection, connections
from django.db.migrations.executor import MigrationExecutor
from rest_framework.test import APIClient

from app.auth import Principal
from app.db_scheduler import build_db_suggestion
from app.models import AvailabilityNote, ScheduleDraft, TeamMember
from app.scheduler import build_suggestion, build_monitoring_suggestion
from app.services import configured_assignment_users, member_name
from app.teams import MONITORING_SLOTS, TEAM_CATALOG, team_member_users


@pytest.fixture
def admin(db, monkeypatch):
    monkeypatch.setattr('app.services.availability_today', lambda: (1499, 7, 1))
    client = APIClient()
    client.force_authenticate(user=Principal('system', frozenset(), frozenset(), is_admin=True))
    return client


def roster(team):
    for role, names in team_member_users(team).items():
        if role == 'planners':
            continue
        for name in names:
            first, _, last = name.partition(' ')
            TeamMember.objects.get_or_create(team_id=team, role=role, first_name=first, last_name=last)
    return configured_assignment_users(team)


def request_body(team, name, day=18, kind='preferred', shift='all'):
    return {'team_id': team, 'member_name': name, 'year': 1499, 'month': 7, 'day': day,
            'kind': kind, 'shift': shift, 'description': '' if kind == 'preferred' else 'Unavailable'}


@pytest.mark.parametrize('team', list(TEAM_CATALOG))
def test_every_team_can_request_a_day_and_its_admin_can_delete_both_types(admin, team):
    users = roster(team)
    name = next(iter(users.values()))[0]
    member = TeamMember.objects.filter(team_id=team).first()
    member.email = 'owner@example.test'; member.save()
    owner_name = f'{member.first_name} {member.last_name}'.strip()
    owner = APIClient()
    owner.force_authenticate(user=Principal('owner', frozenset(), frozenset({team}), email=member.email))
    created = owner.post('/api/availability-notes', request_body(team, owner_name), format='json')
    assert created.status_code == 201, created.content
    assert created.json()['kind'] == 'preferred' and created.json()['description'] == ''
    assert not admin.get('/api/availability-notes', {'team_id': team}).json()['items']
    assert len(admin.get('/api/availability-notes', {'team_id': team, 'kind': 'all'}).json()['items']) == 1
    assert owner.post('/api/availability-notes', request_body(team, owner_name), format='json').status_code == 409
    assert owner.post('/api/availability-notes', request_body(team, owner_name, kind='unavailable'), format='json').status_code == 409
    blocked = owner.post('/api/availability-notes', request_body(team, owner_name, day=19, kind='unavailable'), format='json')
    assert blocked.status_code == 201
    team_admin = TeamMember.objects.create(team_id=team, role='planners', first_name='Planner', email='planner@example.test', is_admin=True)
    manager = APIClient()
    manager.force_authenticate(user=Principal('manager', frozenset(), frozenset({team}), email=team_admin.email))
    values = manager.get('/api/availability-notes', {'team_id': team, 'kind': 'all'}).json()['items']
    assert all(value['can_delete'] for value in values)
    stranger = APIClient(); stranger.force_authenticate(user=Principal('stranger', frozenset(), frozenset({team})))
    for value in values:
        assert stranger.delete('/api/availability-notes/'+str(value['id'])).status_code == 403
        assert manager.delete('/api/availability-notes/'+str(value['id'])).status_code == 204
    assert not manager.get('/api/availability-notes', {'team_id': team, 'kind': 'all'}).json()['items']
    deleted = manager.get('/api/availability-notes', {'team_id': team, 'kind': 'all', 'include_deleted': 'true'}).json()['items']
    assert len(deleted) == 2 and all(value['deleted_at'] and not value['can_delete'] for value in deleted)
    other = 'db' if team != 'db' else 'infra'
    manager.force_authenticate(user=Principal('foreign', frozenset(), frozenset({other}), email=team_admin.email))
    assert manager.delete('/api/availability-notes/'+str(created.json()['id'])).status_code == 403


def test_request_validation_shift_conflicts_and_off_limit_remain_separate(admin):
    name = roster('monitoring')['cbs_m'][0]
    assert admin.post('/api/availability-notes', request_body('monitoring', name, shift='morning'), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body('monitoring', name, kind='unavailable', shift='night'), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body('monitoring', name, kind='unavailable'), format='json').status_code == 409
    for day in (20, 21, 22):
        assert admin.post('/api/availability-notes', request_body('monitoring', name, day, 'unavailable'), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body('monitoring', name, 23, 'unavailable'), format='json').status_code == 422
    for day in range(24, 27):
        assert admin.post('/api/availability-notes', request_body('monitoring', name, day), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body('monitoring', name, 27), format='json').status_code == 422
    invalid = request_body('monitoring', name, 29, 'unavailable'); invalid['description'] = ''
    assert admin.post('/api/availability-notes', invalid, format='json').status_code == 422
    assert admin.post('/api/availability-notes', {**invalid, 'kind': 'unknown'}, format='json').status_code == 422
    assert admin.post('/api/availability-notes', {**request_body('monitoring', name), 'month': 6}, format='json').status_code == 422


@pytest.mark.parametrize('team', list(TEAM_CATALOG))
@pytest.mark.parametrize('kind', ['unavailable', 'preferred'])
@pytest.mark.parametrize('role', ['member', 'team_admin', 'system_admin'])
def test_four_day_limit_applies_to_every_team_kind_and_role(admin, team, kind, role):
    roster(team)
    member = TeamMember.objects.filter(team_id=team).exclude(role='planners').first()
    member.email = 'member@example.test'
    member.is_admin = role == 'team_admin'
    member.save()
    name = member_name(member)
    client = admin if role == 'system_admin' else APIClient()
    if client is not admin:
        client.force_authenticate(user=Principal('member', frozenset(), frozenset({team}), email=member.email))
    ids = []
    for day in (18, 19, 20, 21):
        response = client.post('/api/availability-notes', request_body(team, name, day, kind), format='json')
        assert response.status_code == 201, response.content
        ids.append(response.json()['id'])
    assert client.get('/api/availability-notes', {'team_id': team}).json()['limit_per_kind'] == 4
    blocked = client.post('/api/availability-notes', request_body(team, name, 22, kind), format='json')
    assert blocked.status_code == 422 and '۴ روز' in blocked.json()['detail']
    assert AvailabilityNote.objects.filter(team_id=team, member_name=name, kind=kind).count() == 4
    other_kind = 'preferred' if kind == 'unavailable' else 'unavailable'
    assert client.post('/api/availability-notes', request_body(team, name, 23, other_kind), format='json').status_code == 201
    other_name = next(name2 for names in configured_assignment_users(team).values() for name2 in names if name2 != name)
    assert admin.post('/api/availability-notes', request_body(team, other_name, 22, kind), format='json').status_code == 201
    assert admin.delete(f'/api/availability-notes/{ids[0]}').status_code == 204
    assert client.post('/api/availability-notes', request_body(team, name, 22, kind), format='json').status_code == 201


@pytest.mark.parametrize('year,month,next_year,next_month', [(1498, 7, 1498, 8), (1498, 12, 1499, 1)])
@pytest.mark.parametrize('kind', ['unavailable', 'preferred'])
def test_quota_covers_the_whole_planning_period_and_resets_on_the_16th(admin, monkeypatch, year, month, next_year, next_month, kind):
    monkeypatch.setattr('app.services.availability_today', lambda: (1498, 1, 1))
    name = roster('cbs')['l1'][0]
    def add(y, m, d):
        return admin.post('/api/availability-notes', {**request_body('cbs', name, d, kind), 'year': y, 'month': m}, format='json')
    for day in (10, 11, 12, 15):
        assert add(year, month, day).status_code == 201
    for y, m, d in ((year, month, 16), (year, month, 28), (next_year, next_month, 1), (next_year, next_month, 15)):
        assert add(y, m, d).status_code == 201
    # Earlier days in the same planning period still consume the allowance.
    monkeypatch.setattr('app.services.availability_today', lambda: (next_year, next_month, 10))
    assert add(next_year, next_month, 14).status_code == 422
    assert add(next_year, next_month, 16).status_code == 201


@pytest.mark.parametrize('kind', ['unavailable', 'preferred'])
def test_existing_excess_requests_and_name_aliases_do_not_bypass_quota(admin, kind):
    roster('monitoring')
    member = TeamMember.objects.filter(team_id='monitoring').first()
    member.first_name = 'کاربر'; member.last_name = 'آزمایشی'; member.save()
    notes = [AvailabilityNote.objects.create(team_id='monitoring', member_name='كاربر آزمايشي', year=1499, month=7, day=day, kind=kind) for day in range(18, 23)]
    body = request_body('monitoring', 'کاربر آزمایشی', 24, kind)
    assert admin.post('/api/availability-notes', body, format='json').status_code == 422
    assert AvailabilityNote.objects.filter(kind=kind, deleted_at__isnull=True).count() == 5
    for note in notes[:2]:
        assert admin.delete(f'/api/availability-notes/{note.pk}').status_code == 204
    assert admin.post('/api/availability-notes', body, format='json').status_code == 201


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize('kind', ['unavailable', 'preferred'])
def test_concurrent_requests_cannot_exceed_quota(admin, kind):
    if connection.vendor != 'postgresql':
        pytest.skip('PostgreSQL transaction locking')
    name = roster('cbs')['l1'][0]
    def submit(day):
        close_old_connections()
        try:
            client = APIClient()
            client.force_authenticate(user=Principal('system', frozenset(), frozenset(), is_admin=True))
            return client.post('/api/availability-notes', request_body('cbs', name, day, kind), format='json').status_code
        finally:
            connections.close_all()
    with ThreadPoolExecutor(max_workers=6) as pool:
        statuses = list(pool.map(submit, range(18, 24)))
    assert Counter(statuses) == {201: 4, 422: 2}
    assert AvailabilityNote.objects.filter(team_id='cbs', member_name=name, kind=kind, deleted_at__isnull=True).count() == 4


def test_request_changes_invalidate_only_explanations_preserving_saved_plan(admin):
    users = roster('cbs'); first, second = users['l1'][:2]
    assert admin.post('/api/availability-notes', request_body('cbs', first), format='json').status_code == 201
    payload = {'team_id': 'cbs', 'year': 1499, 'month': 7, 'day': 16, 'count': 8, 'users': users, 'holidays': []}
    payload['holidays'] = admin.get('/api/calendar', payload).json()['holidays']
    suggested = admin.post('/api/schedules/suggest', payload, format='json')
    assert suggested.status_code == 200, suggested.content
    plan = {**payload, **suggested.json()}
    assert plan['assignments']['l1'][2] == first
    saved = admin.put('/api/teams/cbs/draft', plan, format='json')
    assert saved.status_code == 200 and saved.json()['notes'] == plan['notes']
    assert admin.post('/api/availability-notes', request_body('cbs', second, 19), format='json').status_code == 201
    loaded = admin.get('/api/teams/cbs/draft', payload).json()
    assert loaded['notes'] == [] and loaded['assignments'] == plan['assignments']
    stale = admin.put('/api/teams/cbs/draft', plan, format='json')
    assert stale.status_code == 200 and stale.json()['notes'] == []
    assert ScheduleDraft.objects.get(team_id='cbs').assignments == plan['assignments']


@pytest.mark.parametrize('team', list(TEAM_CATALOG))
def test_preferred_day_reaches_each_team_scheduler_without_becoming_unavailability(admin, team):
    users = roster(team)
    role = 'cbs_m' if team == 'monitoring' else 'l1'
    first, second = users[role][:2]
    shift = 'morning' if team == 'monitoring' else 'all'
    assert admin.post('/api/availability-notes', request_body(team, first, shift=shift), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body(team, second, kind='unavailable'), format='json').status_code == 201
    response = admin.post('/api/schedules/suggest', {'team_id': team, 'year': 1499, 'month': 7, 'day': 16,
        'count': 10, 'users': users, 'holidays': []}, format='json')
    assert response.status_code == 200, response.content
    result = response.json()
    assert result['assignments'][role][2] == first
    assert second not in {values[2] for values in result['assignments'].values()}
    assert any('1 از 1' in note for note in result['notes'])


def test_general_preference_solver_preserves_blocks_quotas_and_serves_people():
    dates = [f'1499/07/{day:02d}' for day in range(16, 24)]
    users = {'l1': ['A', 'B', 'C']}
    result, _ = build_suggestion(users, dates, set(), [], [], preferred={'A': set(dates), 'B': {dates[3]}, 'C': {dates[6]}})
    sequence = result['l1']
    assert sequence[3] == 'B' and sequence[6] == 'C'
    counts = Counter(sequence); assert max(counts.values())-min(counts.values()) <= 1
    for name in users['l1']:
        indexes = [i for i, value in enumerate(sequence) if value == name]
        assert indexes == list(range(min(indexes), max(indexes)+1))
    result, _ = build_suggestion(users, dates, set(), [], [], {'A': {dates[0]}}, preferred={'A': {dates[0]}})
    assert result['l1'][0] != 'A'


def test_monitoring_any_shift_preference_can_coexist_with_one_blocked_shift(admin):
    users = roster('monitoring'); name = users['cbs_m'][0]
    assert admin.post('/api/availability-notes', request_body('monitoring', name, shift='all'), format='json').status_code == 201
    assert admin.post('/api/availability-notes', request_body('monitoring', name, kind='unavailable', shift='night'), format='json').status_code == 201
    response = admin.post('/api/schedules/suggest', {'team_id': 'monitoring', 'year': 1499, 'month': 7,
        'day': 16, 'count': 8, 'users': users, 'holidays': []}, format='json')
    assert response.status_code == 200, response.content
    assert response.json()['assignments']['cbs_m'][2] == name
    assert response.json()['assignments']['cbs_n'][2] != name


def test_db_preferences_keep_weekly_rotations_and_balanced_extra_days():
    dates = [f'1499/07/{day:02d}' for day in range(1, 16)]
    users = {'l1': ['A', 'B', 'C'], 'l2': ['D', 'E', 'F']}
    result, _ = build_db_suggestion(users, dates, set(), [], [], preferred={'A': {dates[2]}, 'B': {dates[4]}, 'D': {dates[8]}})
    assert result['l1'][2] == 'A' and result['l1'][4] == 'B' and result['l2'][8] == 'D'
    assert Counter(result['l1']) == {name: 5 for name in users['l1']}
    assert sorted(Counter(result['l2']).values()) == [1, 7, 7]
    for start in (0, 7):
        assert len(set(result['l2'][start:start+7])) == 1


def test_monitoring_preferences_never_override_rest_or_create_extra_shifts():
    from app.teams import team_users
    users = team_users('monitoring'); names = users['cbs_m']
    dates = [f'1499/07/{day:02d}' for day in range(16, 24)]
    context = {'previous_nights': {names[0]}, 'next_workers': set(), 'unavailable': {},
               'preferred': {name: [(dates[0], ('morning',))] for name in names}}
    result, notes = build_monitoring_suggestion(users, dates, set(), [], [], context=context)
    assert result['cbs_m'][0] in names[1:] and names[0] not in {result['cbs_m'][0], result['cbs_n'][0]}
    counts = [result['cbs_m'].count(name)+result['cbs_n'].count(name) for name in names]
    assert max(counts)-min(counts) <= 1 and any('1 از 4' in note for note in notes)
    for day in range(7):
        night = {values[day] for role, values in result.items() if MONITORING_SLOTS[role]['shift'] == 'night'}
        following = {values[day+1] for values in result.values()}
        assert not night & following


def test_database_default_supports_previous_note_writers(admin):
    historical = MigrationExecutor(connection).loader.project_state([('app', '0013_monitoring_planning_rules')]).apps
    old = historical.get_model('app', 'AvailabilityNote').objects.create(team_id='cbs', member_name='Old writer', year=1499, month=7, day=18)
    assert AvailabilityNote.objects.get(pk=old.pk).kind == 'unavailable'
