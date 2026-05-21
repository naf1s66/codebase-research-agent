"""WSGI config for the research_agent project."""

import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "research_agent.settings")

application = get_wsgi_application()
