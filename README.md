# On-call Planner

The Django API lives in `back/`. The Next.js web app lives in `front/`.

## Run locally

From the repository root, start the app and PostgreSQL:

```sh
docker compose up --build -d --wait
```

Open [http://127.0.0.1:3001](http://127.0.0.1:3001) and sign in with username
`admin` and password `admin`. This account has system administrator access.
Use the team's member editor to add a roster before generating a schedule.

The web app is bound to the local machine. PostgreSQL stores schedules, rosters,
and the administrator account in the Compose volume. Use `docker compose down`
to stop the services while retaining that volume.

Set `ONCALL_PORT` to change the host port or `ONCALL_ADMIN_PASSWORD` to override
the default password. Set `DJANGO_SECRET_KEY` to keep browser sessions valid
across backend restarts. These variables can go in a root `.env` file.

See the [backend guide](back/README.md) and [frontend guide](front/README.md)
for standalone development and testing.
