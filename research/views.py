"""API views for the research app."""

from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from research import services
from research.models import Repository, ResearchSession
from research.serializers import (
    RepositorySummarySerializer,
    ResearchSessionDetailSerializer,
    ResearchSessionListSerializer,
    StartResearchSessionSerializer,
)


def get_runner():
    return services.placeholder_runner


class ResearchSessionListCreateView(APIView):
    def post(self, request):
        serializer = StartResearchSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data

        try:
            session = services.create_research_session(
                question=validated["question"],
                repo_url=validated.get("repo_url"),
                local_path=validated.get("local_path"),
                runner=get_runner(),
            )
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        output = ResearchSessionDetailSerializer(session)
        return Response(output.data, status=status.HTTP_201_CREATED)


class ResearchSessionDetailView(generics.RetrieveAPIView):
    serializer_class = ResearchSessionDetailSerializer

    def get_queryset(self):
        return ResearchSession.objects.select_related("repository").prefetch_related(
            "findings",
            "tool_calls",
        )


class RepositoryListView(generics.ListAPIView):
    serializer_class = RepositorySummarySerializer

    def get_queryset(self):
        queryset = Repository.objects.all()
        repo_url = self.request.query_params.get("url")
        local_path = self.request.query_params.get("local_path")

        if repo_url and local_path:
            raise ValidationError("Filter by either url or local_path, not both.")

        if repo_url:
            try:
                normalized_identifier, _ = services.normalize_github_url(repo_url)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            queryset = queryset.filter(
                source_type=Repository.SourceType.GITHUB,
                normalized_identifier=normalized_identifier,
            )

        if local_path:
            try:
                normalized_identifier, _ = services.normalize_local_path(local_path)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            queryset = queryset.filter(
                source_type=Repository.SourceType.LOCAL,
                normalized_identifier=normalized_identifier,
            )

        return queryset


class RepositorySessionListView(generics.ListAPIView):
    serializer_class = ResearchSessionListSerializer

    def get_queryset(self):
        return (
            ResearchSession.objects.select_related("repository")
            .filter(repository_id=self.kwargs["pk"])
            .prefetch_related("findings", "tool_calls")
        )
