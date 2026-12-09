# Repository Guidelines

## Project Structure & Module Organization

- `back/` contains the Django REST API. Put application code in `back/app/`, Django settings in `back/config/`, and schema changes in `back/app/migrations/`. Blank export templates and calendar data live in `back/app/data/`.
- `front/` contains the Next.js App Router frontend. Routes, components, and the API proxy live in `src/app/`. Static assets live in `public/`.
- Each service keeps its tests in its own `tests/` directory. `back/compose.yaml` runs Django and PostgreSQL. `front/compose.yaml` runs Next.js on the shared `oncall-planner-web` network.

## Build, Test, and Development Commands

Follow the [root setup guide](README.md) to create the shared Docker network and start both Compose projects. For standalone checks, run commands from the corresponding service directory.

- **Backend (Python 3.12+ and uv).** Run `uv sync --locked` to install dependencies and `uv run python manage.py migrate` to apply migrations. Run `ONCALL_ADMIN_PASSWORD=admin uv run python manage.py ensure_admin` to create the local administrator. Start the API with `uv run python manage.py runserver 0.0.0.0:8080`. Run `uv run python manage.py check` for Django configuration checks.
- **Frontend (Node.js 24).** Run `npm ci` to install locked dependencies and `npm run dev` to start Next.js. The API proxy defaults to `http://127.0.0.1:8080`. Set `BACKEND_URL` to override it. Run `npm run typecheck` for TypeScript checks and `npm run build` for a production build.

## Coding Style & Naming Conventions

Use four-space indentation and `snake_case` for Python modules and functions. Use two-space indentation in TypeScript, kebab-case for helper filenames, camelCase for functions, and PascalCase for React components. Preserve Persian copy and right-to-left layout when editing the UI.

## Testing Guidelines

Run `uv run pytest` for the backend suite, which uses pytest and pytest-django. Follow the `tests/test_*.py` and `test_*` function conventions. PostgreSQL reminder integration tests require `TEST_DATABASE_URL` pointing to an isolated localhost database whose name ends in `_test`. Run `npm test` for the frontend suite, which uses Node's built-in test runner and `tests/*.test.mjs`.

## Commit & Pull Request Guidelines

Use short, descriptive commit subjects. In each pull request, summarize the behavior change and checks run, link related issues when available, and include screenshots for visible UI changes.
