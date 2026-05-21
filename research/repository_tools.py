"""Repository exploration tools used by the research agent."""

from __future__ import annotations

import fnmatch
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from research.models import Repository, ResearchSession, ToolCall


class RepositoryToolError(Exception):
    """Controlled error raised by repository exploration tools."""

    def __init__(self, message: str, *, code: str = "repository_tool_error"):
        super().__init__(message)
        self.message = message
        self.code = code

    def as_dict(self) -> dict[str, str]:
        return {"error": self.code, "message": self.message}


class RepositoryTools:
    """Safe repository exploration tools for a persisted research session."""

    LIST_FILES_LIMIT = 500
    SEARCH_MATCH_LIMIT = 50
    READ_LINE_LIMIT = 200
    READ_CONTENT_LIMIT = 40 * 1024
    SEARCH_FILE_SIZE_LIMIT = 1024 * 1024
    SNIPPET_LIMIT = 300
    GIT_CLONE_TIMEOUT_SECONDS = 120

    EXCLUDED_DIRS = {
        ".git",
        ".hg",
        ".svn",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".tox",
        ".venv",
        "venv",
        "env",
        "node_modules",
        "__pycache__",
        "build",
        "dist",
        "htmlcov",
        "staticfiles",
        ".repo_cache",
    }
    EXCLUDED_FILE_SUFFIXES = {
        ".pyc",
        ".pyo",
        ".so",
        ".dll",
        ".exe",
        ".bin",
        ".zip",
        ".tar",
        ".gz",
        ".7z",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".pdf",
        ".sqlite3",
        ".db",
    }

    def __init__(self, session: ResearchSession):
        self.session = session
        self.repository = session.repository
        self._workspace_root: Path | None = None

    def resolve_workspace(self) -> Path:
        """Resolve the session repository to a readable local directory."""
        if self._workspace_root is not None:
            return self._workspace_root

        if self.repository.source_type == Repository.SourceType.LOCAL:
            root = Path(self.repository.local_path).expanduser().resolve(strict=False)
            if not root.exists() or not root.is_dir():
                raise RepositoryToolError(
                    "Local repository path does not exist or is not a directory.",
                    code="workspace_not_found",
                )
        elif self.repository.source_type == Repository.SourceType.GITHUB:
            root = self._resolve_github_workspace()
        else:
            raise RepositoryToolError(
                f"Unsupported repository source type: {self.repository.source_type}",
                code="unsupported_repository_source",
            )

        self._workspace_root = root
        return root

    def list_files(self, path: str = "", pattern: str | None = None) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            root = self.resolve_workspace()
            search_root = self._resolve_inside_root(path or "", must_be_dir=True)
            root_label = self._relative_path(search_root, root)
            files: list[dict[str, Any]] = []
            truncated = False

            for file_path in self._iter_files(search_root):
                relative_path = self._relative_path(file_path, root)
                if pattern and not self._matches_pattern(relative_path, pattern):
                    continue

                if len(files) >= self.LIST_FILES_LIMIT:
                    truncated = True
                    break

                files.append(
                    {
                        "path": relative_path,
                        "size": self._safe_file_size(file_path),
                        "extension": file_path.suffix,
                    }
                )

            return {
                "root": root_label,
                "pattern": pattern,
                "count": len(files),
                "truncated": truncated,
                "limit": self.LIST_FILES_LIMIT,
                "files": files,
            }

        return self._run_logged(
            "list_files",
            {"path": path, "pattern": pattern},
            run,
            lambda result: (
                f"Listed {result['count']} files"
                f"{' with truncation' if result['truncated'] else ''}."
            ),
        )

    def search_code(self, query: str, path: str | None = None) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if not query:
                raise RepositoryToolError(
                    "Search query cannot be blank.",
                    code="blank_query",
                )

            root = self.resolve_workspace()
            search_root = self._resolve_inside_root(path or "", must_be_dir=True)
            matches: list[dict[str, Any]] = []
            truncated = False
            skipped_large_files = 0

            for file_path in self._iter_files(search_root):
                if self._safe_file_size(file_path) > self.SEARCH_FILE_SIZE_LIMIT:
                    skipped_large_files += 1
                    continue
                if self._is_binary_file(file_path):
                    continue

                try:
                    with file_path.open(
                        "r",
                        encoding="utf-8",
                        errors="replace",
                    ) as handle:
                        for line_number, line in enumerate(handle, start=1):
                            if query not in line:
                                continue
                            if len(matches) >= self.SEARCH_MATCH_LIMIT:
                                truncated = True
                                break
                            matches.append(
                                {
                                    "path": self._relative_path(file_path, root),
                                    "line": line_number,
                                    "snippet": self._truncate_text(line.strip()),
                                }
                            )
                    if truncated:
                        break
                except OSError:
                    continue

            return {
                "query": query,
                "path": path,
                "count": len(matches),
                "truncated": truncated,
                "limit": self.SEARCH_MATCH_LIMIT,
                "skipped_large_files": skipped_large_files,
                "matches": matches,
            }

        return self._run_logged(
            "search_code",
            {"query": query, "path": path},
            run,
            lambda result: (
                f"Found {result['count']} matches"
                f"{' with truncation' if result['truncated'] else ''}."
            ),
        )

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
    ) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            if not path:
                raise RepositoryToolError(
                    "File path cannot be blank.",
                    code="blank_path",
                )
            if start_line is not None and start_line < 1:
                raise RepositoryToolError(
                    "start_line must be greater than or equal to 1.",
                    code="invalid_line_range",
                )
            if end_line is not None and end_line < 1:
                raise RepositoryToolError(
                    "end_line must be greater than or equal to 1.",
                    code="invalid_line_range",
                )
            if start_line and end_line and end_line < start_line:
                raise RepositoryToolError(
                    "end_line must be greater than or equal to start_line.",
                    code="invalid_line_range",
                )

            root = self.resolve_workspace()
            file_path = self._resolve_inside_root(path, must_be_file=True)
            if self._is_binary_file(file_path):
                raise RepositoryToolError(
                    "File appears to be binary.",
                    code="binary_file",
                )

            first_line = start_line or 1
            last_line = end_line
            content: list[dict[str, Any]] = []
            bytes_used = 0
            truncated = False
            emitted_end_line = first_line - 1

            with file_path.open("r", encoding="utf-8", errors="replace") as handle:
                for line_number, line in enumerate(handle, start=1):
                    if line_number < first_line:
                        continue
                    if last_line is not None and line_number > last_line:
                        break
                    if len(content) >= self.READ_LINE_LIMIT:
                        truncated = True
                        break

                    text = line.rstrip("\n\r")
                    text_bytes = len(text.encode("utf-8", errors="replace"))
                    if content and bytes_used + text_bytes > self.READ_CONTENT_LIMIT:
                        truncated = True
                        break
                    if text_bytes > self.READ_CONTENT_LIMIT:
                        text = self._truncate_text(text, self.READ_CONTENT_LIMIT)
                        text_bytes = len(text.encode("utf-8", errors="replace"))
                        truncated = True

                    content.append({"line": line_number, "text": text})
                    bytes_used += text_bytes
                    emitted_end_line = line_number

                    if truncated:
                        break

            return {
                "path": self._relative_path(file_path, root),
                "start_line": first_line,
                "end_line": emitted_end_line if content else None,
                "requested_end_line": end_line,
                "truncated": truncated,
                "line_limit": self.READ_LINE_LIMIT,
                "content_limit_bytes": self.READ_CONTENT_LIMIT,
                "content": content,
            }

        return self._run_logged(
            "read_file",
            {"path": path, "start_line": start_line, "end_line": end_line},
            run,
            lambda result: (
                f"Read {len(result['content'])} lines from {result['path']}"
                f"{' with truncation' if result['truncated'] else ''}."
            ),
        )

    def _resolve_github_workspace(self) -> Path:
        cache_path = self._github_cache_path()
        if not cache_path.exists():
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                subprocess.run(
                    [
                        "git",
                        "clone",
                        "--depth",
                        "1",
                        self.repository.url,
                        str(cache_path),
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=self.GIT_CLONE_TIMEOUT_SECONDS,
                )
            except FileNotFoundError as exc:
                raise RepositoryToolError(
                    "Git executable was not found.",
                    code="git_not_found",
                ) from exc
            except subprocess.TimeoutExpired as exc:
                raise RepositoryToolError(
                    "Git clone timed out.",
                    code="git_clone_timeout",
                ) from exc
            except subprocess.CalledProcessError as exc:
                detail = (exc.stderr or exc.stdout or "").strip()
                message = "Git clone failed."
                if detail:
                    message = f"{message} {self._truncate_text(detail)}"
                raise RepositoryToolError(message, code="git_clone_failed") from exc
        if not cache_path.exists() or not cache_path.is_dir():
            raise RepositoryToolError(
                "Cached GitHub repository path does not exist or is not a directory.",
                code="workspace_not_found",
            )
        return cache_path.resolve(strict=False)

    def _github_cache_path(self) -> Path:
        cache_name = self.repository.normalized_identifier.replace("/", "__")
        return (settings.BASE_DIR / ".repo_cache" / cache_name).resolve(strict=False)

    def _resolve_inside_root(
        self,
        relative_path: str,
        *,
        must_be_dir: bool = False,
        must_be_file: bool = False,
    ) -> Path:
        root = self.resolve_workspace()
        candidate = (root / relative_path).resolve(strict=False)
        if not self._is_relative_to(candidate, root):
            raise RepositoryToolError(
                "Path escapes the repository root.",
                code="path_traversal",
            )
        if self._contains_excluded_part(candidate, root):
            raise RepositoryToolError(
                "Path points inside an excluded directory.",
                code="excluded_path",
            )
        if must_be_dir and (not candidate.exists() or not candidate.is_dir()):
            raise RepositoryToolError(
                "Path does not exist or is not a directory.",
                code="path_not_found",
            )
        if must_be_file and (not candidate.exists() or not candidate.is_file()):
            raise RepositoryToolError(
                "Path does not exist or is not a file.",
                code="path_not_found",
            )
        return candidate

    def _iter_files(self, root: Path):
        workspace_root = self.resolve_workspace()
        for current_root, dir_names, file_names in os.walk(root):
            current_path = Path(current_root)
            dir_names[:] = sorted(
                name
                for name in dir_names
                if name not in self.EXCLUDED_DIRS
                and not (current_path / name).is_symlink()
            )
            for file_name in sorted(file_names):
                file_path = current_path / file_name
                safe_path = self._safe_file_path(file_path, workspace_root)
                if safe_path is None:
                    continue
                if self._should_skip_file(safe_path):
                    continue
                yield safe_path

    def _safe_file_path(self, file_path: Path, root: Path) -> Path | None:
        try:
            if file_path.is_symlink() or not file_path.is_file():
                return None
            resolved = file_path.resolve(strict=True)
        except OSError:
            return None
        if not self._is_relative_to(resolved, root):
            return None
        if self._contains_excluded_part(resolved, root):
            return None
        return resolved

    def _safe_file_size(self, file_path: Path) -> int:
        try:
            return file_path.stat().st_size
        except OSError as exc:
            raise RepositoryToolError(
                "Could not read file metadata.",
                code="file_metadata_error",
            ) from exc

    def _should_skip_file(self, file_path: Path) -> bool:
        if file_path.name in self.EXCLUDED_DIRS:
            return True
        return file_path.suffix.lower() in self.EXCLUDED_FILE_SUFFIXES

    def _matches_pattern(self, relative_path: str, pattern: str) -> bool:
        normalized_pattern = pattern.replace("\\", "/")
        variants = {normalized_pattern}
        if "/**/" in normalized_pattern:
            variants.add(normalized_pattern.replace("/**/", "/"))
        if normalized_pattern.startswith("**/"):
            variants.add(normalized_pattern[3:])
        return any(fnmatch.fnmatch(relative_path, variant) for variant in variants)

    def _contains_excluded_part(self, path: Path, root: Path) -> bool:
        relative = path.relative_to(root)
        return any(part in self.EXCLUDED_DIRS for part in relative.parts)

    def _relative_path(self, path: Path, root: Path) -> str:
        relative = path.relative_to(root)
        if str(relative) == ".":
            return ""
        return relative.as_posix()

    def _is_binary_file(self, file_path: Path) -> bool:
        try:
            with file_path.open("rb") as handle:
                chunk = handle.read(1024)
        except OSError:
            return True
        return b"\0" in chunk

    def _truncate_text(self, value: str, limit: int | None = None) -> str:
        max_length = limit or self.SNIPPET_LIMIT
        if len(value) <= max_length:
            return value
        return value[: max_length - 3] + "..."

    def _run_logged(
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
        except RepositoryToolError as exc:
            result = exc.as_dict()
            status = ToolCall.Status.ERROR
            output_summary = exc.message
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
        except Exception as exc:
            result = {
                "error": "unexpected_tool_error",
                "message": self._truncate_text(str(exc) or exc.__class__.__name__),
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

    def _elapsed_ms(self, start: float) -> int:
        return max(0, int((time.perf_counter() - start) * 1000))

    def _is_relative_to(self, path: Path, root: Path) -> bool:
        try:
            path.relative_to(root)
        except ValueError:
            return False
        return True
