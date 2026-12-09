from contextlib import redirect_stdout
from datetime import datetime, time, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import StringIO
import json
import os
import socket
from threading import Thread
import unittest
from unittest.mock import patch
from urllib.parse import unquote, urlsplit
from types import SimpleNamespace

import psycopg

from app.notif.service import deliver, main
from app.notif.planning import TEHRAN, Duty, Reminder
from app.notif.storage import Store, connect


class FakeMattermost(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer local-test-token":
            self.reply({}, 401)
            return
        state = self.server.state
        state["get"] += 1
        if self.path == "/api/v4/users/me":
            self.reply({"id": "bot"}, 503 if state.get("unavailable") else 200)
        elif self.path.startswith("/api/v4/users/email/"):
            email = unquote(self.path.split("/email/", 1)[1])
            self.reply({"id": email, "email": email}, 404 if email in state["missing"] else 200)
        elif self.path.startswith("/api/v4/channels/"):
            posts = state["posts"]
            self.reply({"order": list(reversed(posts)), "posts": posts})
        else:
            self.reply({}, 404)

    def do_POST(self):
        if self.headers.get("Authorization") != "Bearer local-test-token":
            self.reply({}, 401)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        state = self.server.state
        if self.path == "/api/v4/channels/direct":
            self.reply({"id": "dm-" + body[1]})
        elif self.path == "/api/v4/posts":
            state["post_attempts"] += 1
            failure = state.pop("fail_once", None)
            if failure == "before":
                self.reply({}, 503)
                return
            post = {**body, "id": f"post-{len(state['posts']) + 1}", "user_id": "bot",
                    "create_at": int(datetime.now().timestamp() * 1000)}
            state["posts"][post["id"]] = post
            if failure == "after":
                self.connection.shutdown(socket.SHUT_RDWR)
                self.connection.close()
                return
            self.reply({} if state.pop('omit_post_id', False) else post, 201)
        else:
            self.reply({}, 404)


@unittest.skipUnless(os.getenv("TEST_DATABASE_URL"), "Set TEST_DATABASE_URL for isolated PostgreSQL tests")
class PostgresCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.url = os.environ["TEST_DATABASE_URL"]
        parsed = urlsplit(cls.url)
        if parsed.hostname not in {"127.0.0.1", "localhost"} or not parsed.path.endswith("_test"):
            raise RuntimeError("Integration tests require a localhost database ending in _test")
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeMattermost)
        cls.thread = Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.env = patch.dict(os.environ, {"DATABASE_URL": cls.url,
            "MATTERMOST_URL": f"http://127.0.0.1:{cls.server.server_port}", "MATTERMOST_TOKEN": "local-test-token"})
        cls.env.start()
        cls.database = patch('app.notif.storage.planner_connection', SimpleNamespace(settings_dict={
            'ENGINE': 'django.db.backends.postgresql', 'NAME': parsed.path.lstrip('/'),
            'USER': parsed.username, 'PASSWORD': parsed.password,
            'HOST': parsed.hostname, 'PORT': parsed.port}))
        cls.database.start()
        with connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS public.schedules (
                id serial PRIMARY KEY, team_id text, period_year int, period_month int,
                revision int, status text, created_at timestamptz DEFAULT now())""")
            conn.execute("""CREATE TABLE IF NOT EXISTS public.assignments (
                schedule_id int, role text, jalali_date text, person_name text)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS public.team_members (
                team_id text, role text, first_name text, last_name text, email text)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS public.final_exports (
                id serial PRIMARY KEY, period_year int, period_month int, revision int,
                year int, month int, day int, count int)""")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
        cls.database.stop()
        cls.env.stop()

    def setUp(self):
        self.connection = connect()
        self.addCleanup(self.connection.close)
        self.connection.execute("DROP SCHEMA IF EXISTS oncall_notifier CASCADE")
        self.connection.execute("TRUNCATE public.schedules, public.assignments, public.team_members, public.final_exports RESTART IDENTITY")
        self.store = Store(self.connection)
        self.server.state = {"get": 0, "post_attempts": 0, "posts": {}, "missing": set()}
        self.start = datetime.now(TEHRAN).date()
        reminder = Reminder("user@example.test", "علی رضایی", self.start,
                            (Duty("db", "all", ("L2",), self.start, self.start + timedelta(days=6)),))
        self.candidates = [(reminder, reminder.message())]

    def run_delivery(self):
        self.store.initialize()
        with redirect_stdout(StringIO()):
            return deliver(self.store, self.candidates)


class DeliveryTests(PostgresCase):

    def test_success_is_persisted_and_all_later_runs_skip_without_http(self):
        self.assertEqual(self.run_delivery()["sent"], 1)
        gets = self.server.state["get"]
        self.assertEqual(self.run_delivery()["skipped"], 1)
        self.assertEqual(self.server.state["get"], gets)
        self.assertEqual(self.server.state["post_attempts"], 1)
        self.assertEqual(self.store.get("user@example.test", self.start)["status"], "sent")

    def test_failure_before_posting_is_retried_then_skipped(self):
        self.server.state["fail_once"] = "before"
        self.assertEqual(self.run_delivery()["failed"], 1)
        self.assertEqual(len(self.server.state["posts"]), 0)
        self.assertEqual(self.run_delivery()["sent"], 1)
        self.assertEqual(self.run_delivery()["skipped"], 1)
        self.assertEqual(len(self.server.state["posts"]), 1)
        self.assertEqual(self.server.state["post_attempts"], 2)

    def test_lost_response_is_recovered_from_dm_history_without_duplicate(self):
        self.server.state["fail_once"] = "after"
        self.assertEqual(self.run_delivery()["failed"], 1)
        self.assertEqual(len(self.server.state["posts"]), 1)
        result = self.run_delivery()
        self.assertEqual(result["recovered"], 1)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(self.server.state["post_attempts"], 1)
        self.assertEqual(self.run_delivery()["skipped"], 1)

    def test_invalid_success_response_records_http_code_then_recovers(self):
        self.server.state['omit_post_id'] = True
        self.assertEqual(self.run_delivery()['failed'], 1)
        row = self.connection.execute('SELECT * FROM oncall_notifier.attempts').fetchone()
        self.assertEqual((row['status'], row['http_status']), ('failed', 201))
        self.assertEqual(self.run_delivery()['recovered'], 1)
        self.assertEqual(len(self.server.state['posts']), 1)

    def test_database_failure_after_acceptance_can_be_recovered(self):
        self.store.initialize()
        with patch.object(self.store, "sent", side_effect=psycopg.OperationalError("test connection lost")):
            with self.assertRaises(psycopg.OperationalError):
                self.run_delivery()
        self.assertEqual(self.run_delivery()["recovered"], 1)
        self.assertEqual(self.server.state["post_attempts"], 1)

    def test_one_missing_account_does_not_block_or_repeat_other_users(self):
        original = self.candidates[0][0]
        second = Reminder("other@example.test", "Other", self.start, original.duties)
        self.candidates.append((second, second.message()))
        self.server.state["missing"].add(second.email)
        result = self.run_delivery()
        self.assertEqual((result["sent"], result["failed"]), (1, 1))
        self.server.state["missing"].clear()
        result = self.run_delivery()
        self.assertEqual((result["sent"], result["skipped"]), (1, 1))
        self.assertEqual(len(self.server.state["posts"]), 2)

    def test_bot_connection_failure_is_checked_once_per_run(self):
        self.server.state["unavailable"] = True
        self.assertEqual(self.run_delivery()["failed"], 1)
        self.assertEqual(self.server.state["get"], 1)
        self.assertEqual(self.run_delivery()["sent"], 0)
        self.server.state["unavailable"] = False
        self.assertEqual(self.run_delivery()["sent"], 1)

    def test_completed_users_stay_skipped_when_bot_is_unavailable_for_other_users(self):
        self.assertEqual(self.run_delivery()["sent"], 1)
        first = self.candidates[0][0]
        second = Reminder("other@example.test", "Other", self.start, first.duties)
        self.candidates.append((second, second.message()))
        self.server.state["unavailable"] = True
        result = self.run_delivery()
        self.assertEqual((result["skipped"], result["failed"]), (1, 1))
        self.assertEqual(self.server.state["post_attempts"], 1)

    def test_advisory_lock_prevents_overlapping_manual_runs(self):
        self.assertTrue(self.store.acquire())
        with connect() as second:
            self.assertFalse(Store(second).acquire())
            self.connection.close()
            # PostgreSQL can take a moment to observe a closed client socket.
            second.execute("SET statement_timeout = '2s'")
            second.execute("SELECT pg_advisory_lock(7814062014)")
            self.assertTrue(Store(second).acquire())

    def test_only_latest_registered_history_is_read_and_source_is_unchanged(self):
        for revision, status, person in ((1, "submitted", "Old"), (2, "submitted", "Current"), (3, "superseded", "Ignored")):
            item = self.connection.execute("""INSERT INTO public.schedules(team_id,period_year,period_month,revision,status)
                VALUES ('db',1405,8,%s,%s) RETURNING id""", (revision, status)).fetchone()
            self.connection.execute("INSERT INTO public.assignments VALUES (%s,'l2','1405/08/17',%s)", (item["id"], person))
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','l2','Current','','user@example.test')")
        assignments, members = self.store.snapshot()
        self.assertEqual([row["person_name"] for row in assignments], ["Current"])
        self.assertEqual(len(members), 1)
        self.run_delivery()
        self.assertEqual(self.store.snapshot(), (assignments, members))
        self.connection.execute("DELETE FROM public.assignments WHERE person_name='Current'")
        self.assertEqual(self.store.snapshot()[0], [])

    def test_dry_run_has_no_http_or_database_side_effects(self):
        item = self.connection.execute("""INSERT INTO public.schedules(team_id,period_year,period_month,revision,status)
            VALUES ('db',1405,8,1,'submitted') RETURNING id""").fetchone()
        self.connection.execute("INSERT INTO public.assignments VALUES (%s,'l2','1405/08/17','Current Person')", (item["id"],))
        self.connection.execute("INSERT INTO public.team_members VALUES ('db','l2','Current','Person','user@example.test')")
        source_before = self.store.snapshot()
        before = self.server.state["get"]
        with patch("app.notif.service.Mattermost", side_effect=AssertionError("No HTTP in dry-run")):
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(main(["--dry-run", "--now", "2026-11-07T11:00:00+03:30"]), 0)
        self.assertIn('"event": "preview"', output.getvalue())
        self.assertFalse(self.store.available())
        self.assertEqual(self.server.state["get"], before)
        self.assertEqual(self.store.snapshot(), source_before)

    def test_bot_api_root_and_email_path_encoding(self):
        original = self.candidates[0][0]
        reminder = Reminder("user+tag@example.test", "User", self.start, original.duties)
        self.candidates = [(reminder, reminder.message())]
        with patch.dict(os.environ, {"MATTERMOST_URL": os.environ["MATTERMOST_URL"] + "/api/v4/"}):
            self.assertEqual(self.run_delivery()["sent"], 1)
            self.assertEqual(self.run_delivery()["skipped"], 1)


if __name__ == "__main__":
    unittest.main()
