from io import StringIO

import pytest
from django.core.management import call_command
from django.test import override_settings
from rest_framework.test import APIClient

from research.management.commands.run_sample_research import DEMO_REPO_RELATIVE_PATH
from research.models import Finding, Repository, ResearchSession, ToolCall


@pytest.mark.django_db
def test_run_sample_research_demo_creates_real_agent_records(tmp_path):
    output = StringIO()

    with override_settings(BASE_DIR=tmp_path):
        call_command("run_sample_research", "--demo", "--reset", stdout=output)

    session = ResearchSession.objects.get()
    assert session.status == ResearchSession.Status.COMPLETED
    assert session.final_answer == (
        "Retry logic is implemented in `app/tasks.py:5-11`. "
        "The function retries only failed jobs that have not reached the "
        "configured attempt limit."
    )
    assert session.repository.source_type == Repository.SourceType.LOCAL
    assert (tmp_path / DEMO_REPO_RELATIVE_PATH / "app" / "tasks.py").exists()
    assert Finding.objects.get(session=session).file_path == "app/tasks.py"
    assert list(
        ToolCall.objects.filter(session=session).values_list("sequence", "tool_name")
    ) == [
        (1, "list_files"),
        (2, "search_code"),
        (3, "read_file"),
        (4, "save_finding"),
    ]
    assert "Session ID:" in output.getvalue()


@pytest.mark.django_db
def test_run_sample_research_reset_only_removes_demo_records(tmp_path):
    other_repo = Repository.objects.create(
        source_type=Repository.SourceType.LOCAL,
        local_path=str(tmp_path / "other"),
        normalized_identifier=str(tmp_path / "other"),
        name="other",
    )
    ResearchSession.objects.create(
        repository=other_repo,
        question="Keep this?",
        status=ResearchSession.Status.COMPLETED,
    )

    with override_settings(BASE_DIR=tmp_path):
        call_command("run_sample_research", "--demo")
        call_command("run_sample_research", "--demo", "--reset")

    assert ResearchSession.objects.filter(repository=other_repo).count() == 1
    demo_repositories = Repository.objects.exclude(id=other_repo.id)
    assert demo_repositories.count() == 1
    assert (
        ResearchSession.objects.filter(repository=demo_repositories.get()).count()
        == 1
    )


@pytest.mark.django_db
@override_settings(LLM_PROVIDER="demo")
def test_demo_provider_completes_api_research_session(tmp_path, settings):
    settings.BASE_DIR = tmp_path
    call_command("run_sample_research", "--demo", "--reset", stdout=StringIO())
    demo_repo_path = tmp_path / DEMO_REPO_RELATIVE_PATH

    response = APIClient().post(
        "/api/research-sessions/",
        {
            "local_path": str(demo_repo_path),
            "question": "Where is retry logic implemented?",
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.data["status"] == ResearchSession.Status.COMPLETED
    assert response.data["final_answer"].startswith("Retry logic is implemented")
    assert [item["tool_name"] for item in response.data["tool_calls"]] == [
        "list_files",
        "search_code",
        "read_file",
        "save_finding",
    ]
