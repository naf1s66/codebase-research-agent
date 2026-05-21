# Codebase Research Agent

A small Django REST Framework project for a persisted codebase research agent.

## Local Setup

Use Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py check
python manage.py migrate
python manage.py runserver
```

On macOS/Linux, activate the virtual environment with:

```sh
source .venv/bin/activate
```

## Configuration

The project uses `django-environ` and reads `.env` from the repository root.
SQLite is the default local database when `DATABASE_URL` is unset or blank.

To use PostgreSQL, set `DATABASE_URL`:

```env
DATABASE_URL=postgres://postgres:postgres@localhost:5432/codebase_research_agent
```

LLM settings are environment-driven and intentionally optional in milestone 1:

```env
LLM_PROVIDER=openai
LLM_MODEL=
OPENAI_API_KEY=
```

## Development Commands

Plain commands are the source of truth:

```sh
python manage.py check
python -m pytest
python -m ruff check .
python -m ruff format .
```

A small `Makefile` mirrors these commands for environments with `make`.

## Current Scope

Milestone 1 includes the Django scaffold, local settings, dependency list, and
development tooling. Domain models, REST endpoints, repository tools, and LLM
integration are intentionally deferred to later milestones.
