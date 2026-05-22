"""Synchronous tool-calling research agent runner."""

from __future__ import annotations

import json
import re
from typing import Any

from django.conf import settings

from research.llm_adapters import (
    BaseLLMAdapter,
    DemoLLMAdapter,
    LLMAdapterError,
    LLMResponse,
    LLMToolCall,
    OpenAIChatCompletionsAdapter,
)
from research.models import Finding, ResearchSession, ToolCall
from research.tool_registry import AgentToolRegistry


class AgentRunnerError(Exception):
    """Controlled error raised by the agent runner."""


MAX_TOOL_RESULT_CHARS = 12_000
EVIDENCE_TOOL_NAMES = {"list_files", "search_code", "read_file"}
CITATION_PATTERN = re.compile(
    r"(?<![\w/\\.-])[\w./\\-]+\.[A-Za-z0-9]+:\d+(?:-\d+)?(?![\w/\\.-])"
)


def build_llm_adapter() -> BaseLLMAdapter:
    provider = settings.LLM_PROVIDER.lower()
    if provider == "openai":
        return OpenAIChatCompletionsAdapter(
            api_key=settings.OPENAI_API_KEY,
            model=settings.LLM_MODEL,
        )
    if provider == "demo":
        return DemoLLMAdapter()
    raise AgentRunnerError(f"Unsupported LLM_PROVIDER: {settings.LLM_PROVIDER}")


def run_agent(
    session: ResearchSession,
    *,
    adapter: BaseLLMAdapter | None = None,
    max_steps: int | None = None,
) -> None:
    """Run the synchronous research loop for a persisted session."""
    adapter = adapter or build_llm_adapter()
    max_steps = max_steps or settings.AGENT_MAX_STEPS
    registry = AgentToolRegistry(session)
    messages = _initial_messages(session)
    tools = registry.schemas()
    token_usage: dict[str, Any] = {}

    for step in range(1, max_steps + 1):
        try:
            response = adapter.complete(messages=messages, tools=tools)
        except LLMAdapterError as exc:
            _save_metadata(session, step, max_steps, token_usage)
            raise AgentRunnerError(str(exc)) from exc

        token_usage = _merge_usage(token_usage, response.usage)
        _save_metadata(session, step, max_steps, token_usage)

        if response.tool_calls:
            messages.append(_assistant_tool_call_message(response))
            for tool_call in response.tool_calls:
                result = registry.execute(tool_call)
                messages.append(_tool_result_message(tool_call, result))
            continue

        final_answer = response.content.strip()
        if not final_answer:
            raise AgentRunnerError("LLM returned an empty final answer.")
        _validate_final_answer(session, final_answer)

        session.final_answer = final_answer
        session.token_usage = token_usage
        session.metadata = _metadata(step, max_steps)
        session.save(
            update_fields=[
                "final_answer",
                "token_usage",
                "metadata",
                "updated_at",
            ]
        )
        return

    _save_metadata(session, max_steps, max_steps, token_usage)
    raise AgentRunnerError(f"Agent reached max_steps={max_steps} without final answer.")


def _validate_final_answer(session: ResearchSession, final_answer: str) -> None:
    has_evidence_tool = ToolCall.objects.filter(
        session=session,
        tool_name__in=EVIDENCE_TOOL_NAMES,
        status=ToolCall.Status.SUCCESS,
    ).exists()
    if not has_evidence_tool:
        raise AgentRunnerError(
            "Final answer requires at least one successful repository evidence "
            "tool call."
        )
    if not CITATION_PATTERN.search(final_answer):
        raise AgentRunnerError(
            "Final answer must include at least one file/line citation."
        )


def _initial_messages(session: ResearchSession) -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": _system_prompt(session)},
        {"role": "user", "content": session.question},
    ]


def _system_prompt(session: ResearchSession) -> str:
    repository = session.repository
    repository_location = repository.url or repository.local_path
    return "\n".join(
        [
            "You are a concise technical codebase research agent.",
            (
                "Use tools before answering. Stop after enough evidence; "
                "do not explore indefinitely."
            ),
            (
                "Cite only files and lines discovered through list_files, "
                "search_code, or read_file."
            ),
            (
                "Use file/line citations like research/models.py:38 or "
                "research/models.py:38-52."
            ),
            "Save important evidence with save_finding before the final answer.",
            (
                "Check prior findings or sessions when useful, but verify final "
                "claims with repository tools."
            ),
            (
                "Keep the final answer concise, technical, and directly "
                "responsive to the question."
            ),
            "",
            f"Repository name: {repository.name}",
            f"Repository source type: {repository.source_type}",
            f"Repository location: {repository_location}",
            "",
            "Prior session summary:",
            _prior_session_summary(session),
            "",
            "Prior findings summary:",
            _prior_findings_summary(session),
        ]
    )


def _prior_session_summary(session: ResearchSession) -> str:
    sessions = (
        ResearchSession.objects.filter(repository=session.repository)
        .exclude(id=session.id)
        .order_by("-created_at")[:5]
    )
    if not sessions:
        return "No prior sessions for this repository."
    return "\n".join(
        (
            f"- Session {item.id}: {item.question} "
            f"({item.status}); answer: {_truncate(item.final_answer, 180)}"
        )
        for item in sessions
    )


def _prior_findings_summary(session: ResearchSession) -> str:
    findings = (
        Finding.objects.filter(session__repository=session.repository)
        .exclude(session=session)
        .select_related("session")
        .order_by("-created_at")[:10]
    )
    if not findings:
        return "No prior findings for this repository."
    return "\n".join(
        (
            f"- {finding.file_path}:{finding.start_line or '?'}"
            f"{'-' + str(finding.end_line) if finding.end_line else ''}: "
            f"{_truncate(finding.note, 180)}"
        )
        for finding in findings
    )


def _assistant_tool_call_message(response: LLMResponse) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": response.content or "",
        "tool_calls": [
            {
                "id": tool_call.id,
                "type": "function",
                "function": {
                    "name": tool_call.name,
                    "arguments": json.dumps(tool_call.arguments),
                },
            }
            for tool_call in response.tool_calls
        ],
    }


def _tool_result_message(
    tool_call: LLMToolCall,
    result: dict[str, Any],
) -> dict[str, Any]:
    return {
        "role": "tool",
        "tool_call_id": tool_call.id,
        "content": _serialize_tool_result(result),
    }


def _serialize_tool_result(result: dict[str, Any]) -> str:
    content = json.dumps(result, default=str)
    if len(content) <= MAX_TOOL_RESULT_CHARS:
        return content
    return json.dumps(
        {
            "truncated_for_llm": True,
            "content_excerpt": content[:MAX_TOOL_RESULT_CHARS],
        }
    )


def _save_metadata(
    session: ResearchSession,
    step: int,
    max_steps: int,
    token_usage: dict[str, Any],
) -> None:
    session.token_usage = token_usage
    session.metadata = _metadata(step, max_steps)
    session.save(update_fields=["token_usage", "metadata", "updated_at"])


def _metadata(step: int, max_steps: int) -> dict[str, Any]:
    return {
        "steps": step,
        "max_steps": max_steps,
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": settings.LLM_MODEL,
    }


def _merge_usage(
    existing: dict[str, Any],
    usage: dict[str, Any],
) -> dict[str, Any]:
    merged = dict(existing)
    for key, value in usage.items():
        if isinstance(value, int | float):
            merged[key] = merged.get(key, 0) + value
        else:
            merged[key] = value
    return merged


def _truncate(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[: limit - 3] + "..."
