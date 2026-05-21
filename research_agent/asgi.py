"""ASGI config for the research_agent project."""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "research_agent.settings")

application = get_asgi_application()
