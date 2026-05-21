"""Admin registrations for the research app."""

from django.contrib import admin

from research.models import Finding, Repository, ResearchSession, ToolCall


class FindingInline(admin.TabularInline):
    model = Finding
    extra = 0
    fields = ("file_path", "start_line", "end_line", "category", "confidence", "note")
    readonly_fields = ()


class ToolCallInline(admin.TabularInline):
    model = ToolCall
    extra = 0
    fields = (
        "sequence",
        "tool_name",
        "status",
        "duration_ms",
        "output_summary",
        "created_at",
    )
    readonly_fields = ("created_at",)


@admin.register(Repository)
class RepositoryAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "source_type",
        "normalized_identifier",
        "last_analyzed_at",
        "created_at",
    )
    list_filter = ("source_type", "created_at", "last_analyzed_at")
    search_fields = ("name", "url", "local_path", "normalized_identifier")
    ordering = ("name",)


@admin.register(ResearchSession)
class ResearchSessionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "repository",
        "short_question",
        "status",
        "has_answer",
        "created_at",
        "completed_at",
    )
    list_filter = ("status", "created_at", "completed_at")
    search_fields = ("question", "final_answer", "error", "repository__name")
    ordering = ("-created_at",)
    inlines = (FindingInline, ToolCallInline)

    @admin.display(description="Question")
    def short_question(self, obj):
        return obj.question[:80]

    @admin.display(boolean=True, description="Answer")
    def has_answer(self, obj):
        return bool(obj.final_answer)


@admin.register(Finding)
class FindingAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "session",
        "file_path",
        "start_line",
        "end_line",
        "category",
        "confidence",
    )
    list_filter = ("category", "created_at")
    search_fields = (
        "file_path",
        "note",
        "session__question",
        "session__repository__name",
    )
    ordering = ("session", "file_path", "start_line")


@admin.register(ToolCall)
class ToolCallAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "session",
        "sequence",
        "tool_name",
        "status",
        "duration_ms",
        "created_at",
    )
    list_filter = ("status", "tool_name", "created_at")
    search_fields = (
        "tool_name",
        "output_summary",
        "session__question",
        "session__repository__name",
    )
    ordering = ("session", "sequence")
