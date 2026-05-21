from django.conf import settings
from django.test import SimpleTestCase


class ScaffoldTests(SimpleTestCase):
    def test_research_app_and_drf_are_installed(self):
        assert "research" in settings.INSTALLED_APPS
        assert "rest_framework" in settings.INSTALLED_APPS

    def test_sqlite_is_default_database(self):
        assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
