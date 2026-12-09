# On-call Planner Backend

Django REST API for team schedules, requests, registered history, reports,
Excel/PDF exports and private Mattermost reminders. PostgreSQL stores production
data. The Next.js frontend connects through the internal backend Service.

## Development

The backend Compose project runs Django and PostgreSQL. Start it from the
repository root after creating the shared network in the [setup guide](../README.md).

```sh
docker compose -f back/compose.yaml up --build -d --wait
```

For standalone API development, use Python 3.12+ and uv. Run these commands
from `back/`.

```sh
uv sync --locked
uv run python manage.py migrate
ONCALL_ADMIN_PASSWORD=admin uv run python manage.py ensure_admin
uv run python manage.py runserver 127.0.0.1:8080
```

Local development defaults to SQLite. Set `DATABASE_URL` for PostgreSQL, which
is required for private Mattermost reminders. Set `DJANGO_SECRET_KEY` to retain
sessions across restarts. See the [root setup guide](../README.md) for Compose
settings.

## Access and planning

- Members view their teams and manage their own unavailable/preferred days.
- Team administrators manage their teams' members, drafts and submissions.
- System administrators review requests, register/delete total history and
  access all teams, reports and the private notification dashboard.

Calendar days include `is_today` and `is_past`, based on Tehran's current date.
The frontend uses them to show past days as read-only while retaining their
assignment details.

The planning period runs from the 16th through the following month's 15th.
Teams can submit revisions while the period is open. Reports use registered
history. Every person has four unavailable days and four preferred on-call days
per team and period. Weekends are Thursday/Friday; specific calendar holidays
are recorded separately. Monitoring uses morning/night shifts and rest/pair
rules; DB uses its dedicated L1 spacing and weekly L2 rotation.

## Private Mattermost reminders

System administrators open `/notif` from the paper-plane icon in `/admin`,
using their existing login. The page and its APIs require system-admin access.
It lists current team members, delivery results, HTTP status codes and test
sends, refreshing every five seconds.

The backend container runs Gunicorn and the periodic reminder worker together.
Checks run every 15 minutes; next-day reminders begin at 11:00 Tehran time.
Failed sends retry and successful sends are remembered in `oncall_notifier`.
Each latest registered history version 2+ sends all working members of its
teams their remaining dates, including unchanged members. Normal day-before
reminders continue. Monitoring retains separate morning/night assignments.

Test buttons send real test messages even when automatic sending is disabled;
tests do not mark scheduled reminders as sent. Preview planned messages with:

```bash
docker compose -f back/compose.yaml exec backend python manage.py oncall_reminders --dry-run
```

## Checks

```bash
uv run python manage.py check
uv run pytest
```

PostgreSQL reminder integration tests use `TEST_DATABASE_URL` pointing to an
isolated localhost database whose name ends in `_test`.
