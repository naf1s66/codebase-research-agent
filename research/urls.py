"""URL routes for the research API."""

from django.urls import path

from research import views

urlpatterns = [
    path(
        "research-sessions/",
        views.ResearchSessionListCreateView.as_view(),
        name="research-session-list",
    ),
    path(
        "research-sessions/<int:pk>/",
        views.ResearchSessionDetailView.as_view(),
        name="research-session-detail",
    ),
    path(
        "repositories/",
        views.RepositoryListView.as_view(),
        name="repository-list",
    ),
    path(
        "repositories/<int:pk>/sessions/",
        views.RepositorySessionListView.as_view(),
        name="repository-session-list",
    ),
]
