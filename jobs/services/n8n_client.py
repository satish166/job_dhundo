"""Server-side client connecting Django Job Dhundo to n8n AI Career Assistant & job_hunt_log."""
from __future__ import annotations

import requests
from django.conf import settings


def is_n8n_configured() -> bool:
    return bool(settings.N8N_JOB_DHUNDO_WEBHOOK_URL and settings.N8N_JOB_DHUNDO_API_KEY)


def get_integration_status() -> dict:
    configured = is_n8n_configured()
    db_engine_raw = settings.DATABASES.get('default', {}).get('ENGINE', '')
    db_engine = 'postgresql' if 'postgres' in db_engine_raw else 'sqlite'
    return {
        'n8nConfigured': configured,
        'n8nWebhookUrl': settings.N8N_JOB_DHUNDO_WEBHOOK_URL,
        'careerAssistantUrl': settings.N8N_CAREER_ASSISTANT_URL,
        'voiceConfigured': bool(settings.N8N_VOICE_WEBHOOK_URL and settings.N8N_JOB_DHUNDO_API_KEY),
        'adzunaConfigured': bool(settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY),
        'jsearchConfigured': bool(settings.RAPIDAPI_JSEARCH_KEY),
        'serpapiConfigured': bool(settings.SERPAPI_API_KEY),
        'joobleConfigured': bool(settings.JOOBLE_API_KEY),
        'atsConfigured': True,
        'whatsappCloudConfigured': False,
        'googleOAuthConfigured': bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET),
        'dbEngine': db_engine,
        'storageMode': f'n8n+{db_engine}' if configured else db_engine,
    }


def _call_n8n(payload: dict, timeout: int = 45) -> dict:
    if not is_n8n_configured():
        raise RuntimeError('N8N_JOB_DHUNDO_API_KEY is not set in .env')
    resp = requests.post(
        settings.N8N_JOB_DHUNDO_WEBHOOK_URL,
        json=payload,
        headers={
            'Content-Type': 'application/json',
            'X-Voice-Key': settings.N8N_JOB_DHUNDO_API_KEY,
        },
        timeout=timeout,
    )
    data = {}
    try:
        data = resp.json()
    except ValueError:
        data = {'message': resp.text[:300]}
    if not resp.ok:
        raise RuntimeError(str(data.get('message') or f'n8n returned HTTP {resp.status_code}'))
    return data


def n8n_list_jobs() -> list[dict]:
    data = _call_n8n({'action': 'list_jobs'}, timeout=15)
    return list(data.get('jobs') or [])


def n8n_sync_gmail() -> list[dict]:
    data = _call_n8n({'action': 'sync_gmail'}, timeout=65)
    return list(data.get('jobs') or [])


def n8n_upsert_job(job_dict: dict) -> dict:
    data = _call_n8n({'action': 'upsert_job', 'job': job_dict}, timeout=15)
    return dict(data.get('job') or {})


def n8n_delete_job(dedupe_key: str) -> dict:
    return _call_n8n({'action': 'delete_job', 'dedupe_key': dedupe_key}, timeout=15)


def n8n_send_email(*, to: str, subject: str, body: str, confirmed: bool, profile: dict | None = None) -> dict:
    return _call_n8n(
        {
            'action': 'send_email',
            'to': to,
            'subject': subject,
            'body': body,
            'confirmed': bool(confirmed),
            'profile': profile or {},
        },
        timeout=35,
    )


def n8n_chat(*, message: str, session_id: str, profile: dict, context_jobs: list[dict]) -> dict:
    slim_jobs = [
        {
            'title': j.get('title', ''),
            'company': j.get('company', ''),
            'job_location': j.get('job_location', ''),
            'source': j.get('source', ''),
            'score': j.get('score', 0),
            'apply_url': j.get('apply_url', ''),
            'apply_email': j.get('apply_email', ''),
            'apply_phone': j.get('apply_phone', ''),
            'matchedSkills': j.get('matchedSkills', []),
        }
        for j in (context_jobs or [])[:12]
    ]
    return _call_n8n(
        {
            'action': 'chat',
            'message': message,
            'sessionId': session_id,
            'profile': profile,
            'contextJobs': slim_jobs,
        },
        timeout=60,
    )


def n8n_voice_chat(*, message: str, session_id: str, mode: str = 'career_coach', lang: str = 'hi-IN') -> dict:
    if not (settings.N8N_VOICE_WEBHOOK_URL and settings.N8N_JOB_DHUNDO_API_KEY):
        raise RuntimeError('Voice coach webhook needs N8N_JOB_DHUNDO_API_KEY in .env')
    resp = requests.post(
        settings.N8N_VOICE_WEBHOOK_URL,
        json={'message': message, 'sessionId': session_id, 'mode': mode, 'lang': lang},
        headers={
            'Content-Type': 'application/json',
            'X-Voice-Key': settings.N8N_JOB_DHUNDO_API_KEY,
        },
        timeout=45,
    )
    data = resp.json() if resp.content else {}
    if not resp.ok:
        raise RuntimeError(str(data.get('message') or f'Voice webhook HTTP {resp.status_code}'))
    return data
