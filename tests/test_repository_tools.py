import subprocess
from pathlib import Path

import pytest
from django.conf import settings

from research.models import Repository, ResearchSession, ToolCall
from research.repository_tools import RepositoryTools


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
    (package / "views.py").write_text(
        "def start_session():\n    return 'ResearchSession'\n",
        encoding="utf-8",
    )
    (root / "README.md").write_text("# Fixture\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "ignored.py").write_text(
        "ResearchSession\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture
def session_for_repo(fixture_repo):
    repository = Repository.objects.create(
        source_type=Repository.SourceType.LOCAL,
        local_path=str(fixture_repo),
        normalized_identifier=str(fixture_repo.resolve()),
        name="fixture-repo",
    )
    return ResearchSession.objects.create(
        repository=repository,
        question="Where is ResearchSession defined?",
    )


@pytest.mark.django_db
def test_local_workspace_resolution(session_for_repo, fixture_repo):
    tools = RepositoryTools(session_for_repo)

    assert tools.resolve_workspace() == fixture_repo.resolve()


@pytest.mark.django_db
def test_list_files_skips_excluded_directories_and_supports_glob(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    result = tools.list_files(pattern="research/**/*.py")

    assert result["truncated"] is False
    assert [file["path"] for file in result["files"]] == [
        "research/models.py",
        "research/views.py",
    ]
    assert all(".git" not in file["path"] for file in result["files"])
    assert all("node_modules" not in file["path"] for file in result["files"])


@pytest.mark.django_db
def test_list_files_supports_directory_prefix(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    result = tools.list_files(path="research", pattern="*.py")

    assert result["root"] == "research"
    assert {file["path"] for file in result["files"]} == {
        "research/models.py",
        "research/views.py",
    }


@pytest.mark.django_db
def test_path_traversal_rejection_is_logged(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    result = tools.read_file("../outside.py")

    assert result["error"] == "path_traversal"
    tool_call = ToolCall.objects.get(session=session_for_repo)
    assert tool_call.tool_name == "read_file"
    assert tool_call.status == ToolCall.Status.ERROR


@pytest.mark.django_db
def test_search_code_returns_line_numbered_matches(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    result = tools.search_code("ResearchSession")

    assert result["count"] == 2
    assert result["matches"] == [
        {
            "path": "research/models.py",
            "line": 4,
            "snippet": "class ResearchSession:",
        },
        {
            "path": "research/views.py",
            "line": 2,
            "snippet": "return 'ResearchSession'",
        },
    ]


@pytest.mark.django_db
def test_search_code_skips_symlinked_files_outside_repo(session_for_repo, fixture_repo):
    outside_file = fixture_repo.parent / "outside-secret.py"
    outside_file.write_text("ResearchSession secret\n", encoding="utf-8")
    symlink_path = fixture_repo / "linked-secret.py"
    try:
        symlink_path.symlink_to(outside_file)
    except OSError as exc:
        pytest.skip(f"Symlink creation is not available in this environment: {exc}")

    tools = RepositoryTools(session_for_repo)

    result = tools.search_code("secret")

    assert result["count"] == 0
    assert result["matches"] == []


@pytest.mark.django_db
def test_read_file_returns_bounded_line_numbered_content(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    result = tools.read_file("research/models.py", start_line=4, end_line=5)

    assert result["path"] == "research/models.py"
    assert result["start_line"] == 4
    assert result["end_line"] == 5
    assert result["truncated"] is False
    assert result["content"] == [
        {"line": 4, "text": "class ResearchSession:"},
        {"line": 5, "text": "    status = 'pending'"},
    ]


@pytest.mark.django_db
def test_tool_calls_are_logged_in_sequence(session_for_repo):
    tools = RepositoryTools(session_for_repo)

    tools.list_files(pattern="*.md")
    tools.search_code("Repository")
    tools.read_file("README.md")

    assert list(
        ToolCall.objects.filter(session=session_for_repo).values_list(
            "sequence",
            "tool_name",
            "status",
        )
    ) == [
        (1, "list_files", ToolCall.Status.SUCCESS),
        (2, "search_code", ToolCall.Status.SUCCESS),
        (3, "read_file", ToolCall.Status.SUCCESS),
    ]


@pytest.mark.django_db
def test_search_skips_large_files(session_for_repo, fixture_repo):
    large_file = fixture_repo / "large.py"
    large_file.write_text("ResearchSession\n" * 90_000, encoding="utf-8")
    tools = RepositoryTools(session_for_repo)

    result = tools.search_code("ResearchSession", path="")

    assert result["skipped_large_files"] == 1
    assert all(match["path"] != "large.py" for match in result["matches"])


@pytest.mark.django_db
def test_unexpected_tool_errors_are_logged(monkeypatch, session_for_repo):
    tools = RepositoryTools(session_for_repo)

    def fail_file_size(path):
        raise RuntimeError("stat failed")

    monkeypatch.setattr(tools, "_safe_file_size", fail_file_size)

    result = tools.list_files()

    assert result == {"error": "unexpected_tool_error", "message": "stat failed"}
    tool_call = ToolCall.objects.get(session=session_for_repo)
    assert tool_call.tool_name == "list_files"
    assert tool_call.status == ToolCall.Status.ERROR
    assert tool_call.result == result


@pytest.mark.django_db
def test_read_file_caps_lines(session_for_repo, fixture_repo):
    long_file = fixture_repo / "long.py"
    long_file.write_text(
        "\n".join(f"line {index}" for index in range(250)),
        encoding="utf-8",
    )
    tools = RepositoryTools(session_for_repo)

    result = tools.read_file("long.py")

    assert result["truncated"] is True
    assert len(result["content"]) == RepositoryTools.READ_LINE_LIMIT
    assert result["end_line"] == RepositoryTools.READ_LINE_LIMIT


@pytest.mark.django_db
def test_github_workspace_clones_to_cache_without_network(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    calls = []

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        clone_target = Path(args[-1])
        clone_target.mkdir(parents=True)
        return subprocess.CompletedProcess(args=args, returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run)
    repository = Repository.objects.create(
        source_type=Repository.SourceType.GITHUB,
        url="https://github.com/owner/repo",
        normalized_identifier="github.com/owner/repo",
        name="owner/repo",
    )
    session = ResearchSession.objects.create(
        repository=repository,
        question="Where is the entrypoint?",
    )

    workspace = RepositoryTools(session).resolve_workspace()

    assert workspace == tmp_path / ".repo_cache" / "github.com__owner__repo"
    assert calls == [
        (
            [
                "git",
                "clone",
                "--depth",
                "1",
                "https://github.com/owner/repo",
                str(workspace),
            ],
            {
                "check": True,
                "capture_output": True,
                "text": True,
                "timeout": RepositoryTools.GIT_CLONE_TIMEOUT_SECONDS,
            },
        )
    ]


@pytest.mark.django_db
def test_github_workspace_reuses_existing_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "BASE_DIR", tmp_path)
    cache_path = tmp_path / ".repo_cache" / "github.com__owner__repo"
    cache_path.mkdir(parents=True)

    def fail_run(*args, **kwargs):
        raise AssertionError("git clone should not run when cache exists")

    monkeypatch.setattr(subprocess, "run", fail_run)
    repository = Repository.objects.create(
        source_type=Repository.SourceType.GITHUB,
        url="https://github.com/owner/repo",
        normalized_identifier="github.com/owner/repo",
        name="owner/repo",
    )
    session = ResearchSession.objects.create(
        repository=repository,
        question="Where is the entrypoint?",
    )

    assert RepositoryTools(session).resolve_workspace() == cache_path
