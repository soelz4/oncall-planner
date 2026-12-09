"""Operator dashboard data and explicit test delivery; no separate login."""
from collections import defaultdict
import secrets

from app.exceptions import APIError
from app.notif.mattermost import Mattermost, MattermostError
from app.notif.planning import canonical_name
from app.notif.storage import Store, connect


def dashboard_data(store, team):
    members = store.connection.execute('''
        SELECT team_id, role, first_name, last_name, email FROM public.team_members
        ORDER BY team_id, last_name, first_name
    ''').fetchall()
    people = {}
    for member in members:
        if team and member['team_id'] != team:
            continue
        email = member['email'].strip().lower()
        name = canonical_name(f"{member['first_name']} {member['last_name']}")
        key = (member['team_id'], email or name)
        person = people.setdefault(key, {'email': email, 'name': name, 'team': member['team_id'],
            'logs': [], 'roles': set(), 'latest': None})
        person['roles'].add(member['role'])
    emails = sorted({person['email'] for person in people.values()} - {''})
    logs = defaultdict(list)
    for row in store.connection.execute('''
        SELECT recent.* FROM unnest(%s::text[]) AS recipients(email)
        CROSS JOIN LATERAL (
            SELECT * FROM oncall_notifier.attempts WHERE email = recipients.email
            ORDER BY id DESC LIMIT 5
        ) recent ORDER BY recent.id DESC
    ''', (emails,)).fetchall():
        logs[row['email']].append(row)
    previous = {row['email']: row for row in store.connection.execute('''
        SELECT DISTINCT ON (email) email, status, updated_at AS created_at, last_error AS detail,
            CASE WHEN history_id > 0 THEN 'update' ELSE 'scheduled' END AS kind,
            0 AS history_revision, NULL::integer AS http_status, start_date
        FROM oncall_notifier.deliveries WHERE email = ANY(%s)
        ORDER BY email, updated_at DESC
    ''', (emails,)).fetchall()}
    for person in people.values():
        person['logs'] = logs[person['email']]
        person['latest'] = next(iter(person['logs']), previous.get(person['email']))
        person['can_test'] = bool(person['email'] and '@' in person['email']
                                  and not any(char.isspace() for char in person['email']))
        person['planner_only'] = person.pop('roles') == {'planners'}
    run = store.connection.execute('SELECT * FROM oncall_notifier.runs ORDER BY id DESC LIMIT 1').fetchone()
    return {'people': list(people.values()), 'run': run,
            'total': len(people),
            'sent': sum(bool(p['latest'] and p['latest']['status'] in ('sent', 'recovered')) for p in people.values()),
            'failed': sum(bool(p['latest'] and p['latest']['status'] == 'failed') for p in people.values())}


def send_test(email):
    """Explicit test messages never create or update scheduled delivery records."""
    with connect() as connection:
        store = Store(connection)
        store.initialize()
        member = connection.execute('''
            SELECT 1 FROM public.team_members WHERE lower(trim(email)) = %s LIMIT 1
        ''', (email,)).fetchone()
        if not member or '@' not in email or any(char.isspace() for char in email):
            raise APIError(400, 'این ایمیل در فهرست همکاران ثبت نشده است.')
        # Transaction-scoped per-recipient lock also prevents double-clicks across web threads.
        with connection.transaction():
            locked = connection.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 7814062016)) AS ok",
                                        ('notif-test:' + email,)).fetchone()['ok']
            if not locked:
                raise APIError(429, 'آزمایش این همکار در حال انجام است.')
            recent = connection.execute('''
                SELECT 1 FROM oncall_notifier.attempts
                WHERE email = %s AND kind = 'test' AND created_at > now() - interval '30 seconds' LIMIT 1
            ''', (email,)).fetchone()
            if recent:
                raise APIError(429, 'برای آزمایش دوباره، ۳۰ ثانیه صبر کنید.')
            attempt = store.start_attempt(email, 'test')
            try:
                client = Mattermost()
                channel = client.direct_channel(email)
                client.send({'channel_id': channel, 'delivery_id': secrets.token_hex(16)},
                            'این پیام برای آزمایش ارسال اعلان آنکالی است.')
                store.finish_attempt(attempt, 'sent', client.last_status)
                return {'ok': True, 'message': 'پیام آزمایشی ارسال شد.'}
            except (MattermostError, ValueError, KeyError) as error:
                store.finish_attempt(attempt, 'failed', getattr(error, 'status_code', None), str(error))
                return {'ok': False, 'message': 'ارسال ناموفق بود؛ جزئیات در سوابق ثبت شد.'}
