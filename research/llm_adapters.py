"""LLM adapter boundary for agent tool-calling."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol


class LLMAdapterError(Exception):
    """Controlled error raised by LLM adapters."""


@dataclass(frozen=True)
class LLMToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResponse:
    content: str = ""
    tool_calls: list[LLMToolCall] = field(default_factory=list)
    usage: dict[str, Any] = field(default_factory=dict)


class BaseLLMAdapter(Protocol):
    def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        """Return the next assistant response for the conversation."""


class OpenAIChatCompletionsAdapter:
    """OpenAI Chat Completions adapter mapped into the internal LLM shape."""

    def __init__(self, *, api_key: str, model: str):
        if not api_key:
            raise LLMAdapterError("OPENAI_API_KEY is required for LLM_PROVIDER=openai.")
        if not model:
            raise LLMAdapterError("LLM_MODEL is required for LLM_PROVIDER=openai.")

        try:
            from openai import OpenAI
        except ImportError as exc:
            raise LLMAdapterError(
                "The openai package is required for LLM_PROVIDER=openai."
            ) from exc

        self.client = OpenAI(api_key=api_key)
        self.model = model

    def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        try:
            completion = self.client.chat.completions.create(
                model=self.model,
                messages=messages,
                tools=tools,
                tool_choice="auto",
            )
        except Exception as exc:
            raise LLMAdapterError(str(exc) or exc.__class__.__name__) from exc

        message = completion.choices[0].message
        tool_calls = [
            self._map_tool_call(tool_call) for tool_call in (message.tool_calls or [])
        ]
        return LLMResponse(
            content=message.content or "",
            tool_calls=tool_calls,
            usage=self._usage_dict(getattr(completion, "usage", None)),
        )

    def _map_tool_call(self, tool_call: Any) -> LLMToolCall:
        raw_arguments = tool_call.function.arguments or "{}"
        try:
            arguments = json.loads(raw_arguments)
        except json.JSONDecodeError as exc:
            raise LLMAdapterError(
                f"Tool call {tool_call.id} returned invalid JSON arguments."
            ) from exc
        if not isinstance(arguments, dict):
            raise LLMAdapterError(
                f"Tool call {tool_call.id} arguments must be a JSON object."
            )

        return LLMToolCall(
            id=tool_call.id,
            name=tool_call.function.name,
            arguments=arguments,
        )

    def _usage_dict(self, usage: Any) -> dict[str, Any]:
        if usage is None:
            return {}
        if hasattr(usage, "model_dump"):
            return usage.model_dump(exclude_none=True)
        if isinstance(usage, dict):
            return dict(usage)
        return {
            key: getattr(usage, key)
            for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            if hasattr(usage, key)
        }


class FakeLLMAdapter:
    """Deterministic adapter for tests that uses the real adapter interface."""

    def __init__(self, responses: Sequence[LLMResponse]):
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        self.calls.append({"messages": list(messages), "tools": list(tools)})
        if not self._responses:
            raise LLMAdapterError("FakeLLMAdapter has no scripted responses left.")
        return self._responses.pop(0)


class DemoLLMAdapter(FakeLLMAdapter):
    """Deterministic adapter for local demos without external API calls."""

    def __init__(self):
        super().__init__(
            [
                LLMResponse(
                    tool_calls=[
                        LLMToolCall(
                            id="demo_call_1",
                            name="list_files",
                            arguments={"pattern": "app/**/*.py"},
                        )
                    ],
                    usage={"prompt_tokens": 100},
                ),
                LLMResponse(
                    tool_calls=[
                        LLMToolCall(
                            id="demo_call_2",
                            name="search_code",
                            arguments={"query": "retry"},
                        )
                    ],
                    usage={"completion_tokens": 20},
                ),
                LLMResponse(
                    tool_calls=[
                        LLMToolCall(
                            id="demo_call_3",
                            name="read_file",
                            arguments={
                                "path": "app/tasks.py",
                                "start_line": 1,
                                "end_line": 20,
                            },
                        )
                    ],
                    usage={"total_tokens": 120},
                ),
                LLMResponse(
                    tool_calls=[
                        LLMToolCall(
                            id="demo_call_4",
                            name="save_finding",
                            arguments={
                                "file_path": "app/tasks.py",
                                "start_line": 5,
                                "end_line": 11,
                                "note": (
                                    "Retry logic is implemented by retry_failed_jobs."
                                ),
                                "confidence": 0.95,
                                "category": "retry-logic",
                            },
                        )
                    ]
                ),
                LLMResponse(
                    content=(
                        "Retry logic is implemented in `app/tasks.py:5-11`. "
                        "The function retries only failed jobs that have not "
                        "reached the configured attempt limit."
                    )
                ),
            ]
        )
