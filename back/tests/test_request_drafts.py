import json
from copy import deepcopy

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import DataRevision, OncallRequest, RequestAssignment, RequestEvent, ScheduleDraft, TeamMember
from app.services import build_schedule_workbook
from app.teams import TEAM_CATALOG, team_users
from app.workbook import make_period


pytestmark = pytest.mark.django_db


@pytest.fixture
def admin():
    client = APIClient()
    client.force_authenticate(user=Principal('team-planner', frozenset(), frozenset(), is_admin=True, name='Planner'))
    return client


def plan(client, team):
    body = {'team_id': team, 'year': 1499, 'month': 7, 'day': 16, 'count': 8,
            'holidays': [], 'users': team_users(team)}
    body['holidays'] = client.get('/api/calendar', body).json()['holidays']
    result = client.post('/api/schedules/suggest', body, format='json')
    assert result.status_code == 200, result.content
    return {**body, **result.json()}


@pytest.mark.parametrize('team', list(TEAM_CATALOG))
def test_every_submission_saves_latest_plan_and_preserves_previous_request_versions(admin, team):
    body = plan(admin, team)
    original = deepcopy(body['assignments'])
    first = admin.post('/api/requests', body, format='json')
    assert first.status_code == 201, first.content
    assert first.json()['draft']['assignments'] == original
    loaded = admin.get(f'/api/teams/{team}/draft', body).json()
    assert loaded['assignments'] == original and loaded['notes'] == body['notes']
    assert loaded['updated_at'] == first.json()['draft']['updated_at']
    draft_version = DataRevision.objects.get(key=f'draft:{team}').version
    request_version = DataRevision.objects.get(key=f'requests:{team}').version
    if team == 'monitoring':
        values = body['assignments']
        values['cm_m1'][0], values['cbs_m'][0] = values['cbs_m'][0], values['cm_m1'][0]
    else:
        body['assignments']['l1'] = body['assignments']['l1'][::-1]
    body['notes'] = []
    assert body['assignments'] != original
    second = admin.post('/api/requests', body, format='json')
    assert second.status_code == 201, second.content
    assert second.json()['revision'] == 2
    assert ScheduleDraft.objects.filter(team_id=team).count() == 1
    latest = ScheduleDraft.objects.get(team_id=team)
    assert latest.assignments == body['assignments'] and latest.updated_by_subject == 'team-planner'
    assert admin.get(f'/api/teams/{team}/draft', body).json()['assignments'] == body['assignments']
    earlier = OncallRequest.objects.get(pk=first.json()['id'])
    for role, names in original.items():
        assert list(earlier.assignments.filter(role=role).values_list('person_name', flat=True)) == names
    assert DataRevision.objects.get(key=f'draft:{team}').version == draft_version + 1
    assert DataRevision.objects.get(key=f'requests:{team}').version == request_version + 1


@pytest.mark.parametrize('team', ['cbs', 'db', 'monitoring'])
def test_excel_submission_also_updates_the_shared_plan(admin, team):
    body = plan(admin, team)
    content = build_schedule_workbook(team, make_period(1499, 7, 16, 8), body['assignments'])
    upload = SimpleUploadedFile('plan.xlsx', content)
    response = admin.post('/api/requests/upload', {**{key: body[key] for key in ('team_id', 'year', 'month', 'day', 'count')},
        'workbook': upload, 'monitoring_options': json.dumps(body.get('monitoring_options', {}))}, format='multipart')
    assert response.status_code == 201, response.content
    assert response.json()['draft']['assignments'] == body['assignments']
    assert ScheduleDraft.objects.get(team_id=team).assignments == body['assignments']
    assert bytes(OncallRequest.objects.get(pk=response.json()['id']).workbook_bytes) == content


def test_failed_draft_save_rolls_back_the_request_and_events(admin, monkeypatch):
    body = plan(admin, 'cbs')
    versions = dict(DataRevision.objects.values_list('key', 'version'))
    def fail(*args, **kwargs):
        raise IntegrityError('Draft storage failed')
    monkeypatch.setattr(ScheduleDraft.objects, 'update_or_create', fail)
    with pytest.raises(IntegrityError, match='Draft storage failed'):
        admin.post('/api/requests', body, format='json')
    for model in (OncallRequest, RequestAssignment, RequestEvent, ScheduleDraft):
        assert not model.objects.exists()
    assert dict(DataRevision.objects.values_list('key', 'version')) == versions


def test_invalid_or_unauthorized_submission_never_overwrites_saved_plan(admin):
    body = plan(admin, 'cbs')
    assert admin.post('/api/requests', body, format='json').status_code == 201
    saved = deepcopy(ScheduleDraft.objects.get(team_id='cbs').assignments)
    body['assignments']['l1'][0] = 'Unknown person'
    assert admin.post('/api/requests', body, format='json').status_code == 422
    admin.force_authenticate(user=Principal('member', frozenset(), frozenset({'cbs'})))
    assert admin.post('/api/requests', body, format='json').status_code == 403
    assert ScheduleDraft.objects.get(team_id='cbs').assignments == saved
    assert OncallRequest.objects.count() == 1


def test_submission_clears_explanations_from_an_old_day_request_context(admin):
    body = plan(admin, 'cbs')
    name = body['users']['l1'][0]
    assert admin.post('/api/availability-notes', {'team_id':'cbs','member_name':name,'year':1499,
        'month':7,'day':18,'kind':'preferred'}, format='json').status_code == 201
    response = admin.post('/api/requests', body, format='json')
    assert response.status_code == 201, response.content
    assert response.json()['draft']['notes'] == []
    assert ScheduleDraft.objects.get(team_id='cbs').assignments == body['assignments']


def test_email_matched_team_admin_saves_only_their_own_team_on_submit(admin):
    body = plan(admin, 'cbs')
    for index, name in enumerate(body['users']['l1']):
        first, _, last = name.partition(' ')
        TeamMember.objects.create(team_id='cbs', role='l1', first_name=first, last_name=last,
            email='planner@example.test' if index == 0 else '', is_admin=index == 0)
    admin.force_authenticate(user=Principal('member-planner', frozenset({'G-CBS-IMS'}), frozenset({'cbs'}), email='planner@example.test'))
    response = admin.post('/api/requests', body, format='json')
    assert response.status_code == 201, response.content
    assert ScheduleDraft.objects.get(team_id='cbs').updated_by_subject == 'member-planner'
    assert admin.post('/api/requests', {**body, 'team_id':'db'}, format='json').status_code == 403
    assert not ScheduleDraft.objects.filter(team_id='db').exists()
