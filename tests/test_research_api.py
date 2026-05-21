import pytest
from rest_framework.test import APIClient

from research import views
from research.models import Finding, Repository, ResearchSession, ToolCall


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def fake_runner(monkeypatch):
    calls = []

    def runner(session):
        calls.append(session.id)
        Finding.objects.create(
            session=session,
            file_path="research/models.py",
            start_line=1,
            end_line=10,
            note="Fake finding for API tests.",
            confidence=0.8,
            category="summary",
        )
        ToolCall.objects.create(
            session=session,
            sequence=1,
            tool_name="fake_runner",
            arguments={"question": session.question},
            result={"ok": True},
            output_summary="Fake runner completed.",
            status=ToolCall.Status.SUCCESS,
            duration_ms=1,
        )
        session.final_answer = "Fake answer."
        session.save(update_fields=["final_answer", "updated_at"])

    monkeypatch.setattr(views, "get_runner", lambda: runner)
    return calls


@pytest.mark.django_db
def test_start_session_creates_and_reuses_repository(api_client, fake_runner):
    first_response = api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/Owner/Repo.git",
            "question": "Where does the app start?",
        },
        format="json",
    )
    second_response = api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/owner/repo",
            "question": "Where are models defined?",
        },
        format="json",
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201
    assert Repository.objects.count() == 1
    repository = Repository.objects.get()
    assert repository.source_type == Repository.SourceType.GITHUB
    assert repository.normalized_identifier == "github.com/owner/repo"
    assert repository.name == "owner/repo"
    assert repository.last_analyzed_at is not None
    assert ResearchSession.objects.count() == 2


@pytest.mark.django_db
def test_start_endpoint_calls_runner_boundary(api_client, fake_runner):
    response = api_client.post(
        "/api/research-sessions/",
        {
            "local_path": "T:/Personal/codebase-research-agent",
            "question": "Summarize the project.",
        },
        format="json",
    )

    assert response.status_code == 201
    session = ResearchSession.objects.get()
    assert fake_runner == [session.id]
    assert response.data["status"] == ResearchSession.Status.COMPLETED
    assert response.data["final_answer"] == "Fake answer."


@pytest.mark.django_db
def test_local_path_repository_identity_uses_resolved_path(api_client, fake_runner):
    first_response = api_client.post(
        "/api/research-sessions/",
        {
            "local_path": ".",
            "question": "Summarize this checkout.",
        },
        format="json",
    )
    second_response = api_client.post(
        "/api/research-sessions/",
        {
            "local_path": "T:/Personal/codebase-research-agent",
            "question": "Summarize this checkout again.",
        },
        format="json",
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201
    assert Repository.objects.count() == 1
    assert Repository.objects.get().source_type == Repository.SourceType.LOCAL


@pytest.mark.django_db
def test_retrieve_session_includes_findings_and_tool_calls(api_client, fake_runner):
    create_response = api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/openai/example",
            "question": "What is important?",
        },
        format="json",
    )

    response = api_client.get(
        f"/api/research-sessions/{create_response.data['id']}/",
        format="json",
    )

    assert response.status_code == 200
    assert response.data["repository"]["name"] == "openai/example"
    assert response.data["findings"][0]["file_path"] == "research/models.py"
    assert response.data["findings"][0]["category"] == "summary"
    assert response.data["tool_calls"][0]["tool_name"] == "fake_runner"
    assert response.data["tool_calls"][0]["status"] == ToolCall.Status.SUCCESS


@pytest.mark.django_db
def test_repository_sessions_endpoint_lists_prior_sessions(api_client, fake_runner):
    api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/openai/example",
            "question": "First question?",
        },
        format="json",
    )
    api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/openai/example.git",
            "question": "Second question?",
        },
        format="json",
    )

    repository = Repository.objects.get()
    response = api_client.get(f"/api/repositories/{repository.id}/sessions/")

    assert response.status_code == 200
    assert len(response.data) == 2
    assert {item["question"] for item in response.data} == {
        "First question?",
        "Second question?",
    }


@pytest.mark.django_db
def test_repository_list_can_filter_by_url(api_client, fake_runner):
    api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/openai/example.git",
            "question": "Question?",
        },
        format="json",
    )

    response = api_client.get(
        "/api/repositories/",
        {"url": "https://github.com/OpenAI/Example"},
    )

    assert response.status_code == 200
    assert len(response.data) == 1
    assert response.data[0]["normalized_identifier"] == "github.com/openai/example"


@pytest.mark.django_db
def test_start_session_rejects_both_repo_url_and_local_path(api_client):
    response = api_client.post(
        "/api/research-sessions/",
        {
            "repo_url": "https://github.com/openai/example",
            "local_path": "T:/Personal/codebase-research-agent",
            "question": "Invalid?",
        },
        format="json",
    )

    assert response.status_code == 400
    assert "Provide exactly one" in str(response.data)


@pytest.mark.django_db
def test_start_session_rejects_missing_repo_url_and_local_path(api_client):
    response = api_client.post(
        "/api/research-sessions/",
        {"question": "Invalid?"},
        format="json",
    )

    assert response.status_code == 400
    assert "Provide exactly one" in str(response.data)
