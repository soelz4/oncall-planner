from contextlib import redirect_stdout
from dataclasses import replace
from datetime import datetime, time, timedelta
from io import StringIO
import json
import unittest
from unittest.mock import patch

import jdatetime
import psycopg

from app.notif.service import cover_due_reminders, deliver, main
from app.notif.planning import TEHRAN, Duty, Reminder, history_updates, persian_date
from app.notif.storage import Store
from test_notif_delivery import PostgresCase
from test_notif_planning import TODAY, member, rows


def history(revision=2, identity=2):
    return {'id': identity, 'revision': revision, 'year': 1405, 'month': 8, 'day': 16,
            'count': 30, 'period_year': 1405, 'period_month': 9, 'teams': ['db', 'infra', 'monitoring']}


def dated(team, role, dates, name='علی رضایی'):
    return [{**row, 'period_year': 1405, 'period_month': 9} for row in rows(team, role, dates, name)]


class VersionPlanningTests(unittest.TestCase):
    now = datetime.combine(TODAY + timedelta(days=8), time(9), TEHRAN)

    def test_every_working_member_of_included_teams_gets_an_update_even_without_changes(self):
        members = [member('db'), member('infra', 'سارا احمدی', 'other@example.test'),
                   member('db', 'Planner', 'planner@example.test', role='planners')]
        source = dated('db', 'l2', [self.now.date() + timedelta(days=3)])
        for revision in (2, 3, 4):
            updates, errors = history_updates(source, members, [history(revision, revision)], self.now)
            self.assertEqual(errors, [])
            self.assertEqual({update.email for update in updates}, {'user@example.test', 'other@example.test'})
            self.assertIn('آنکالی دیگری', next(u for u in updates if u.email == 'other@example.test').message())

    def test_remaining_dates_preserve_gaps_and_do_not_include_past_dates(self):
        today = self.now.date()
        values = [today - timedelta(days=1), today, today + timedelta(days=1), today + timedelta(days=4)]
        updates, errors = history_updates(dated('db', 'l1', values), [member('db')], [history()], self.now)
        self.assertEqual(errors, [])
        self.assertEqual(updates[0].dates, tuple(values[1:]))
        text = updates[0].message()
        self.assertIn('نسخهٔ ۲', text)
        self.assertIn(f'از {persian_date(today)} تا {persian_date(today + timedelta(days=1))}', text)
        self.assertIn(persian_date(values[-1]), text)
        self.assertNotIn(persian_date(values[0]), text)

    def test_first_version_and_expired_period_do_not_broadcast(self):
        expired = {**history(), 'year': 1404}
        for value in (history(1), expired):
            self.assertEqual(history_updates([], [member('db')], [value], self.now), ([], []))

    def test_monitoring_seats_shifts_and_multiple_teams_merge_by_email_and_date(self):
        day = self.now.date()
        source = dated('monitoring', 'cm_m1', [day]) + dated('monitoring', 'cbs_n', [day])
        source += dated('db', 'l2', [day + timedelta(days=2)])
        updates, errors = history_updates(source, [member('monitoring'), member('db')], [history()], self.now)
        self.assertEqual(errors, [])
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0].dates, (day, day + timedelta(days=2)))
        self.assertNotIn('شیفت', updates[0].message())

    def test_version_identity_changes_even_when_dates_and_recipient_do_not(self):
        updates, _ = history_updates([], [member('db')], [history()], self.now)
        original = updates[0]
        self.assertNotEqual(original.delivery_id, replace(original, history_id=3, revision=3).delivery_id)
        self.assertEqual(original.delivery_id, replace(original, dates=(TODAY,)).delivery_id)

    def test_missing_ambiguous_or_unsupported_assignments_are_not_guessed(self):
        members = [member('db'), member('db', email='other@example.test')]
        updates, errors = history_updates(dated('db', 'l1', [self.now.date()]), members, [history()], self.now)
        self.assertEqual(updates, [])
        self.assertTrue(errors)
        updates, errors = history_updates(dated('db', 'invalid', [self.now.date()]), [member('db')], [history()], self.now)
        self.assertEqual(updates, [])
        self.assertTrue(errors)


class VersionDeliveryTests(PostgresCase):
    def seed(self, *, due=False):
        first = jdatetime.date.fromgregorian(date=self.start - timedelta(days=5))
        last = first + timedelta(days=19)
        self.period = (last.year, last.month)
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','l2','علی','رضایی','user@example.test'),('infra','l1','سارا','احمدی','other@example.test')")
        for team, role, name, delta in [('db', 'l2', 'علی رضایی', 0 if due else 5), ('infra', 'l1', 'سارا احمدی', 8)]:
            schedule = self.connection.execute('''INSERT INTO public.schedules(team_id,period_year,period_month,revision,status)
                VALUES (%s,%s,%s,1,'submitted') RETURNING id''', (team, *self.period)).fetchone()['id']
            day = jdatetime.date.fromgregorian(date=self.start + timedelta(days=delta)).strftime('%Y/%m/%d')
            self.connection.execute('INSERT INTO public.assignments VALUES (%s,%s,%s,%s)', (schedule, role, day, name))
        self.history_date = first
        return self.register(2)

    def register(self, revision):
        first = self.history_date
        return self.connection.execute('''INSERT INTO public.final_exports
            (period_year,period_month,revision,year,month,day,count) VALUES (%s,%s,%s,%s,%s,%s,20) RETURNING id''',
            (*self.period, revision, first.year, first.month, first.day)).fetchone()['id']

    def run_main(self):
        with redirect_stdout(StringIO()) as output:
            code = main(['--send'])
        summaries = [json.loads(line) for line in output.getvalue().splitlines() if '"event": "summary"' in line]
        return code, summaries[-1] if summaries else {}

    def updates(self):
        assignments, members, histories = self.store.snapshot(include_histories=True)
        return history_updates(assignments, members, histories, datetime.now(TEHRAN))[0]

    def test_versions_two_three_four_resend_to_everyone_including_unchanged_team(self):
        self.seed()
        for version in (2, 3, 4):
            if version > 2:
                self.register(version)
            before = self.store.snapshot(include_histories=True)
            code, summary = self.run_main()
            self.assertEqual((code, summary['updates']['sent']), (0, 2))
            self.assertEqual(self.run_main()[1]['updates']['skipped'], 2)
            self.assertEqual(self.store.snapshot(include_histories=True), before)
        self.assertEqual(len(self.server.state['posts']), 6)
        self.assertEqual(self.connection.execute('SELECT count(*) n FROM oncall_notifier.deliveries WHERE history_id > 0').fetchone()['n'], 6)
        self.assertEqual({row['history_revision'] for row in self.connection.execute('SELECT * FROM oncall_notifier.attempts')}, {2, 3, 4})

    def test_lost_response_recovers_only_that_version_and_never_repeats_successful_users(self):
        self.seed()
        self.server.state['fail_once'] = 'after'
        code, summary = self.run_main()
        self.assertEqual((code, summary['updates']['failed']), (1, 1))
        self.assertEqual(len(self.server.state['posts']), 2)
        code, summary = self.run_main()
        self.assertEqual((code, summary['updates']['recovered'], summary['updates']['skipped']), (0, 1, 1))
        self.assertEqual(len(self.server.state['posts']), 2)
        self.register(3)
        self.assertEqual(self.run_main()[1]['updates']['sent'], 2)
        self.assertEqual(len(self.server.state['posts']), 4)

    def test_failed_account_retries_without_repeating_the_other_account(self):
        self.seed()
        self.server.state['missing'].add('other@example.test')
        self.assertEqual(self.run_main()[0], 1)
        self.server.state['missing'].clear()
        code, summary = self.run_main()
        self.assertEqual((code, summary['updates']['sent'], summary['updates']['skipped']), (0, 1, 1))
        self.assertEqual(len(self.server.state['posts']), 2)

    def test_update_inside_reminder_window_satisfies_the_due_reminder(self):
        self.seed(due=True)
        code, summary = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(summary['updates']['sent'], 2)
        self.assertEqual((summary['sent'], summary['skipped']), (0, 1))
        self.assertEqual(len(self.server.state['posts']), 2)
        self.assertEqual(self.store.get('user@example.test', self.start)['status'], 'sent')
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(len(self.server.state['posts']), 2)

    def test_uncertain_update_defers_due_reminder_until_recovery(self):
        self.seed(due=True)
        day = jdatetime.date.fromgregorian(date=self.start).strftime('%Y/%m/%d')
        self.connection.execute("UPDATE public.assignments SET jalali_date=%s WHERE person_name='سارا احمدی'", (day,))
        self.server.state['fail_once'] = 'after'
        code, summary = self.run_main()
        self.assertEqual((code, summary['updates']['failed'], summary['deferred']), (1, 1, 1))
        self.assertEqual(len(self.server.state['posts']), 2)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(len(self.server.state['posts']), 2)

    def test_earlier_update_does_not_suppress_a_future_day_before_reminder(self):
        self.seed()
        self.assertEqual(self.run_main()[0], 0)
        day = self.start + timedelta(days=5)
        reminder = Reminder('user@example.test', 'علی رضایی', day, (Duty('db', 'all', ('L2',), day, day),))
        later = datetime.combine(day - timedelta(days=1), time(11), TEHRAN)
        cover_due_reminders(self.store, self.updates(), [reminder], later, time(11))
        self.assertIsNone(self.store.get(reminder.email, day))

    def test_crash_between_update_delivery_and_reminder_coverage_recovers_without_duplicate(self):
        self.seed(due=True)
        original = Store.sent
        def fail_coverage(store, record, post_id):
            if record['history_id'] == 0:
                raise psycopg.OperationalError('test interruption')
            return original(store, record, post_id)
        with patch.object(Store, 'sent', fail_coverage):
            self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(len(self.server.state['posts']), 2)
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(len(self.server.state['posts']), 2)

    def test_dry_run_previews_updates_without_http_or_schema_changes(self):
        self.seed()
        before = self.store.snapshot(include_histories=True)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(['--dry-run']), 0)
        self.assertIn('نسخهٔ ۲', output.getvalue())
        self.assertEqual(self.server.state['get'], 0)
        self.assertFalse(self.store.available())
        self.assertEqual(self.store.snapshot(include_histories=True), before)

    def test_legacy_ledger_is_previewed_without_migration_then_upgraded_without_resending(self):
        self.run_delivery()
        record = self.store.get('user@example.test', self.start)
        self.connection.execute('ALTER TABLE oncall_notifier.deliveries DROP CONSTRAINT deliveries_pkey')
        self.connection.execute('ALTER TABLE oncall_notifier.deliveries DROP COLUMN history_id')
        self.connection.execute('ALTER TABLE oncall_notifier.deliveries ADD PRIMARY KEY (email,start_date)')
        self.connection.execute('ALTER TABLE oncall_notifier.attempts DROP COLUMN history_revision')
        self.connection.execute("ALTER TABLE oncall_notifier.attempts DROP CONSTRAINT attempts_kind_check, ADD CHECK (kind IN ('scheduled','test'))")
        old = Store(self.connection)
        self.assertEqual(old.get('user@example.test', self.start)['post_id'], record['post_id'])
        self.assertIsNone(old.get('user@example.test', self.start, 99))
        self.assertFalse(old.initialized())
        old.initialize()
        self.assertTrue(old.initialized())
        self.assertEqual(old.get('user@example.test', self.start)['post_id'], record['post_id'])
        self.assertEqual(self.run_delivery()['skipped'], 1)
        self.assertEqual(len(self.server.state['posts']), 1)
