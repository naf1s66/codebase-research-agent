"""Agent tool registry and database-backed tool execution."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from research.llm_adapters import LLMToolCall
from research.models import Finding, Repository, ResearchSession, ToolCall
from research.repository_tools import RepositoryTools


class ToolExecutionError(Exception):
    """Controlled error raised by agent DB tools."""

    def __init__(self, message: str, *, code: str = "tool_execution_error"):
        super().__init__(message)
        self.message = message
        self.code = code

    def as_dict(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


class AgentToolRegistry:
    """Expose tool schemas and execute model-requested tools for one session."""

    DEFAULT_SESSION_LIMIT = 5
    DEFAULT_FINDING_LIMIT = 10
    MAX_LIMIT = 50
    EXCERPT_LIMIT = 300

    def __init__(self, session: ResearchSession):
        self.session = session
        self.repository_tools = RepositoryTools(session)

    def schemas(self) -> list[dict[str, Any]]:
        return [
            self._schema(
                "list_files",
                "List repository files below an optional path and optional glob.",
                {
                    "path": {
                        "type": "string",
                        "description": "Directory path inside the repository.",
                    },
                    "pattern": {
                        "type": "string",
                        "description": "Optional glob pattern such as **/*.py.",
                    },
                },
            ),
            self._schema(
                "search_code",
                (
                    "Search repository text for an exact query and return "
                    "file/line matches."
                ),
                {
                    "query": {
                        "type": "string",
                        "description": "Exact text to search for.",
                    },
                    "path": {
                        "type": "string",
                        "description": "Optional directory path inside the repository.",
                    },
                },
                required=["query"],
            ),
            self._schema(
                "read_file",
                "Read bounded, line-numbered content from a repository file.",
                {
                    "path": {
                        "type": "string",
                        "description": "File path inside the repository.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "Optional first line to read, starting at 1.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional final line to read.",
                    },
                },
                required=["path"],
            ),
            self._schema(
                "save_finding",
                "Persist important evidence discovered during research.",
                {
                    "file_path": {
                        "type": "string",
                        "description": (
                            "Repository-relative file path for the evidence."
                        ),
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "Optional first evidence line.",
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "Optional final evidence line.",
                    },
                    "note": {
                        "type": "string",
                        "description": "Concise evidence note.",
                    },
                    "confidence": {
                        "type": "number",
                        "description": "Confidence from 0.0 to 1.0.",
                    },
                    "category": {
                        "type": "string",
                        "description": "Short category label.",
                    },
                },
                required=["file_path", "note"],
            ),
            self._schema(
                "list_past_sessions",
                "List prior research sessions for this repository.",
                {
                    "repo_url": {
                        "type": "string",
                        "description": (
                            "Optional GitHub URL. Defaults to this session's repo."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum prior sessions to return.",
                    },
                },
            ),
            self._schema(
                "get_previous_findings",
                "List compact findings from previous sessions for this repository.",
                {
                    "repo_url": {
                        "type": "string",
                        "description": (
                            "Optional GitHub URL. Defaults to this session's repo."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum findings to return.",
                    },
                },
            ),
        ]

    def execute(self, tool_call: LLMToolCall) -> dict[str, Any]:
        tool_name = tool_call.name
        arguments = tool_call.arguments
        if tool_name == "list_files":
            return self.repository_tools.list_files(
                path=str(arguments.get("path") or ""),
                pattern=arguments.get("pattern"),
            )
        if tool_name == "search_code":
            return self.repository_tools.search_code(
                query=str(arguments.get("query") or ""),
                path=arguments.get("path"),
            )
        if tool_name == "read_file":
            return self.repository_tools.read_file(
                path=str(arguments.get("path") or ""),
                start_line=self._optional_int(arguments.get("start_line")),
                end_line=self._optional_int(arguments.get("end_line")),
            )
        if tool_name == "save_finding":
            return self._run_logged_db_tool(
                tool_name,
                arguments,
                lambda: self._save_finding(arguments),
                self._summary_saved_finding,
            )
        if tool_name == "list_past_sessions":
            return self._run_logged_db_tool(
                tool_name,
                arguments,
                lambda: self._list_past_sessions(arguments),
                lambda result: f"Returned {result['count']} prior sessions.",
            )
        if tool_name == "get_previous_findings":
            return self._run_logged_db_tool(
                tool_name,
                arguments,
                lambda: self._get_previous_findings(arguments),
                lambda result: f"Returned {result['count']} previous findings.",
            )

        result = {
            "error": "unknown_tool",
            "message": f"Unknown tool requested: {tool_name}",
        }
        self._create_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            output_summary=result["message"],
            status=ToolCall.Status.ERROR,
            duration_ms=0,
            started_at=timezone.now(),
            completed_at=timezone.now(),
        )
        return result

    def _schema(
        self,
        name: str,
        description: str,
        properties: dict[str, Any],
        *,
        required: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": {
                    "type": "object",
                    "properties": properties,
                    "required": required or [],
                    "additionalProperties": False,
                },
            },
        }

    def _save_finding(self, arguments: dict[str, Any]) -> dict[str, Any]:
        file_path = str(arguments.get("file_path") or "").strip()
        note = str(arguments.get("note") or "").strip()
        if not file_path:
            raise ToolExecutionError("file_path is required.", code="blank_file_path")
        if not note:
            raise ToolExecutionError("note is required.", code="blank_note")

        confidence = self._float(arguments.get("confidence"), default=0.0)
        confidence = max(0.0, min(1.0, confidence))
        finding = Finding.objects.create(
            session=self.session,
            file_path=file_path,
            start_line=self._optional_int(arguments.get("start_line")),
            end_line=self._optional_int(arguments.get("end_line")),
            note=note,
            confidence=confidence,
            category=str(arguments.get("category") or "evidence"),
        )
        return {
            "id": finding.id,
            "file_path": finding.file_path,
            "start_line": finding.start_line,
            "end_line": finding.end_line,
            "note": finding.note,
            "confidence": finding.confidence,
            "category": finding.category,
        }

    def _list_past_sessions(self, arguments: dict[str, Any]) -> dict[str, Any]:
        repository = self._repository_from_arguments(arguments)
        limit = self._limit(arguments, self.DEFAULT_SESSION_LIMIT)
        sessions = (
            ResearchSession.objects.filter(repository=repository)
            .exclude(id=self.session.id)
            .order_by("-created_at")[:limit]
        )
        items = [
            {
                "id": item.id,
                "question": item.question,
                "status": item.status,
                "final_answer_excerpt": self._truncate(item.final_answer),
                "created_at": item.created_at.isoformat(),
            }
            for item in sessions
        ]
        return {"count": len(items), "limit": limit, "sessions": items}

    def _get_previous_findings(self, arguments: dict[str, Any]) -> dict[str, Any]:
        repository = self._repository_from_arguments(arguments)
        limit = self._limit(arguments, self.DEFAULT_FINDING_LIMIT)
        findings = (
            Finding.objects.filter(session__repository=repository)
            .exclude(session=self.session)
            .select_related("session")
            .order_by("-created_at")[:limit]
        )
        items = [
            {
                "session_id": finding.session_id,
                "file_path": finding.file_path,
                "start_line": finding.start_line,
                "end_line": finding.end_line,
                "note": finding.note,
                "confidence": finding.confidence,
                "category": finding.category,
            }
            for finding in findings
        ]
        return {"count": len(items), "limit": limit, "findings": items}

    def _repository_from_arguments(self, arguments: dict[str, Any]) -> Repository:
        from research.services import normalize_github_url

        repo_url = str(arguments.get("repo_url") or "").strip()
        if not repo_url:
            return self.session.repository

        try:
            normalized_identifier, _ = normalize_github_url(repo_url)
        except ValueError as exc:
            raise ToolExecutionError(str(exc), code="invalid_repo_url") from exc

        try:
            return Repository.objects.get(
                source_type=Repository.SourceType.GITHUB,
                normalized_identifier=normalized_identifier,
            )
        except Repository.DoesNotExist as exc:
            raise ToolExecutionError(
                "Repository has not been analyzed before.",
                code="repository_not_found",
            ) from exc

    def _run_logged_db_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        callback: Callable[[], dict[str, Any]],
        summary: Callable[[dict[str, Any]], str],
    ) -> dict[str, Any]:
        started_at = timezone.now()
        start = time.perf_counter()
        try:
            result = callback()
            status = ToolCall.Status.SUCCESS
            output_summary = summary(result)
        except ToolExecutionError as exc:
            result = exc.as_dict()
            status = ToolCall.Status.ERROR
            output_summary = exc.message
        except Exception as exc:
            result = {
                "error": "unexpected_tool_error",
                "message": self._truncate(str(exc) or exc.__class__.__name__),
            }
            status = ToolCall.Status.ERROR
            output_summary = result["message"]

        self._create_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            result=result,
            output_summary=output_summary,
            status=status,
            duration_ms=self._elapsed_ms(start),
            started_at=started_at,
            completed_at=timezone.now(),
        )
        return result

    def _create_tool_call(
        self,
        *,
        tool_name: str,
        arguments: dict[str, Any],
        result: dict[str, Any],
        output_summary: str,
        status: str,
        duration_ms: int,
        started_at,
        completed_at,
    ) -> None:
        with transaction.atomic():
            last_sequence = (
                ToolCall.objects.select_for_update()
                .filter(session=self.session)
                .aggregate(Max("sequence"))["sequence__max"]
                or 0
            )
            ToolCall.objects.create(
                session=self.session,
                sequence=last_sequence + 1,
                tool_name=tool_name,
                arguments=arguments,
                result=result,
                output_summary=output_summary,
                status=status,
                duration_ms=duration_ms,
                started_at=started_at,
                completed_at=completed_at,
            )

    def _summary_saved_finding(self, result: dict[str, Any]) -> str:
        return f"Saved finding for {result['file_path']}."

    def _limit(self, arguments: dict[str, Any], default: int) -> int:
        limit = self._optional_int(arguments.get("limit")) or default
        return max(1, min(self.MAX_LIMIT, limit))

    def _optional_int(self, value: Any) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _float(self, value: Any, *, default: float) -> float:
        if value in (None, ""):
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _elapsed_ms(self, start: float) -> int:
        return max(0, int((time.perf_counter() - start) * 1000))

    def _truncate(self, value: str) -> str:
        if len(value) <= self.EXCERPT_LIMIT:
            return value
        return value[: self.EXCERPT_LIMIT - 3] + "..."
