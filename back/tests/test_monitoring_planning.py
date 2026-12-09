import json
from datetime import timedelta
from io import BytesIO

import jdatetime
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from app.auth import Principal
from app.models import Assignment, AvailabilityNote, OncallRequest, Schedule, ScheduleDraft
from app.monitoring import options_for, planning_context, validate_plan
from app.services import build_schedule_workbook
from app.teams import MONITORING_SLOTS, team_users
from app.workbook import make_period

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr('app.services.availability_today', lambda: (1405, 7, 10))
    result = APIClient()
    result.force_authenticate(user=Principal('system',frozenset(),frozenset(),is_admin=True))
    return result


def payload(count=8, options=None):
    return {'team_id':'monitoring','year':1405,'month':7,'day':16,'count':count,
            'users':team_users('monitoring'),'holidays':[], 'monitoring_options':options or {}}


def suggest(client, body):
    response=client.post('/api/schedules/suggest',body,format='json')
    assert response.status_code == 200,response.json()
    return response.json()


def dates(body):
    return [day.jalali for day in make_period(body['year'],body['month'],body['day'],body['count']).days]


def shift_people(assignments, day, shift):
    return {values[day] for role,values in assignments.items() if MONITORING_SLOTS[role]['shift']==shift}


def test_full_day_rest_after_night_and_shift_unavailability(client):
    body=payload(10)
    name=body['users']['cm_m1'][0]
    AvailabilityNote.objects.create(team_id='monitoring',member_name=name,year=1405,month=7,day=22,shift='morning')
    result=suggest(client,body)
    values=result['assignments']
    for day in range(9):
        assert not shift_people(values,day,'night') & (shift_people(values,day+1,'morning')|shift_people(values,day+1,'night'))
    assert name not in shift_people(values,6,'morning')
    validate_plan(values,dates(body),options_for(body,dates(body),body['users']),planning_context(dates(body)))


@pytest.mark.parametrize('scope',['','1405/07/18'])
def test_together_rules_link_across_groups_or_on_one_day(client,scope):
    body=payload()
    first,second=body['users']['cm_m1'][0],body['users']['internal_m'][0]
    body['monitoring_options']={'use_history':False,'pairs':[{'kind':'together','first':first,'second':second,'date':scope}]}
    result=suggest(client,body)
    selected=range(8) if not scope else [2]
    for day in selected:
        for shift in ('morning','night'):
            people=shift_people(result['assignments'],day,shift)
            assert (first in people)==(second in people)
    assert any(first in shift_people(result['assignments'],day,shift) for day in selected for shift in ('morning','night'))


def test_apart_rules_and_contradictions_are_enforced(client):
    body=payload()
    first,second=body['users']['cm_m1'][:2]
    rule={'kind':'apart','first':first,'second':second,'date':''}
    body['monitoring_options']={'pairs':[rule]}
    result=suggest(client,body)
    for day in range(8):
        for shift in ('morning','night'):
            assert not {first,second} <= shift_people(result['assignments'],day,shift)
    for bad in ([rule,{**rule,'kind':'together','date':'1405/07/18'}], [{**rule,'second':first}], [{**rule,'date':'1405/08/25'}]):
        body['monitoring_options']={'pairs':bad}
        assert client.post('/api/schedules/suggest',body,format='json').status_code==422


def test_history_off_skips_fairness_history_but_keeps_boundary_rest(client,monkeypatch):
    body=payload()
    name=body['users']['cbs_m'][0]
    previous=Schedule.objects.create(team_id='monitoring',year=1405,month=7,day=15,count=1,title='previous')
    Assignment.objects.create(schedule=previous,role='cbs_n',position=0,jalali_date='1405/07/15',person_name=name)
    monkeypatch.setattr('app.services.history_context',lambda *_:pytest.fail('history toggle must skip fairness history query'))
    body['monitoring_options']={'use_history':False}
    result=suggest(client,body)
    assert name not in shift_people(result['assignments'],0,'morning')|shift_people(result['assignments'],0,'night')
    assert any('سابقه خاموش' in note for note in result['notes'])


def test_options_persist_on_draft_and_request_and_manual_night_conflicts_fail(client):
    body=payload()
    body['monitoring_options']={'use_history':False,'pairs':[]}
    body['assignments']=suggest(client,body)['assignments']
    response=client.put('/api/teams/monitoring/draft',body,format='json')
    assert response.status_code==200,response.json()
    assert client.get('/api/teams/monitoring/draft',{key:body[key] for key in ('year','month','day','count')}).json()['monitoring_options']==body['monitoring_options']
    created=client.post('/api/requests',body,format='json')
    assert created.status_code==201,created.json()
    assert OncallRequest.objects.get(pk=created.json()['id']).monitoring_options==body['monitoring_options']
    body['assignments']['cbs_m'][1]=body['assignments']['cbs_n'][0]
    for path in ('/api/teams/monitoring/draft','/api/requests'):
        response=client.put(path,body,format='json') if path.endswith('draft') else client.post(path,body,format='json')
        assert response.status_code==422,response.content
        assert 'استراحت' in response.json()['detail']
    exported=client.post('/api/export',{'schedule':json.dumps(body)})
    assert exported.status_code==422 and 'استراحت' in exported.json()['detail']
    period=make_period(body['year'],body['month'],body['day'],body['count'])
    content=build_schedule_workbook('monitoring',period,body['assignments'])
    uploaded=client.post('/api/requests/upload',{**{key:body[key] for key in ('team_id','year','month','day','count')},'workbook':SimpleUploadedFile('plan.xlsx',content),'monitoring_options':json.dumps(body['monitoring_options'])},format='multipart')
    assert uploaded.status_code==422 and 'استراحت' in uploaded.json()['detail']


def test_shift_notes_overlap_rules_four_day_limit_and_legacy_default(client):
    name=team_users('monitoring')['cbs_m'][0]
    def add(day,shift=None):
        body={'team_id':'monitoring','member_name':name,'year':1405,'month':7,'day':day,'description':'test'}
        if shift:body['shift']=shift
        return client.post('/api/availability-notes',body,format='json')
    first=add(21,'morning'); assert first.status_code==201
    assert first.json()['shift']=='morning'
    assert add(21,'night').status_code==201
    assert add(21,'morning').status_code==409 and add(21,'all').status_code==409
    assert add(22).json()['shift']=='all'
    assert add(23,'night').status_code==201
    assert add(23,'morning').status_code==201
    assert add(24,'morning').status_code==201
    assert add(25,'morning').status_code==422
    assert client.delete('/api/availability-notes/'+str(first.json()['id'])).status_code==204
    assert add(21,'morning').status_code==201


def test_shift_specific_unavailability_does_not_block_other_shift(client):
    body=payload(1)
    name=body['users']['cm_m1'][0]
    AvailabilityNote.objects.create(team_id='monitoring',member_name=name,year=1405,month=7,day=16,shift='morning')
    dates_=dates(body); context=planning_context(dates_)
    assert context['unavailable'][name]=={('1405/07/16','morning')}
    validate_plan({'cm_n1':[name]},dates_,{'pairs':[]},context)
    with pytest.raises(Exception,match='عدم آنکالی'):
        validate_plan({'cm_m1':[name]},dates_,{'pairs':[]},context)
