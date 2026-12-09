from types import SimpleNamespace
from unittest.mock import patch

import psycopg
import pytest
from rest_framework.test import APIClient

from app.auth import Principal
from app.notif.worker import next_check, sending_enabled


def client(admin=False):
    api = APIClient()
    api.force_authenticate(user=Principal('team-admin', frozenset(), frozenset({'db'}),
        is_admin=admin, email='admin@example.test'))
    return api


@pytest.mark.parametrize('path,method', [('/api/notif', 'get'), ('/api/notif/test', 'post')])
def test_anonymous_and_team_admin_cannot_read_or_send(path, method):
    with patch('app.notif.views.connect') as database, patch('app.notif.views.send_test') as send:
        assert getattr(APIClient(), method)(path).status_code == 401
        response = getattr(client(), method)(path, {'email': 'x@test.example', 'is_admin': True}, format='json')
        assert response.status_code == 403
        database.assert_not_called()
        send.assert_not_called()


def test_sysadmin_uses_existing_principal_without_dashboard_credentials(monkeypatch):
    monkeypatch.delenv('DASHBOARD_PASSWORD', raising=False)
    with patch('app.notif.views.connect'), patch('app.notif.views.Store'), patch('app.notif.views.dashboard_data', return_value={'people': [], 'run': None, 'total': 0, 'sent': 0, 'failed': 0}):
        response = client(True).get('/api/notif')
    assert response.status_code == 200
    assert response.json()['people'] == []
    assert response['Cache-Control'] == 'no-store, private'
    with patch('app.notif.views.send_test', return_value={'ok': True, 'message': 'sent'}) as send:
        response = client(True).post('/api/notif/test', {'email': ' USER@EXAMPLE.TEST '}, format='json')
    assert response.status_code == 200
    send.assert_called_once_with('user@example.test')


def test_validation_and_database_failure_are_safe():
    assert client(True).get('/api/notif?team=unknown').status_code == 400
    assert client(True).post('/api/notif/test', {'email': []}, format='json').status_code == 400
    with patch('app.notif.views.connect', side_effect=psycopg.OperationalError('private-dsn')):
        response = client(True).get('/api/notif')
    assert response.status_code == 503
    assert 'private-dsn' not in response.content.decode()
    with patch('app.notif.views.send_test', return_value={'ok': False, 'message': 'failed'}):
        assert client(True).post('/api/notif/test', {'email': 'user@example.test'}, format='json').status_code == 502


def test_connect_uses_effective_django_database_including_test_database():
    from app.notif.storage import connect
    database = {'ENGINE': 'django.db.backends.postgresql', 'NAME': 'test_oncall', 'HOST': 'localhost', 'PORT': 5432}
    with patch('app.notif.storage.planner_connection', SimpleNamespace(settings_dict=database)), patch('app.notif.storage.psycopg.connect') as pg:
        connect()
        assert pg.call_args.kwargs['dbname'] == 'test_oncall'


def test_quarter_hour_checks_and_explicit_sending_flag(monkeypatch):
    assert next_check(900) == 1800
    assert next_check(899.99) == 900
    monkeypatch.delenv('REMINDERS_ENABLED', raising=False)
    assert not sending_enabled()
    monkeypatch.setenv('REMINDERS_ENABLED', 'true')
    assert sending_enabled()
