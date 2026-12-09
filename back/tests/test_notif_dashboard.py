from rest_framework.test import APIClient

from app.auth import Principal
from app.notif.dashboard import dashboard_data
from test_notif_delivery import PostgresCase


class DashboardTests(PostgresCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(user=Principal('sysadmin', frozenset(), frozenset(), is_admin=True))
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','l2','علی','رضایی','user@example.test')")
        self.connection.execute("INSERT INTO public.team_members VALUES ('infra','l1','سارا','احمدی','other@example.test')")

    def send(self, email='user@example.test'):
        return self.client.post('/api/notif/test', {'email': email}, format='json')

    def test_filter_roster_deduplication_and_planners(self):
        self.store.initialize()
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','admin','علی','رضایی','USER@example.test')")
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','planners','مریم','محمدی','planner@example.test')")
        data = dashboard_data(self.store, 'db')
        self.assertEqual(data['total'], 2)
        self.assertEqual(sum(p['planner_only'] for p in data['people']), 1)
        self.assertEqual(len(self.client.get('/api/notif?team=infra').json()['people']), 1)
        self.connection.execute("DELETE FROM public.team_members WHERE team_id='infra'")
        self.assertEqual(self.client.get('/api/notif?team=infra').json()['people'], [])

    def test_success_and_failure_have_http_codes_without_changing_real_reminders(self):
        before = self.store.snapshot()
        self.assertEqual(self.send().status_code, 200)
        row = self.client.get('/api/notif?team=db').json()['people'][0]['latest']
        self.assertEqual((row['kind'], row['status'], row['http_status']), ('test', 'sent', 201))
        self.assertIsNone(self.store.get('user@example.test', self.start))
        self.assertEqual(before, self.store.snapshot())
        self.assertEqual(self.run_delivery()['sent'], 1)
        self.assertEqual(self.run_delivery()['skipped'], 1)
        self.server.state['missing'].add('other@example.test')
        self.assertEqual(self.send('other@example.test').status_code, 502)
        row = self.client.get('/api/notif?team=infra').json()['people'][0]['latest']
        self.assertEqual((row['status'], row['http_status']), ('failed', 404))

    def test_unknown_recipient_and_double_click(self):
        self.assertEqual(self.send('unknown@example.test').status_code, 400)
        self.assertEqual(self.send().status_code, 200)
        self.assertEqual(self.send().status_code, 429)
        self.assertEqual(len(self.server.state['posts']), 1)

    def test_existing_delivery_ledger_survives_move_and_version_logs_are_kept(self):
        self.run_delivery()
        self.connection.execute('DROP TABLE oncall_notifier.attempts, oncall_notifier.runs')
        self.assertEqual(self.client.get('/api/notif').status_code, 200)
        self.assertEqual(self.run_delivery()['skipped'], 1)
        attempt = self.store.start_attempt('user@example.test', 'update', self.start, 3)
        self.store.finish_attempt(attempt, 'sent', 201)
        row = self.client.get('/api/notif?team=db').json()['people'][0]['latest']
        self.assertEqual((row['kind'], row['history_revision']), ('update', 3))
