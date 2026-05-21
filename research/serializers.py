"""DRF serializers for the research API."""

from rest_framework import serializers

from research.models import Finding, Repository, ResearchSession, ToolCall


class StartResearchSessionSerializer(serializers.Serializer):
    repo_url = serializers.CharField(required=False, allow_blank=False)
    local_path = serializers.CharField(required=False, allow_blank=False)
    question = serializers.CharField(allow_blank=False)

    def validate(self, attrs):
        repo_url = attrs.get("repo_url")
        local_path = attrs.get("local_path")
        if bool(repo_url) == bool(local_path):
            raise serializers.ValidationError(
                "Provide exactly one of repo_url or local_path."
            )
        return attrs


class RepositorySummarySerializer(serializers.ModelSerializer):
    class Meta:
        model = Repository
        fields = [
            "id",
            "source_type",
            "url",
            "local_path",
            "normalized_identifier",
            "name",
            "last_analyzed_at",
            "created_at",
            "updated_at",
        ]


class FindingSerializer(serializers.ModelSerializer):
    class Meta:
        model = Finding
        fields = [
            "id",
            "file_path",
            "start_line",
            "end_line",
            "note",
            "confidence",
            "category",
            "created_at",
            "updated_at",
        ]


class ToolCallSerializer(serializers.ModelSerializer):
    class Meta:
        model = ToolCall
        fields = [
            "id",
            "sequence",
            "tool_name",
            "arguments",
            "result",
            "output_summary",
            "status",
            "duration_ms",
            "started_at",
            "completed_at",
            "created_at",
        ]


class ResearchSessionDetailSerializer(serializers.ModelSerializer):
    repository = RepositorySummarySerializer(read_only=True)
    findings = FindingSerializer(many=True, read_only=True)
    tool_calls = ToolCallSerializer(many=True, read_only=True)

    class Meta:
        model = ResearchSession
        fields = [
            "id",
            "repository",
            "question",
            "status",
            "final_answer",
            "error",
            "token_usage",
            "metadata",
            "findings",
            "tool_calls",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        ]


class ResearchSessionListSerializer(serializers.ModelSerializer):
    repository = RepositorySummarySerializer(read_only=True)

    class Meta:
        model = ResearchSession
        fields = [
            "id",
            "repository",
            "question",
            "status",
            "final_answer",
            "error",
            "started_at",
            "completed_at",
            "created_at",
            "updated_at",
        ]
