"""WSGI config for job_dhundo project."""
import os
import subprocess
import sys
from pathlib import Path

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'job_dhundo.settings')
application = get_wsgi_application()


def _bootstrap_vercel_db() -> None:
    """Ensure schema and seed rows exist on Vercel cold start (Postgres or ephemeral /tmp SQLite)."""
    if not (os.getenv('VERCEL') or os.getenv('VERCEL_ENV')):
        return
    if os.getenv('DATABASE_URL', '').strip():
        try:
            from django.db import connection

            existing = connection.introspection.table_names()
            needs_url_migration = False
            if 'jobs_trackedjob' in existing:
                with connection.cursor() as cur:
                    cur.execute(
                        "SELECT data_type FROM information_schema.columns "
                        "WHERE table_name = 'jobs_trackedjob' AND column_name = 'apply_url'"
                    )
                    row = cur.fetchone()
                    needs_url_migration = bool(row and row[0] == 'character varying')
            connection.close()
            if 'jobs_trackedjob' in existing and 'jobs_searchcache' in existing and 'jobs_useremailaccount' in existing and not needs_url_migration:
                return
            unpooled = os.getenv('DATABASE_URL_UNPOOLED', '').strip()
            env = {**os.environ, 'DATABASE_URL': unpooled} if unpooled else dict(os.environ)
            base_dir = Path(__file__).resolve().parent.parent
            manage_py = str(base_dir / 'manage.py')
            subprocess.run(
                [sys.executable, manage_py, 'migrate', '--noinput'],
                env=env,
                cwd=str(base_dir),
                check=True,
            )
            if 'jobs_trackedjob' not in existing:
                subprocess.run(
                    [sys.executable, manage_py, 'seed_jobs'],
                    env=env,
                    cwd=str(base_dir),
                    check=True,
                )
        except Exception as exc:
            print(f'[job_dhundo] Vercel Postgres bootstrap failed: {exc}', file=sys.stderr)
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


_bootstrap_vercel_db()
