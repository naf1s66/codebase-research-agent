import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from research import agent_runner
from research.llm_adapters import FakeLLMAdapter, LLMResponse, LLMToolCall
from research.models import Finding, Repository, ResearchSession, ToolCall
from research.services import create_research_session, normalize_local_path


@pytest.fixture
def fixture_repo(tmp_path):
    root = tmp_path / "fixture-repo"
    package = root / "research"
    package.mkdir(parents=True)
    (package / "models.py").write_text(
        "\n".join(
            [
                "class Repository:",
                "    pass",
                "",
                "class ResearchSession:",
                "    status = 'pending'",
            ]
        ),
        encoding="utf-8",
    )
    (package / "repository_tools.py").write_text(
        "class RepositoryTools:\n    def search_code(self):\n        pass\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Fixture\n", encoding="utf-8")
    return root


def scripted_research_adapter():
    return FakeLLMAdapter(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="list_files",
                        arguments={"pattern": "research/**/*.py"},
                    )
                ],
                usage={"prompt_tokens": 10},
            ),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_2",
                        name="search_code",
                        arguments={"query": "ResearchSession"},
                    )
                ],
                usage={"completion_tokens": 3},
            ),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_3",
                        name="read_file",
                        arguments={
                            "path": "research/models.py",
                            "start_line": 4,
                            "end_line": 5,
                        },
                    )
                ],
                usage={"total_tokens": 13},
            ),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_4",
                        name="save_finding",
                        arguments={
                            "file_path": "research/models.py",
                            "start_line": 4,
                            "end_line": 5,
                            "note": "ResearchSession is defined in models.py.",
                            "confidence": 0.9,
                            "category": "definition",
                        },
                    )
                ]
            ),
            LLMResponse(
                content=("ResearchSession is defined in `research/models.py:4-5`.")
            ),
        ]
    )


@pytest.mark.django_db
def test_fake_adapter_drives_multi_step_agent_flow(fixture_repo):
    adapter = scripted_research_adapter()

    session = create_research_session(
        local_path=str(fixture_repo),
        question="Where is ResearchSession defined?",
        runner=lambda current: agent_runner.run_agent(current, adapter=adapter),
    )

    assert session.status == ResearchSession.Status.COMPLETED
    assert session.final_answer == (
        "ResearchSession is defined in `research/models.py:4-5`."
    )
    assert session.token_usage == {
        "prompt_tokens": 10,
        "completion_tokens": 3,
        "total_tokens": 13,
    }
    assert session.metadata["steps"] == 5
    assert session.metadata["max_steps"] == 8
    assert session.repository.last_analyzed_at is not None
    assert Finding.objects.get(session=session).file_path == "research/models.py"
    assert list(
        ToolCall.objects.filter(session=session).values_list("sequence", "tool_name")
    ) == [
        (1, "list_files"),
        (2, "search_code"),
        (3, "read_file"),
        (4, "save_finding"),
    ]
    assert len(adapter.calls) == 5
    assert adapter.calls[1]["messages"][-1]["role"] == "tool"


@pytest.mark.django_db
def test_database_recall_tools_return_prior_sessions_and_findings(fixture_repo):
    normalized_identifier, canonical_path = normalize_local_path(str(fixture_repo))
    repository = Repository.objects.create(
        source_type=Repository.SourceType.LOCAL,
        local_path=canonical_path,
        normalized_identifier=normalized_identifier,
        name="fixture-repo",
    )
    prior = ResearchSession.objects.create(
        repository=repository,
        question="Prior question?",
        status=ResearchSession.Status.COMPLETED,
        final_answer="Prior answer with useful context.",
    )
    Finding.objects.create(
        session=prior,
        file_path="research/repository_tools.py",
        start_line=1,
        end_line=2,
        note="Prior finding note.",
        confidence=0.8,
        category="prior",
    )
    adapter = FakeLLMAdapter(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="list_past_sessions",
                        arguments={"limit": 5},
                    )
                ]
            ),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_2",
                        name="get_previous_findings",
                        arguments={"limit": 5},
                    )
                ]
            ),
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_3",
                        name="read_file",
                        arguments={"path": "research/repository_tools.py"},
                    )
                ]
            ),
            LLMResponse(
                content=(
                    "Prior context was checked and verified in "
                    "`research/repository_tools.py:1`."
                )
            ),
        ]
    )

    current = create_research_session(
        local_path=str(fixture_repo),
        question="Use prior context?",
        runner=lambda session: agent_runner.run_agent(session, adapter=adapter),
    )

    assert current.repository == repository
    assert current.status == ResearchSession.Status.COMPLETED
    calls = list(ToolCall.objects.filter(session=current))
    assert [call.tool_name for call in calls] == [
        "list_past_sessions",
        "get_previous_findings",
        "read_file",
    ]
    assert calls[0].result["sessions"][0]["id"] == prior.id
    assert calls[1].result["findings"][0]["file_path"] == (
        "research/repository_tools.py"
    )


@pytest.mark.django_db
def test_max_step_limit_fails_session(fixture_repo):
    adapter = FakeLLMAdapter(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="list_files",
                        arguments={"pattern": "*.md"},
                    )
                ]
            )
        ]
    )

    session = create_research_session(
        local_path=str(fixture_repo),
        question="Never finish.",
        runner=lambda current: agent_runner.run_agent(
            current,
            adapter=adapter,
            max_steps=1,
        ),
    )

    assert session.status == ResearchSession.Status.FAILED
    assert session.error == "Agent reached max_steps=1 without final answer."
    assert session.metadata["steps"] == 1
    assert ToolCall.objects.get(session=session).tool_name == "list_files"


@pytest.mark.django_db
def test_final_answer_without_repository_tool_use_fails_session(fixture_repo):
    adapter = FakeLLMAdapter([LLMResponse(content="No tool use, no evidence.")])

    session = create_research_session(
        local_path=str(fixture_repo),
        question="Answer without tools.",
        runner=lambda current: agent_runner.run_agent(current, adapter=adapter),
    )

    assert session.status == ResearchSession.Status.FAILED
    assert session.error == (
        "Final answer requires at least one successful repository evidence tool call."
    )
    assert session.final_answer == ""
    assert ToolCall.objects.filter(session=session).count() == 0


@pytest.mark.django_db
def test_final_answer_without_file_line_citation_fails_session(fixture_repo):
    adapter = FakeLLMAdapter(
        [
            LLMResponse(
                tool_calls=[
                    LLMToolCall(
                        id="call_1",
                        name="read_file",
                        arguments={"path": "research/models.py"},
                    )
                ]
            ),
            LLMResponse(content="ResearchSession is defined in models."),
        ]
    )

    session = create_research_session(
        local_path=str(fixture_repo),
        question="Answer without citation.",
        runner=lambda current: agent_runner.run_agent(current, adapter=adapter),
    )

    assert session.status == ResearchSession.Status.FAILED
    assert session.error == "Final answer must include at least one file/line citation."
    assert session.final_answer == ""
    assert ToolCall.objects.get(session=session).tool_name == "read_file"


@pytest.mark.django_db
@override_settings(
    LLM_PROVIDER="openai",
    OPENAI_API_KEY="",
    LLM_MODEL="gpt-4.1-mini",
    AGENT_MAX_STEPS=8,
)
def test_missing_openai_api_key_fails_session_clearly(fixture_repo):
    session = create_research_session(
        local_path=str(fixture_repo),
        question="What is this repo?",
    )

    assert session.status == ResearchSession.Status.FAILED
    assert session.error == "OPENAI_API_KEY is required for LLM_PROVIDER=openai."


@pytest.mark.django_db
def test_api_endpoint_uses_real_agent_runner_with_patched_adapter(
    monkeypatch,
    fixture_repo,
):
    adapter = scripted_research_adapter()
    monkeypatch.setattr(agent_runner, "build_llm_adapter", lambda: adapter)

    response = APIClient().post(
        "/api/research-sessions/",
        {
            "local_path": str(fixture_repo),
            "question": "Where is ResearchSession defined?",
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.data["status"] == ResearchSession.Status.COMPLETED
    assert response.data["final_answer"] == (
        "ResearchSession is defined in `research/models.py:4-5`."
    )
    assert [item["tool_name"] for item in response.data["tool_calls"]] == [
        "list_files",
        "search_code",
        "read_file",
        "save_finding",
    ]
