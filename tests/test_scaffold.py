import os

from django.conf import settings
from django.test import SimpleTestCase


class ScaffoldTests(SimpleTestCase):
    def test_research_app_and_drf_are_installed(self):
        assert "research" in settings.INSTALLED_APPS
        assert "rest_framework" in settings.INSTALLED_APPS

    def test_sqlite_is_default_database_when_database_url_is_not_set(self):
        if os.environ.get("DATABASE_URL"):
            self.skipTest("DATABASE_URL is set, so SQLite default is not active.")

        assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3"
