"""WSGI config for job_dhundo project."""
import os
import sys
from pathlib import Path

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'job_dhundo.settings')
application = get_wsgi_application()


def _bootstrap_vercel_sqlite() -> None:
    """Initialize ephemeral /tmp SQLite on Vercel cold start when DATABASE_URL is unset."""
    if not (os.getenv('VERCEL') or os.getenv('VERCEL_ENV')):
        return
    if os.getenv('DATABASE_URL', '').strip():
        return
    db_path = Path('/tmp/db.sqlite3')
    marker_path = Path('/tmp/.job_dhundo_db_ready')
    if db_path.exists() and marker_path.exists():
        return
    try:
        from django.core.management import call_command

        call_command('migrate', '--noinput', verbosity=0)
        call_command('seed_jobs', verbosity=0)
        marker_path.touch()
    except Exception as exc:
        print(f'[job_dhundo] Vercel SQLite bootstrap failed: {exc}', file=sys.stderr)


_bootstrap_vercel_sqlite()
