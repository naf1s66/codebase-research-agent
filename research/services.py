"""Service functions for creating and running research sessions."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone

from research.agent_runner import run_agent
from research.models import Repository, ResearchSession, ToolCall

PLACEHOLDER_ANSWER = "Agent execution is not implemented until Milestone 4."


class Runner(Protocol):
    def __call__(self, session: ResearchSession) -> None:
        """Run research work for a persisted session."""


def normalize_github_url(repo_url: str) -> tuple[str, str]:
    value = repo_url.strip()
    if not value:
        raise ValueError("repo_url cannot be blank.")

    if "://" not in value:
        value = f"https://{value}"

    parsed = urlparse(value)
    host = parsed.netloc.lower()
    path = parsed.path.strip("/")

    if host != "github.com":
        raise ValueError("repo_url must point to github.com.")
    if not path:
        raise ValueError("repo_url must include an owner and repository name.")

    if path.endswith(".git"):
        path = path[:-4]

    path_parts = [part for part in path.split("/") if part]
    if len(path_parts) < 2:
        raise ValueError("repo_url must include an owner and repository name.")

    repo_path = "/".join(path_parts[:2])
    normalized_identifier = f"{host}/{repo_path.lower()}"
    canonical_url = f"https://{host}/{repo_path}"
    return normalized_identifier, canonical_url


def normalize_local_path(local_path: str) -> tuple[str, str]:
    value = local_path.strip()
    if not value:
        raise ValueError("local_path cannot be blank.")

    resolved = Path(value).expanduser().resolve(strict=False)
    normalized = os.path.normcase(os.path.normpath(str(resolved)))
    return normalized, normalized


def repository_name(source_type: str, normalized_identifier: str) -> str:
    if source_type == Repository.SourceType.GITHUB:
        parts = normalized_identifier.split("/")
        return "/".join(parts[-2:])
    return (
        os.path.basename(normalized_identifier.rstrip(os.sep)) or normalized_identifier
    )


def get_or_create_repository(
    *,
    repo_url: str | None = None,
    local_path: str | None = None,
) -> Repository:
    if bool(repo_url) == bool(local_path):
        raise ValueError("Provide exactly one of repo_url or local_path.")

    if repo_url:
        source_type = Repository.SourceType.GITHUB
        normalized_identifier, canonical_value = normalize_github_url(repo_url)
        defaults = {
            "url": canonical_value,
            "local_path": "",
            "name": repository_name(source_type, normalized_identifier),
        }
    else:
        source_type = Repository.SourceType.LOCAL
        normalized_identifier, canonical_value = normalize_local_path(local_path or "")
        defaults = {
            "url": "",
            "local_path": canonical_value,
            "name": repository_name(source_type, normalized_identifier),
        }

    repository, _ = Repository.objects.get_or_create(
        source_type=source_type,
        normalized_identifier=normalized_identifier,
        defaults=defaults,
    )
    return repository


def placeholder_runner(session: ResearchSession) -> None:
    now = timezone.now()
    ToolCall.objects.create(
        session=session,
        sequence=1,
        tool_name="placeholder_runner",
        arguments={"question": session.question},
        result={"message": PLACEHOLDER_ANSWER},
        output_summary="Placeholder runner recorded Milestone 2 execution.",
        status=ToolCall.Status.SUCCESS,
        duration_ms=0,
        started_at=now,
        completed_at=now,
    )
    session.final_answer = PLACEHOLDER_ANSWER
    session.save(update_fields=["final_answer", "updated_at"])


def create_research_session(
    *,
    question: str,
    repo_url: str | None = None,
    local_path: str | None = None,
    runner: Runner = run_agent,
) -> ResearchSession:
    with transaction.atomic():
        repository = get_or_create_repository(repo_url=repo_url, local_path=local_path)
        session = ResearchSession.objects.create(
            repository=repository,
            question=question,
            status=ResearchSession.Status.PENDING,
        )

    started_at = timezone.now()
    session.status = ResearchSession.Status.RUNNING
    session.started_at = started_at
    session.save(update_fields=["status", "started_at", "updated_at"])

    try:
        runner(session)
    except Exception as exc:
        completed_at = timezone.now()
        session.status = ResearchSession.Status.FAILED
        session.error = str(exc)
        session.completed_at = completed_at
        session.save(update_fields=["status", "error", "completed_at", "updated_at"])
        return session

    completed_at = timezone.now()
    session.refresh_from_db()
    session.status = ResearchSession.Status.COMPLETED
    session.completed_at = completed_at
    session.repository.last_analyzed_at = completed_at
    session.save(update_fields=["status", "completed_at", "updated_at"])
    session.repository.save(update_fields=["last_analyzed_at", "updated_at"])
    return session
