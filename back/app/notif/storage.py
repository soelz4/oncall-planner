"""Read the planner's public tables; write only this job's private ledger."""

from django.db import connection as planner_connection

import psycopg
from psycopg.rows import dict_row

SOURCE_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (team_id, period_year, period_month) id, team_id, period_year, period_month
    FROM public.schedules WHERE status = 'submitted'
    ORDER BY team_id, period_year, period_month, created_at DESC, revision DESC, id DESC
)
SELECT s.team_id, s.period_year, s.period_month, a.role, a.jalali_date, a.person_name
FROM latest s JOIN public.assignments a ON a.schedule_id = s.id
WHERE a.person_name <> ''
"""

HISTORY_SQL = """
SELECT DISTINCT ON (h.period_year, h.period_month)
    h.id, h.revision, h.period_year, h.period_month, h.year, h.month, h.day, h.count,
    ARRAY(SELECT DISTINCT s.team_id FROM public.schedules s
          WHERE s.status = 'submitted' AND s.period_year = h.period_year
            AND s.period_month = h.period_month) AS teams
FROM public.final_exports h
ORDER BY h.period_year, h.period_month, h.revision DESC, h.id DESC
"""


def connect():
    database = planner_connection.settings_dict
    if database['ENGINE'] != 'django.db.backends.postgresql':
        raise ValueError('Mattermost reminders require PostgreSQL')
    return psycopg.connect(dbname=database['NAME'], user=database.get('USER') or None,
                          password=database.get('PASSWORD') or None,
                          host=database.get('HOST') or None, port=database.get('PORT') or None,
                          autocommit=True, row_factory=dict_row,
                          application_name="oncall-reminders", connect_timeout=10)


class Store:
    def __init__(self, connection):
        self.connection = connection
        self._versioned = None

    def snapshot(self, *, include_histories=False):
        with self.connection.transaction():
            self.connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            assignments = self.connection.execute(SOURCE_SQL).fetchall()
            members = self.connection.execute("""
                SELECT team_id, role, first_name, last_name, email
                FROM public.team_members WHERE role <> 'planners'
            """).fetchall()
            if include_histories:
                return assignments, members, self.connection.execute(HISTORY_SQL).fetchall()
        return assignments, members

    def acquire(self):
        return self.connection.execute("SELECT pg_try_advisory_lock(7814062014) AS acquired").fetchone()["acquired"]

    def initialized(self):
        return self.connection.execute("""
            SELECT to_regclass('oncall_notifier.deliveries') IS NOT NULL
               AND to_regclass('oncall_notifier.attempts') IS NOT NULL
               AND to_regclass('oncall_notifier.runs') IS NOT NULL
               AND EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = to_regclass('oncall_notifier.deliveries')
                     AND attname = 'history_id' AND NOT attisdropped)
               AND EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = to_regclass('oncall_notifier.attempts')
                     AND attname = 'history_revision' AND NOT attisdropped) AS ready
        """).fetchone()['ready']

    def initialize(self):
        if self.initialized():
            self._versioned = True
            return
        # Web and worker may start together. Serialize bootstrap, preserving old deliveries.
        with self.connection.transaction():
            self.connection.execute("SELECT pg_advisory_xact_lock(7814062015)")
            if self.initialized():
                self._versioned = True
                return
            self.connection.execute("CREATE SCHEMA IF NOT EXISTS oncall_notifier")
            self.connection.execute("""
            CREATE TABLE IF NOT EXISTS oncall_notifier.deliveries (
                email text NOT NULL,
                start_date date NOT NULL,
                history_id bigint NOT NULL DEFAULT 0,
                channel_id text NOT NULL,
                delivery_id text NOT NULL,
                status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
                post_id text NOT NULL DEFAULT '',
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                last_error text NOT NULL DEFAULT '',
                PRIMARY KEY (email, start_date, history_id)
            )
            """)
            self.connection.execute("""
                ALTER TABLE oncall_notifier.deliveries ADD COLUMN IF NOT EXISTS history_id bigint NOT NULL DEFAULT 0
            """)
            primary = self.connection.execute("""
                SELECT conname, cardinality(conkey) AS size FROM pg_constraint
                WHERE conrelid = 'oncall_notifier.deliveries'::regclass AND contype = 'p'
            """).fetchone()
            if primary['size'] == 2:
                from psycopg import sql
                self.connection.execute(sql.SQL('ALTER TABLE oncall_notifier.deliveries DROP CONSTRAINT {}').format(
                    sql.Identifier(primary['conname'])))
                self.connection.execute('ALTER TABLE oncall_notifier.deliveries ADD PRIMARY KEY (email, start_date, history_id)')
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS oncall_notifier.attempts (
                    id bigserial PRIMARY KEY, email text NOT NULL,
                    kind text NOT NULL CHECK (kind IN ('scheduled', 'test', 'update')),
                    status text NOT NULL CHECK (status IN ('pending', 'sent', 'recovered', 'failed')),
                    start_date date, history_revision integer NOT NULL DEFAULT 0,
                    http_status integer, detail text NOT NULL DEFAULT '',
                    created_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
                )
            """)
            self.connection.execute("""
                ALTER TABLE oncall_notifier.attempts ADD COLUMN IF NOT EXISTS history_revision integer NOT NULL DEFAULT 0
            """)
            self.connection.execute("""
                ALTER TABLE oncall_notifier.attempts DROP CONSTRAINT IF EXISTS attempts_kind_check,
                ADD CONSTRAINT attempts_kind_check CHECK (kind IN ('scheduled', 'test', 'update'))
            """)
            self.connection.execute("""
                CREATE INDEX IF NOT EXISTS attempts_email_id ON oncall_notifier.attempts (email, id DESC)
            """)
            self.connection.execute("""
                CREATE TABLE IF NOT EXISTS oncall_notifier.runs (
                    id bigserial PRIMARY KEY, mode text NOT NULL,
                    started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
                    exit_code integer
                )
            """)
        self._versioned = True

    def available(self):
        return self.connection.execute("SELECT to_regclass('oncall_notifier.deliveries') AS name").fetchone()["name"] is not None

    def get(self, email, start, history_id=0):
        # One-shot previews must also work against the old, unmigrated ledger.
        if self._versioned is None:
            self._versioned = self.connection.execute("""
                SELECT EXISTS (SELECT 1 FROM pg_attribute
                    WHERE attrelid = to_regclass('oncall_notifier.deliveries')
                      AND attname = 'history_id' AND NOT attisdropped) AS ready
            """).fetchone()['ready']
        if not self._versioned:
            if history_id:
                return None
            return self.connection.execute("""
                SELECT * FROM oncall_notifier.deliveries WHERE email = %s AND start_date = %s
            """, (email, start)).fetchone()
        return self.connection.execute("""
            SELECT * FROM oncall_notifier.deliveries WHERE email = %s AND start_date = %s AND history_id = %s
        """, (email, start, history_id)).fetchone()

    def prepare(self, reminder, channel_id):
        return self.connection.execute("""
            INSERT INTO oncall_notifier.deliveries (email, start_date, channel_id, delivery_id, history_id)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (email, start_date, history_id) DO UPDATE SET updated_at = now()
            RETURNING *
        """, (reminder.email, reminder.start, channel_id, reminder.delivery_id, getattr(reminder, 'history_id', 0))).fetchone()

    def sent(self, record, post_id):
        self.connection.execute("""
            UPDATE oncall_notifier.deliveries
            SET status = 'sent', post_id = %s, last_error = '', updated_at = now()
            WHERE email = %s AND start_date = %s AND history_id = %s
        """, (post_id, record["email"], record["start_date"], record['history_id']))

    def failed(self, record, error):
        self.connection.execute("""
            UPDATE oncall_notifier.deliveries SET status = 'failed', last_error = %s, updated_at = now()
            WHERE email = %s AND start_date = %s AND history_id = %s
        """, (str(error)[:300], record["email"], record["start_date"], record['history_id']))

    def start_attempt(self, email, kind, start=None, history_revision=0):
        return self.connection.execute("""
            INSERT INTO oncall_notifier.attempts (email, kind, status, start_date, history_revision)
            VALUES (%s, %s, 'pending', %s, %s) RETURNING id
        """, (email, kind, start, history_revision)).fetchone()["id"]

    def finish_attempt(self, attempt, status, http_status=None, detail=''):
        self.connection.execute("""
            UPDATE oncall_notifier.attempts
            SET status = %s, http_status = %s, detail = %s, finished_at = now() WHERE id = %s
        """, (status, http_status, str(detail)[:300], attempt))

    def start_run(self, mode):
        return self.connection.execute("""
            INSERT INTO oncall_notifier.runs (mode) VALUES (%s) RETURNING id
        """, (mode,)).fetchone()["id"]

    def finish_run(self, run, code):
        self.connection.execute("""
            UPDATE oncall_notifier.runs SET exit_code = %s, finished_at = now() WHERE id = %s
        """, (code, run))
