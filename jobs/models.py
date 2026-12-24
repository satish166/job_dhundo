from django.conf import settings
from django.db import models
from django.db.models import Q


class TrackedJob(models.Model):
    STATUS_CHOICES = [
        ('saved', 'Saved'),
        ('applied', 'Applied'),
        ('interview', 'Interview'),
        ('rejected', 'Rejected'),
        ('offer', 'Offer'),
    ]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='tracked_jobs',
    )
    dedupe_key = models.CharField(max_length=180, db_index=True)
    title = models.CharField(max_length=200)
    company = models.CharField(max_length=160)
    job_location = models.CharField(max_length=180, blank=True, default='')
    apply_url = models.TextField(blank=True, default='')
    apply_email = models.CharField(max_length=200, blank=True, default='')
    apply_phone = models.CharField(max_length=40, blank=True, default='', db_index=True)
    source = models.CharField(max_length=80, blank=True, default='Job Dhundo Web')
    score = models.IntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='saved', db_index=True)
    reason = models.TextField(blank=True, default='')
    run_date = models.CharField(max_length=20, blank=True, default='')
    followup_due = models.CharField(max_length=20, blank=True, default='')
    whatsapp_sent = models.BooleanField(default=False)
    whatsapp_sent_at = models.CharField(max_length=40, blank=True, default='')
    n8n_row_id = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', '-id']
        verbose_name = 'Tracked Job'
        verbose_name_plural = 'Tracked Jobs'
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'dedupe_key'],
                condition=Q(owner__isnull=False),
                name='uniq_trackedjob_owner_key',
            ),
            models.UniqueConstraint(
                fields=['dedupe_key'],
                condition=Q(owner__isnull=True),
                name='uniq_trackedjob_anon_key',
            ),
        ]

    def __str__(self) -> str:
        return f'{self.company} — {self.title} ({self.status})'

    def to_dict(self) -> dict:
        import re

        hay = f'{self.source or ""} {self.reason or ""}'.lower()
        from_gmail = bool('gmail' in hay or 'auto-imported' in hay or 'from:' in (self.reason or '').lower())
        sm = re.search(r'(?:^|[\s·])from:\s*([^\s@·]+@[^\s@·]+\.[^\s·,;]+)', str(self.reason or ''), re.I)
        sender_email = sm.group(1).strip().lower() if sm else ''
        return {
            'id': self.id,
            'n8n_row_id': self.n8n_row_id,
            'dedupe_key': self.dedupe_key,
            'title': self.title,
            'company': self.company,
            'job_location': self.job_location,
            'apply_url': self.apply_url,
            'apply_email': self.apply_email,
            'sender_email': sender_email,
            'apply_phone': self.apply_phone,
            'source': self.source,
            'fromGmail': from_gmail,
            'score': self.score,
            'status': self.status,
            'reason': self.reason,
            'run_date': self.run_date,
            'followup_due': self.followup_due,
            'whatsapp_sent': self.whatsapp_sent,
            'whatsapp_sent_at': self.whatsapp_sent_at,
            'created_at': self.created_at.isoformat() if self.created_at else '',
            'updated_at': self.updated_at.isoformat() if self.updated_at else '',
        }


class UserProfile(models.Model):
    owner = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='job_dhundo_profile',
    )
    full_name = models.CharField(max_length=120, default='Your Name')
    email = models.EmailField(blank=True, default='')
    phone = models.CharField(max_length=40, blank=True, default='')
    target_role = models.CharField(max_length=160, default='Data Science & AI/ML Engineer')
    experience = models.CharField(max_length=80, blank=True, default='Fresher / Entry-level')
    location = models.CharField(max_length=120, blank=True, default='India / Remote')
    skills_csv = models.TextField(
        blank=True,
        default='Python, Machine Learning, Data Science, SQL, Pandas, Scikit-learn, Deep Learning, NLP, FastAPI, Git',
    )
    resume_url = models.URLField(
        max_length=600,
        blank=True,
        default='',
    )
    portfolio_url = models.URLField(max_length=600, blank=True, default='')
    linkedin_url = models.URLField(max_length=600, blank=True, default='')
    notice_period = models.CharField(max_length=60, blank=True, default='Immediate')
    expected_ctc = models.CharField(max_length=60, blank=True, default='')
    bio = models.TextField(
        blank=True,
        default='Passionate about building practical Data Science, Machine Learning, and AI applications with Python, SQL, and modern ML frameworks.',
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Candidate Profile'
        verbose_name_plural = 'Candidate Profiles'

    def __str__(self) -> str:
        return f'{self.full_name} ({self.target_role})'

    @property
    def skills(self) -> list[str]:
        return [s.strip() for s in self.skills_csv.split(',') if s.strip()]

    def to_dict(self) -> dict:
        return {
            'fullName': self.full_name,
            'email': self.email,
            'phone': self.phone,
            'targetRole': self.target_role,
            'experience': self.experience,
            'location': self.location,
            'skills': self.skills,
            'resumeUrl': self.resume_url,
            'portfolioUrl': self.portfolio_url,
            'linkedinUrl': self.linkedin_url,
            'noticePeriod': self.notice_period,
            'expectedCtc': self.expected_ctc,
            'bio': self.bio,
        }


class ChatMessage(models.Model):
    ROLE_CHOICES = [('user', 'User'), ('assistant', 'Assistant')]

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='chat_messages',
    )
    session_id = models.CharField(max_length=80, default='default', db_index=True)
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField()
    source = models.CharField(max_length=24, default='local')
    cards_json = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']
        verbose_name = 'Assistant Message'
        verbose_name_plural = 'Assistant Messages'

    def __str__(self) -> str:
        return f'[{self.role}] {self.content[:50]}'

    def to_dict(self) -> dict:
        return {
            'id': self.id,
            'sessionId': self.session_id,
            'role': self.role,
            'content': self.content,
            'source': self.source,
            'cards': self.cards_json or [],
            'timestamp': self.created_at.isoformat(),
        }


class SearchCache(models.Model):
    cache_key = models.CharField(max_length=255, unique=True, db_index=True)
    query = models.CharField(max_length=200, blank=True, default='')
    location = models.CharField(max_length=120, blank=True, default='')
    fresher = models.BooleanField(default=False)
    platforms = models.CharField(max_length=120, blank=True, default='')
    payload_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Job Search Cache'
        verbose_name_plural = 'Job Search Caches'

    def __str__(self) -> str:
        return f'{self.query} ({self.location})'
