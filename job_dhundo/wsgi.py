"""WSGI config for job_dhundo project."""
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'job_dhundo.settings')
application = get_wsgi_application()
