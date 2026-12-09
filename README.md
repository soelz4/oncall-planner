# On-call Planner

The Django API lives in `back/`. The Next.js web app lives in `front/`.

## Overview

![On-call planner calendar in dark mode](<Screenshot 2026-12-09 at 09-49-55 برنامه‌ریز آنکال.png>)

## Run locally

From the repository root, create the shared Docker network once. Then start the
backend with PostgreSQL, followed by the frontend.

```sh
docker network inspect oncall-planner-web >/dev/null 2>&1 || docker network create oncall-planner-web
docker compose -f back/compose.yaml up --build -d --wait
docker compose -f front/compose.yaml up --build -d --wait
```

When upgrading from the former root Compose stack, add `--remove-orphans` to the
backend startup command once to remove its old frontend container. The backend
stack reuses the existing PostgreSQL volume.

Open [http://127.0.0.1:3001](http://127.0.0.1:3001) and sign in with username
`admin` and password `admin`. This account has system administrator access.
Use the team's member editor to add a roster before generating a schedule.

PostgreSQL stores schedules, rosters, and the administrator account in the
backend stack's volume. Run either command to stop the corresponding stack.

```sh
docker compose -f front/compose.yaml down
docker compose -f back/compose.yaml down
```

Set `ONCALL_BIND_IP` to the host's LAN IP to make the frontend reachable on that
network. The default bind address is `127.0.0.1`. Set `ONCALL_PORT` to change the
frontend port or `BACKEND_URL` to point the frontend at a different API. Set
`ONCALL_ADMIN_PASSWORD` to override the default password and `DJANGO_SECRET_KEY`
to keep browser sessions valid across backend restarts. Put frontend variables
in `front/.env` and backend variables in `back/.env`.

See the [backend guide](back/README.md) and [frontend guide](front/README.md)
for standalone development and testing.
