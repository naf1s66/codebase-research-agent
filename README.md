# Codebase Research Agent

A small Django REST Framework project for persisted codebase research. It can
run a tool-calling agent over a local or GitHub repository, save findings and
tool calls, and return cited final answers through an API.

## Prerequisites

- Python 3.11 or newer.
- Git, if you want the agent to inspect public GitHub repositories.
- An OpenAI API key only when using `LLM_PROVIDER=openai`. The default
  documented demo path uses `LLM_PROVIDER=demo` and does not require secrets.

## Local Setup

Create and activate a project virtual environment before running Django
commands. A global `python` may fail if the dependencies are not installed
there.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
python manage.py migrate
python manage.py check
```

On macOS/Linux, activate the virtual environment with:

```sh
source .venv/bin/activate
```

If bare `python` is not your virtualenv interpreter, call the interpreter
directly:

```powershell
.\.venv\Scripts\python.exe manage.py check
```

```sh
.venv/bin/python manage.py check
```

## Configuration

The project reads `.env` from the repository root. SQLite is the default local
database when `DATABASE_URL` is unset or blank.

```env
SECRET_KEY=change-me-for-local-development
DEBUG=True
DATABASE_URL=
LLM_PROVIDER=demo
LLM_MODEL=gpt-4.1-mini
OPENAI_API_KEY=
AGENT_MAX_STEPS=8
```

Provider behavior is explicit:

- `LLM_PROVIDER=demo` uses a deterministic local adapter and requires no key.
- `LLM_PROVIDER=openai` uses OpenAI Chat Completions and requires
  `OPENAI_API_KEY` plus `LLM_MODEL`.
- `DEBUG=False` requires a real `SECRET_KEY`.

Do not commit `.env`.

## Demo Command

Create a tiny generated fixture repo at `.demo_repos/sample-python-service/` and
run a deterministic research session through the real agent loop:

```powershell
$env:DEBUG='True'
$env:SECRET_KEY='test-secret'
python manage.py run_sample_research --demo --reset
```

Use `--reset` to delete only prior generated demo records and recreate the
fixture. Without `--reset`, each run appends another demo session.

The command prints the session id, repository id/name, status, final answer
excerpt, tool call count, and finding count.

## API Demo

First create the fixture repo:

```powershell
$env:DEBUG='True'
$env:SECRET_KEY='test-secret'
python manage.py run_sample_research --demo --reset
```

Start the server in demo mode:

```powershell
$env:LLM_PROVIDER='demo'
$env:DEBUG='True'
$env:SECRET_KEY='test-secret'
python manage.py runserver
```

In another shell, create a real research session:

```powershell
$session = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8000/api/research-sessions/ `
  -ContentType application/json `
  -Body '{"local_path": ".demo_repos/sample-python-service", "question": "Where is retry logic implemented?"}'

$session.id
$session.repository.id
```

Fetch the full answer, findings, and tool calls:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/api/research-sessions/$($session.id)/"
```

Fetch repository session history:

```powershell
Invoke-RestMethod `
  -Uri "http://127.0.0.1:8000/api/repositories/$($session.repository.id)/sessions/"
```

The `POST /api/research-sessions/` response includes the repository, final
answer, findings, and tool-call trace. Abbreviated example:

```json
{
  "id": 5,
  "repository": {
    "id": 4,
    "source_type": "local",
    "name": "sample-python-service"
  },
  "question": "Where is retry logic implemented?",
  "status": "completed",
  "final_answer": "Retry logic is implemented in `app/tasks.py:5-11`. The function retries only failed jobs that have not reached the configured attempt limit.",
  "findings": [
    {
      "file_path": "app/tasks.py",
      "start_line": 5,
      "end_line": 11,
      "note": "Retry logic is implemented by retry_failed_jobs.",
      "confidence": 0.95,
      "category": "retry-logic"
    }
  ],
  "tool_calls": [
    {
      "sequence": 1,
      "tool_name": "list_files",
      "status": "success",
      "output_summary": "Listed 2 files."
    }
  ]
}
```

macOS/Linux curl alternative:

```sh
curl -s -X POST http://127.0.0.1:8000/api/research-sessions/ \
  -H 'Content-Type: application/json' \
  -d '{"local_path": ".demo_repos/sample-python-service", "question": "Where is retry logic implemented?"}'

curl -s http://127.0.0.1:8000/api/research-sessions/{session_id}/
```

## Admin Inspection

Create a local admin user and inspect persisted repositories, sessions,
findings, and tool calls at `http://127.0.0.1:8000/admin/`.

```powershell
python manage.py createsuperuser
```

## Development Checks

```powershell
$env:DEBUG='True'
$env:SECRET_KEY='test-secret'
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate --check
python -m pytest
python -m ruff check .
```
