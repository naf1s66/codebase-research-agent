"""Persistence models for repository research sessions."""

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models


class Repository(models.Model):
    class SourceType(models.TextChoices):
        GITHUB = "github", "GitHub"
        LOCAL = "local", "Local"

    source_type = models.CharField(max_length=20, choices=SourceType.choices)
    url = models.URLField(blank=True)
    local_path = models.CharField(max_length=1024, blank=True)
    normalized_identifier = models.CharField(max_length=1024)
    name = models.CharField(max_length=255)
    last_analyzed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["source_type", "normalized_identifier"],
                name="unique_repository_identity",
            )
        ]
        indexes = [
            models.Index(fields=["url"], name="repo_url_idx"),
            models.Index(fields=["source_type", "normalized_identifier"]),
        ]
        ordering = ["name"]

    def __str__(self):
        return self.name


class ResearchSession(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        RUNNING = "running", "Running"
        COMPLETED = "completed", "Completed"
        FAILED = "failed", "Failed"

    repository = models.ForeignKey(
        Repository,
        on_delete=models.CASCADE,
        related_name="sessions",
    )
    question = models.TextField()
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.PENDING,
        db_index=True,
    )
    final_answer = models.TextField(blank=True)
    error = models.TextField(blank=True)
    token_usage = models.JSONField(default=dict, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["repository", "created_at"]),
            models.Index(fields=["status", "created_at"]),
        ]
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.repository}: {self.question[:80]}"


class Finding(models.Model):
    session = models.ForeignKey(
        ResearchSession,
        on_delete=models.CASCADE,
        related_name="findings",
    )
    file_path = models.CharField(max_length=1024)
    start_line = models.PositiveIntegerField(null=True, blank=True)
    end_line = models.PositiveIntegerField(null=True, blank=True)
    note = models.TextField()
    confidence = models.FloatField(
        default=0.0,
        validators=[MinValueValidator(0.0), MaxValueValidator(1.0)],
    )
    category = models.CharField(max_length=80, default="unknown", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=["session", "category"]),
            models.Index(fields=["file_path"]),
        ]
        ordering = ["file_path", "start_line", "id"]

    def __str__(self):
        return f"{self.file_path}: {self.category}"


class ToolCall(models.Model):
    class Status(models.TextChoices):
        SUCCESS = "success", "Success"
        ERROR = "error", "Error"

    session = models.ForeignKey(
        ResearchSession,
        on_delete=models.CASCADE,
        related_name="tool_calls",
    )
    sequence = models.PositiveIntegerField()
    tool_name = models.CharField(max_length=120)
    arguments = models.JSONField(default=dict, blank=True)
    result = models.JSONField(default=dict, blank=True)
    output_summary = models.TextField(blank=True)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.SUCCESS,
    )
    duration_ms = models.PositiveIntegerField(default=0)
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["session", "sequence"],
                name="unique_tool_call_sequence",
            )
        ]
        indexes = [
            models.Index(fields=["session", "sequence"]),
            models.Index(fields=["tool_name"]),
        ]
        ordering = ["sequence"]

    def __str__(self):
        return f"{self.sequence}: {self.tool_name}"
