"""Run deterministic sample research sessions for local demos."""

from __future__ import annotations

import shutil
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from research import agent_runner
from research.llm_adapters import DemoLLMAdapter
from research.models import Repository
from research.services import create_research_session, normalize_local_path

DEMO_REPO_RELATIVE_PATH = Path(".demo_repos") / "sample-python-service"
DEMO_QUESTION = "Where is retry logic implemented?"


class Command(BaseCommand):
    help = "Run a deterministic sample research session."

    def add_arguments(self, parser):
        parser.add_argument(
            "--demo",
            action="store_true",
            help="Run the deterministic no-secret demo research session.",
        )
        parser.add_argument(
            "--reset",
            action="store_true",
            help="Delete prior generated demo data before running the demo.",
        )

    def handle(self, *args, **options):
        if not options["demo"]:
            raise CommandError("Only --demo mode is supported for sample research.")

        demo_repo_path = _demo_repo_path()
        if options["reset"]:
            _reset_demo(demo_repo_path)

        _write_demo_repo(demo_repo_path)
        session = create_research_session(
            local_path=str(demo_repo_path),
            question=DEMO_QUESTION,
            runner=lambda current: agent_runner.run_agent(
                current,
                adapter=DemoLLMAdapter(),
            ),
        )

        self.stdout.write(self.style.SUCCESS("Sample research session completed."))
        self.stdout.write(f"Session ID: {session.id}")
        self.stdout.write(
            f"Repository: {session.repository.id} / {session.repository.name}"
        )
        self.stdout.write(f"Status: {session.status}")
        self.stdout.write(f"Final answer: {_excerpt(session.final_answer)}")
        self.stdout.write(f"Tool calls: {session.tool_calls.count()}")
        self.stdout.write(f"Findings: {session.findings.count()}")


def _demo_repo_path() -> Path:
    return (settings.BASE_DIR / DEMO_REPO_RELATIVE_PATH).resolve(strict=False)


def _reset_demo(demo_repo_path: Path) -> None:
    normalized_identifier, _ = normalize_local_path(str(demo_repo_path))
    Repository.objects.filter(
        source_type=Repository.SourceType.LOCAL,
        normalized_identifier=normalized_identifier,
    ).delete()

    demo_root = (settings.BASE_DIR / ".demo_repos").resolve(strict=False)
    if demo_repo_path.exists() and _is_relative_to(demo_repo_path, demo_root):
        shutil.rmtree(demo_repo_path)


def _write_demo_repo(demo_repo_path: Path) -> None:
    app_path = demo_repo_path / "app"
    app_path.mkdir(parents=True, exist_ok=True)
    (app_path / "__init__.py").write_text("", encoding="utf-8")
    (app_path / "models.py").write_text(
        "\n".join(
            [
                '"""Domain objects for the sample service."""',
                "",
                "class Job:",
                "    def __init__(self, name, attempts=0):",
                "        self.name = name",
                "        self.attempts = attempts",
                "",
                "    def retry(self):",
                "        self.attempts += 1",
                "        return self",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (app_path / "tasks.py").write_text(
        "\n".join(
            [
                '"""Background job retry utilities."""',
                "",
                "MAX_RETRY_ATTEMPTS = 3",
                "",
                "def retry_failed_jobs(job_store):",
                '    """Retry failed jobs that have attempts remaining."""',
                "    retried = []",
                "    for job in job_store.failed_jobs():",
                "        if job.attempts < MAX_RETRY_ATTEMPTS:",
                "            retried.append(job.retry())",
                "    return retried",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (demo_repo_path / "README.md").write_text(
        "\n".join(
            [
                "# Sample Python Service",
                "",
                "A tiny generated repository for deterministic agent demos.",
                "The retry workflow lives in `app/tasks.py`.",
            ]
        )
        + "\n",
        encoding="utf-8",
    )


def _excerpt(value: str, limit: int = 180) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
