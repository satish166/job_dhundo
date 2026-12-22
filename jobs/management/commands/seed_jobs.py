import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from jobs.models import TrackedJob, UserProfile


class Command(BaseCommand):
    help = 'Seed default candidate profile and real job_hunt_log rows into SQLite.'

    def handle(self, *args, **options):
        profile, created = UserProfile.objects.get_or_create(
            pk=1,
            defaults={
                'full_name': os.getenv('DEFAULT_PROFILE_NAME', '').strip() or 'Your Name',
                'email': os.getenv('DEFAULT_PROFILE_EMAIL', '').strip(),
                'phone': os.getenv('DEFAULT_PROFILE_PHONE', '').strip(),
                'resume_url': os.getenv('DEFAULT_RESUME_URL', '').strip(),
            },
        )
        if created:
            self.stdout.write(self.style.SUCCESS(f'Created default profile: {profile}'))
        else:
            self.stdout.write(f'Profile already exists: {profile}')

        seed_path = Path(settings.BASE_DIR) / 'data' / 'seed-jobs.json'
        if not seed_path.exists():
            self.stdout.write(self.style.WARNING('data/seed-jobs.json not found — skipping job seed.'))
            return

        rows = json.loads(seed_path.read_text(encoding='utf-8'))
        inserted = 0
        for row in rows:
            _, was_created = TrackedJob.objects.get_or_create(
                dedupe_key=row['dedupe_key'].lower().strip(),
                defaults={
                    'title': row.get('title', 'Untitled'),
                    'company': row.get('company', 'Unknown'),
                    'job_location': row.get('job_location', ''),
                    'apply_url': row.get('apply_url', ''),
                    'apply_email': row.get('apply_email', ''),
                    'apply_phone': row.get('apply_phone', '') or '',
                    'source': row.get('source', 'n8n'),
                    'score': int(row.get('score') or 0),
                    'status': row.get('status', 'saved'),
                    'reason': row.get('reason', ''),
                    'run_date': row.get('run_date', ''),
                    'followup_due': row.get('followup_due', ''),
                },
            )
            if was_created:
                inserted += 1

        self.stdout.write(self.style.SUCCESS(f'Seed complete. Added {inserted} new job(s). Total: {TrackedJob.objects.count()}'))
