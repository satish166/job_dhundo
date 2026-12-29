import json
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from jobs.models import TrackedJob, UserProfile


class Command(BaseCommand):
    help = 'Clean any legacy dummy jobs and optionally seed non-empty seed-jobs.json entries.'

    def handle(self, *args, **options):
        deleted_count, _ = TrackedJob.objects.filter(
            dedupe_key__startswith='dummy-'
        ).delete()
        if deleted_count:
            self.stdout.write(f'Removed {deleted_count} dummy job row(s).')

        owner_name = os.getenv('DEFAULT_PROFILE_NAME', '').strip()
        owner_email = os.getenv('DEFAULT_PROFILE_EMAIL', '').strip()
        owner_phone = os.getenv('DEFAULT_PROFILE_PHONE', '').strip()
        owner_resume = os.getenv('DEFAULT_RESUME_URL', '').strip()
        if owner_name or owner_email:
            profile, created = UserProfile.objects.get_or_create(
                pk=1,
                defaults={
                    'full_name': owner_name or 'Owner',
                    'email': owner_email,
                    'phone': owner_phone,
                    'resume_url': owner_resume,
                },
            )
            if created:
                self.stdout.write(self.style.SUCCESS(f'Created owner profile: {profile}'))

        seed_path = Path(settings.BASE_DIR) / 'data' / 'seed-jobs.json'
        if not seed_path.exists():
            self.stdout.write('data/seed-jobs.json not found — skipping seed.')
            return

        rows = json.loads(seed_path.read_text(encoding='utf-8') or '[]')
        inserted = 0
        for row in rows:
            dk = str(row.get('dedupe_key') or '').lower().strip()
            if not dk or dk.startswith('dummy-'):
                continue
            _, was_created = TrackedJob.objects.get_or_create(
                dedupe_key=dk,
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

        self.stdout.write(
            self.style.SUCCESS(f'Seed check complete. Added {inserted} new job(s). Total: {TrackedJob.objects.count()}')
        )
