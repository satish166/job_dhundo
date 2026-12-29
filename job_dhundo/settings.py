"""Django settings for job_dhundo project."""
import importlib.util
import os
import urllib.parse
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

IS_VERCEL = bool(os.getenv('VERCEL') or os.getenv('VERCEL_ENV'))
HAS_WHITENOISE = importlib.util.find_spec('whitenoise') is not None

SECRET_KEY = os.getenv(
    'DJANGO_SECRET_KEY',
    'django-insecure-job-dhundo-local-dev-change-in-production-9f8e7d6c5b4a',
)

DEBUG = os.getenv('DJANGO_DEBUG', 'False' if IS_VERCEL else 'True').lower() in ('1', 'true', 'yes')

default_hosts = 'localhost,127.0.0.1,.vercel.app' if IS_VERCEL else 'localhost,127.0.0.1'
ALLOWED_HOSTS = [
    h.strip()
    for h in os.getenv('DJANGO_ALLOWED_HOSTS', default_hosts).split(',')
    if h.strip()
]
for _vercel_host in (os.getenv('VERCEL_URL', ''), os.getenv('VERCEL_PROJECT_PRODUCTION_URL', '')):
    _clean_host = _vercel_host.strip()
    if _clean_host and _clean_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_clean_host)

default_csrf = 'https://*.vercel.app' if IS_VERCEL else ''
CSRF_TRUSTED_ORIGINS = [
    o.strip()
    for o in os.getenv('DJANGO_CSRF_TRUSTED_ORIGINS', default_csrf).split(',')
    if o.strip()
]
for _vercel_host in (os.getenv('VERCEL_URL', ''), os.getenv('VERCEL_PROJECT_PRODUCTION_URL', '')):
    _clean_host = _vercel_host.strip()
    if _clean_host:
        _origin = f'https://{_clean_host}'
        if _origin not in CSRF_TRUSTED_ORIGINS:
            CSRF_TRUSTED_ORIGINS.append(_origin)

if IS_VERCEL:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    if not DEBUG:
        CSRF_COOKIE_SECURE = True
        SESSION_COOKIE_SECURE = True

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'jobs',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'job_dhundo.middleware.SitePasswordMiddleware',
    *(['whitenoise.middleware.WhiteNoiseMiddleware'] if HAS_WHITENOISE else []),
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'job_dhundo.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'job_dhundo.wsgi.application'

DATABASE_URL = os.getenv('DATABASE_URL', '').strip()
if DATABASE_URL:
    if importlib.util.find_spec('dj_database_url'):
        import dj_database_url

        db_cfg = dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=0 if IS_VERCEL else 600,
            conn_health_checks=True,
        )
    else:
        parsed = urllib.parse.urlparse(DATABASE_URL)
        query = dict(urllib.parse.parse_qsl(parsed.query))
        db_cfg = {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': parsed.path.lstrip('/'),
            'USER': urllib.parse.unquote(parsed.username or ''),
            'PASSWORD': urllib.parse.unquote(parsed.password or ''),
            'HOST': parsed.hostname or '',
            'PORT': str(parsed.port or 5432),
            'CONN_MAX_AGE': 0 if IS_VERCEL else 600,
            'CONN_HEALTH_CHECKS': True,
        }
        if query:
            db_cfg['OPTIONS'] = query
    # Disable psycopg3 prepared statements on PgBouncer/Neon pooled URLs
    if '-pooler' in DATABASE_URL:
        db_cfg.setdefault('OPTIONS', {})['prepare_threshold'] = None
    DATABASES = {'default': db_cfg}
elif IS_VERCEL:
    # Vercel function filesystem is read-only; /tmp is writable (ephemeral per instance).
    # Set DATABASE_URL (e.g. Neon Postgres) for permanent storage across cold starts.
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': Path('/tmp/db.sqlite3'),
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'
WHITENOISE_USE_FINDERS = True
STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': (
            'whitenoise.storage.CompressedStaticFilesStorage'
            if HAS_WHITENOISE
            else 'django.contrib.staticfiles.storage.StaticFilesStorage'
        ),
    },
}

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# n8n & External Job Aggregator Configuration (server-side only, never leaked to templates)
N8N_JOB_DHUNDO_WEBHOOK_URL = os.getenv(
    'N8N_JOB_DHUNDO_WEBHOOK_URL',
    'https://satish166.app.n8n.cloud/webhook/job-dhundo-api',
).strip()
N8N_JOB_DHUNDO_API_KEY = os.getenv('N8N_JOB_DHUNDO_API_KEY', '').strip()
N8N_VOICE_WEBHOOK_URL = os.getenv(
    'N8N_VOICE_WEBHOOK_URL',
    'https://satish166.app.n8n.cloud/webhook/hindi-voice-chat',
).strip()
N8N_CAREER_ASSISTANT_URL = os.getenv(
    'N8N_CAREER_ASSISTANT_URL',
    'https://satish166.app.n8n.cloud/workflow/k6WwtGaN5tCA2DeC',
).strip()

ADZUNA_APP_ID = os.getenv('ADZUNA_APP_ID', '').strip()
ADZUNA_APP_KEY = os.getenv('ADZUNA_APP_KEY', '').strip()
RAPIDAPI_JSEARCH_KEY = os.getenv('RAPIDAPI_JSEARCH_KEY', '').strip()
SERPAPI_API_KEY = os.getenv('SERPAPI_API_KEY', '').strip()
JOOBLE_API_KEY = os.getenv('JOOBLE_API_KEY', '').strip()

# Multi-user isolation & per-user Gmail OAuth settings
OWNER_USERNAME = os.getenv('OWNER_USERNAME', 'satish166').strip().lower()
GOOGLE_OAUTH_CLIENT_ID = os.getenv('GOOGLE_OAUTH_CLIENT_ID', '').strip()
GOOGLE_OAUTH_CLIENT_SECRET = os.getenv('GOOGLE_OAUTH_CLIENT_SECRET', '').strip()
GOOGLE_OAUTH_REDIRECT_URI = os.getenv('GOOGLE_OAUTH_REDIRECT_URI', '').strip()
