"""Views and JSON API endpoints for the UniJobHub Django application."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import secrets
from datetime import datetime, timedelta
from urllib.parse import unquote

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from django.db import models as dj_models
from django.db.models import Q
from .models import ChatMessage, SearchCache, TrackedJob, UserEmailAccount, UserProfile
from .services.contacts import enrich_job_contact, enrich_jobs_batch
from .services.user_gmail import (
    build_google_auth_url,
    build_google_redirect_uri,
    exchange_google_code,
    fetch_google_userinfo,
    is_google_oauth_configured,
    is_non_job_social_row,
    save_google_oauth_account,
    send_via_user_gmail,
    sync_user_gmail_jobs,
    test_and_save_app_password,
)
from .services.n8n_client import (
    get_integration_status,
    is_n8n_configured,
    n8n_chat,
    n8n_delete_job,
    n8n_list_jobs,
    n8n_send_email,
    n8n_sync_gmail,
    n8n_upsert_job,
    n8n_voice_chat,
)
from .services.platforms import ALL_PLATFORM_KEYS, PLATFORM_META, _parse_posted_ts, parse_selected_platforms, search_all_platforms
from .services.pro_tools import (
    analyze_jd_match,
    build_local_interview_reply,
    extract_profile_from_pdf_bytes,
)
from .services.utils import (
    add_days_ist,
    build_application_draft,
    build_mailto_url,
    build_whatsapp_url,
    clean_whatsapp_digits,
    compute_match_score,
    detect_scam_flags,
    extract_skills,
    format_phone_display,
    make_dedupe_key,
    normalize_status,
    parse_job_post_text,
    sanitize_apply_email,
    today_ist,
)


SEARCH_CACHE_TTL_HOURS = 6
DUMMY_TEST_DEDUPE_KEYS = {
    'test-co|junior-data-analyst-test',
    'wa-queue-verify-co|python-developer-wa-test',
}


def _own_emails_set(profile_dict: dict | None = None, owner=None) -> set[str]:
    own = set()
    for cand in (
        (profile_dict or {}).get('email'),
        getattr(owner, 'email', '') if owner is not None else '',
    ):
        s = str(cand or '').strip().lower()
        if '@' in s:
            own.add(s)
    if _is_owner_account(owner):
        env_em = os.getenv('DEFAULT_PROFILE_EMAIL', '').strip().lower()
        if '@' in env_em:
            own.add(env_em)
    if owner is not None:
        acct = _get_email_account(owner)
        if acct and acct.email:
            own.add(acct.email.strip().lower())
    return own


def _is_dummy_test_row(dedupe_key: str, source: str = '', reason: str = '') -> bool:
    dk = str(dedupe_key or '').strip().lower()
    src = str(source or '').strip().lower()
    rsn = str(reason or '').strip().lower()
    return (
        dk in DUMMY_TEST_DEDUPE_KEYS
        or dk.startswith('dummy-')
        or src == 'manual test'
        or 'execution #17' in rsn
    )


def _is_from_gmail_job(source: str = '', reason: str = '') -> bool:
    hay = f'{source or ""} {reason or ""}'.lower()
    return bool('gmail' in hay or 'auto-imported' in hay or 'from:' in str(reason or '').lower())


def _extract_sender_email(reason: str = '') -> str:
    m = re.search(r'(?:^|[\s·])from:\s*([^\s@·]+@[^\s@·]+\.[^\s·,;]+)', str(reason or ''), re.I)
    return sanitize_apply_email(m.group(1).strip().lower()) if m else ''


def _owner_of(request):
    user = getattr(request, 'user', None)
    return user if (user is not None and user.is_authenticated) else None


def _is_owner_account(user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    if getattr(user, 'is_superuser', False):
        return True
    owner_name = getattr(settings, 'OWNER_USERNAME', 'satish166') or 'satish166'
    return str(getattr(user, 'username', '') or '').strip().lower() == owner_name.strip().lower()


def _auth_required(message: str = 'Is feature ke liye pehle Login ya Free Register karein.') -> JsonResponse:
    return JsonResponse({'ok': False, 'authRequired': True, 'error': message}, status=401)


def _get_email_account(owner) -> UserEmailAccount | None:
    if owner is None or not getattr(owner, 'is_authenticated', False):
        return None
    return UserEmailAccount.objects.filter(user=owner).first()


def _get_profile(owner=None) -> UserProfile:
    if owner is None:
        # Unsaved generic template for Guest browsing (never exposes saved user data)
        return UserProfile(
            owner=None,
            full_name='Guest Explorer',
            email='',
            phone='',
            target_role='Python / AI / Software Developer',
            experience='0-2 years',
            location='India / Remote',
            skills_csv='Python, SQL, FastAPI, Django, React, AI',
            resume_url='',
        )
    profile = UserProfile.objects.filter(owner=owner).first()
    if profile:
        return profile
    if _is_owner_account(owner):
        legacy = UserProfile.objects.filter(owner__isnull=True).order_by('id').first()
        if legacy:
            legacy.owner = owner
            legacy.save(update_fields=['owner', 'updated_at'])
            return legacy
    profile, _ = UserProfile.objects.get_or_create(
        owner=owner,
        defaults={
            'full_name': owner.get_full_name() or owner.username,
            'email': owner.email or '',
            'target_role': 'Software / Python / AI Developer',
            'location': 'India',
        },
    )
    return profile


def _jobs_qs(owner=None):
    if owner is None:
        return TrackedJob.objects.none()
    if _is_owner_account(owner):
        return TrackedJob.objects.filter(Q(owner=owner) | Q(owner__isnull=True))
    return TrackedJob.objects.filter(owner=owner)


def _chats_qs(owner=None):
    if owner is None:
        return ChatMessage.objects.none()
    if _is_owner_account(owner):
        return ChatMessage.objects.filter(Q(owner=owner) | Q(owner__isnull=True))
    return ChatMessage.objects.filter(owner=owner)


def _json_body(request) -> dict:
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return {}


def _clamp_tracked_fields(fields: dict) -> dict:
    """Clamp bounded TrackedJob string fields to DB column limits for strict Postgres safety."""
    limits = {
        'dedupe_key': 180,
        'title': 200,
        'company': 160,
        'job_location': 180,
        'apply_email': 200,
        'apply_phone': 40,
        'source': 80,
        'status': 20,
        'run_date': 20,
        'followup_due': 20,
        'whatsapp_sent_at': 40,
    }
    cleaned = dict(fields)
    for key, max_len in limits.items():
        if key in cleaned and cleaned[key] is not None:
            cleaned[key] = str(cleaned[key]).strip()[:max_len]
    if 'apply_url' in cleaned and cleaned['apply_url'] is not None:
        cleaned['apply_url'] = str(cleaned['apply_url']).strip()
    return cleaned


def _sync_jobs_from_n8n(owner=None, fetch_gmail: bool = False) -> tuple[bool, str | None]:
    if not (_is_owner_account(owner) and is_n8n_configured()):
        return False, None
    target_owner = owner
    sync_warning = None
    try:
        if fetch_gmail:
            try:
                remote_rows = n8n_sync_gmail()
            except Exception as gmail_exc:
                sync_warning = f'Live Gmail pull skipped ({gmail_exc}); synced existing log instead.'
                remote_rows = n8n_list_jobs()
        else:
            remote_rows = n8n_list_jobs()

        profile_dict = _get_profile(owner).to_dict()
        own_emails = _own_emails_set(profile_dict, owner=owner)
        _jobs_qs(target_owner).filter(dedupe_key__in=DUMMY_TEST_DEDUPE_KEYS).delete()
        _jobs_qs(target_owner).filter(source__iexact='Manual Test').delete()

        for r in remote_rows:
            title = str(r.get('title') or '').strip()
            company = str(r.get('company') or '').strip()
            dedupe_key = str(r.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()[:180]
            reason = str(r.get('reason') or '').strip()
            source = str(r.get('source') or 'n8n').strip()
            if not dedupe_key or _is_dummy_test_row(dedupe_key, source, reason):
                continue
            job_location = str(r.get('job_location') or '').strip()
            clean_email = sanitize_apply_email(r.get('apply_email'), exclude_emails=own_emails)
            raw_score = r.get('score')
            try:
                parsed_score = int(raw_score) if raw_score is not None else 0
            except (TypeError, ValueError):
                parsed_score = 0
            if parsed_score <= 0:
                parsed_score, _ = compute_match_score(f'{company} {job_location} {reason}', title, profile_dict)

            run_date = str(r.get('run_date') or str(r.get('createdAt') or '')[:10] or today_ist()).strip()
            incoming_status = normalize_status(r.get('status'))
            existing = _jobs_qs(target_owner).filter(dedupe_key=dedupe_key).first()
            if existing:
                row_fields = _clamp_tracked_fields({
                    'title': title or existing.title,
                    'company': company or existing.company,
                    'job_location': job_location or existing.job_location,
                    'apply_url': str(r.get('apply_url') or existing.apply_url),
                    'apply_email': clean_email or sanitize_apply_email(existing.apply_email, exclude_emails=own_emails),
                    'apply_phone': str(r.get('apply_phone') or '').strip() or existing.apply_phone,
                    'source': source or existing.source,
                    'status': existing.status if (incoming_status == 'saved' and existing.status in ('applied', 'interview', 'offer', 'rejected')) else incoming_status,
                    'run_date': run_date or existing.run_date,
                    'followup_due': str(r.get('followup_due') or existing.followup_due),
                })
                for k, v in row_fields.items():
                    setattr(existing, k, v)
                existing.score = existing.score if existing.score > parsed_score else parsed_score
                existing.reason = reason or existing.reason
                existing.n8n_row_id = r.get('id') if isinstance(r.get('id'), int) else existing.n8n_row_id
                existing.save()
            else:
                create_fields = _clamp_tracked_fields({
                    'dedupe_key': dedupe_key,
                    'title': title or 'Untitled Role',
                    'company': company or 'Unknown Company',
                    'job_location': job_location,
                    'apply_url': str(r.get('apply_url') or ''),
                    'apply_email': clean_email,
                    'apply_phone': str(r.get('apply_phone') or ''),
                    'source': source,
                    'status': incoming_status,
                    'run_date': run_date,
                    'followup_due': str(r.get('followup_due') or ''),
                })
                TrackedJob.objects.create(
                    owner=target_owner,
                    score=parsed_score,
                    reason=reason,
                    n8n_row_id=r.get('id') if isinstance(r.get('id'), int) else None,
                    **create_fields,
                )
        return True, sync_warning
    except Exception as exc:
        return False, str(exc)


def _tracked_platform_key(source_text: str, url_text: str) -> str:
    src_l = (source_text or '').lower()
    url_l = (url_text or '').lower()
    for key, meta in PLATFORM_META.items():
        if key == 'gmail':
            continue
        if key in src_l or any(d in url_l for d in meta['domains']):
            return key
    return 'gmail'


def _build_gmail_discovered_jobs(
    query: str,
    location: str,
    profile: dict,
    allowed_platforms: list[str],
    owner=None,
    gmail_only: bool = False,
) -> list[dict]:
    if owner is None:
        return []
    pool: dict[str, TrackedJob] = {}
    for job in _jobs_qs(owner).order_by('-updated_at', '-id'):
        pool[job.dedupe_key.lower()] = job
    if owner is not None:
        for job in _jobs_qs(owner).order_by('-updated_at', '-id'):
            pool[job.dedupe_key.lower()] = job

    q_clean = (query or '').strip().lower()
    q_tokens = [] if q_clean in ('', 'jobs', 'all') else [t for t in re.split(r'[^a-z0-9]+', q_clean) if len(t) >= 2]
    loc_clean = (location or '').strip().lower()
    own_emails = _own_emails_set(profile, owner=owner)

    results = []
    for j in pool.values():
        if _is_dummy_test_row(j.dedupe_key, j.source, j.reason):
            continue
        if j.status == 'saved' and is_non_job_social_row(j.title, j.company, j.reason, j.apply_url):
            continue
        is_gmail = _is_from_gmail_job(j.source, j.reason)
        if gmail_only and not is_gmail:
            continue
        pkey = _tracked_platform_key(j.source, j.apply_url)
        if pkey not in allowed_platforms and 'gmail' not in allowed_platforms:
            continue
        hay = f'{j.title} {j.company} {j.job_location} {j.reason} {j.source}'.lower()
        if q_tokens and not any(tok in hay for tok in q_tokens):
            continue
        if loc_clean and loc_clean not in ('india', 'all', 'anywhere', 'remote') and loc_clean not in hay and 'india' not in (j.job_location or '').lower() and 'remote' not in hay:
            continue

        score, matched = compute_match_score(f'{j.company} {j.job_location} {j.reason}', j.title, profile)
        final_score = max(int(j.score or 0), score)
        skills = matched or extract_skills(f'{j.title} {j.reason}')[:8]
        posted_at = (
            j.updated_at.isoformat() if j.updated_at
            else (j.created_at.isoformat() if j.created_at else (f'{j.run_date}T09:00:00+05:30' if j.run_date else ''))
        )
        results.append({
            'id': f'gmail-log-{j.id}' if is_gmail else f'tracker-log-{j.id}',
            'dedupe_key': j.dedupe_key,
            'title': j.title,
            'company': j.company,
            'job_location': j.job_location or 'India',
            'apply_url': j.apply_url,
            'apply_email': sanitize_apply_email(j.apply_email, exclude_emails=own_emails),
            'sender_email': _extract_sender_email(j.reason),
            'apply_phone': j.apply_phone,
            'source': j.source or ('Gmail Job Alert' if is_gmail else 'Saved'),
            'fromGmail': is_gmail,
            'score': final_score,
            'status': j.status,
            'reason': j.reason or (f'{j.source} Gmail alert' if is_gmail else 'Saved in UniJobHub tracker'),
            'description': j.reason or f'{j.title} at {j.company} ({j.source or ("Gmail Alert" if is_gmail else "Saved")})',
            'run_date': j.run_date,
            'posted_at': posted_at,
            'posted_label': 'Gmail Alert' if is_gmail else 'Saved',
            'matchedSkills': skills,
            'tags': skills[:4],
            'scamFlags': detect_scam_flags(f'{j.title} {j.reason}'),
            'syncedFromGmail': is_gmail,
        })
    return results


def _build_whatsapp_queue_payload(profile_dict: dict, owner=None) -> dict:
    jobs = list(_jobs_qs(owner).order_by('-score', '-updated_at'))
    ready = []
    skipped = []
    for job in jobs:
        digits = clean_whatsapp_digits(job.apply_phone)
        if not digits:
            skipped.append({
                'id': job.id,
                'dedupe_key': job.dedupe_key,
                'title': job.title,
                'company': job.company,
                'status': job.status,
                'apply_phone': job.apply_phone,
                'reason': 'No valid phone/WhatsApp number saved' if not job.apply_phone else 'Invalid phone number format',
            })
            continue
        scam_flags = detect_scam_flags(f'{job.title} {job.company} {job.reason}')
        draft = build_application_draft(job.to_dict(), profile_dict)
        wa_url = '' if scam_flags else build_whatsapp_url(digits, draft['whatsappBody'])
        ready.append({
            'id': job.id,
            'dedupe_key': job.dedupe_key,
            'title': job.title,
            'company': job.company,
            'job_location': job.job_location,
            'source': job.source,
            'status': job.status,
            'score': job.score,
            'rawPhone': job.apply_phone,
            'cleanPhone': digits,
            'displayPhone': format_phone_display(digits),
            'message': draft['whatsappBody'],
            'waUrl': wa_url,
            'scamFlags': scam_flags,
            'whatsappSent': job.whatsapp_sent,
            'whatsappSentAt': job.whatsapp_sent_at,
        })
    return {
        'ok': True,
        'ready': ready,
        'skipped': skipped,
        'totalJobs': len(jobs),
        'readyCount': len(ready),
        'skippedCount': len(skipped),
        'whatsappCloudConfigured': False,
        'notice': 'WhatsApp Business Cloud API is not connected yet — using free 1-click wa.me links (zero ban risk, Rs 0 cost). Click opens WhatsApp pre-filled; just hit Send!',
    }


def _safe_status_for_user(owner=None) -> dict:
    data = get_integration_status()
    if not _is_owner_account(owner):
        return {
            'n8nConfigured': False,
            'n8nWebhookUrl': '',
            'careerAssistantUrl': '',
            'voiceConfigured': False,
            'adzunaConfigured': False,
            'jsearchConfigured': False,
            'serpapiConfigured': False,
            'joobleConfigured': False,
            'atsConfigured': False,
            'whatsappCloudConfigured': False,
            'googleOAuthConfigured': data.get('googleOAuthConfigured', False),
            'dbEngine': data.get('dbEngine', 'postgresql'),
            'storageMode': data.get('dbEngine', 'postgresql'),
        }
    return data


def _parse_skills_csv(raw_skills) -> str:
    if isinstance(raw_skills, list):
        items = [str(s).strip() for s in raw_skills if str(s).strip()]
    else:
        items = [s.strip() for s in re.split(r'[,\n]+', str(raw_skills or '')) if s.strip()]
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        low = item.lower()
        if low not in seen:
            seen.add(low)
            out.append(item[:40])
    return ', '.join(out[:25])


@ensure_csrf_cookie
def index(request):
    owner = _owner_of(request)
    profile = _get_profile(owner)
    return render(
        request,
        'jobs/index.html',
        {
            'initial_status': _safe_status_for_user(owner),
            'profile_name': profile.full_name,
        },
    )


@require_http_methods(['GET'])
def api_status(request):
    owner = _owner_of(request)
    acct = _get_email_account(owner)
    return JsonResponse({
        'ok': True,
        **_safe_status_for_user(owner),
        'authenticated': owner is not None,
        'isOwner': _is_owner_account(owner),
        'username': owner.username if owner else '',
        'emailAccount': acct.to_status_dict() if acct else {'connected': False, 'provider': '', 'email': ''},
    })


@require_http_methods(['GET'])
def api_auth_me(request):
    owner = _owner_of(request)
    auth = owner is not None
    profile = _get_profile(owner).to_dict() if auth else None
    acct = _get_email_account(owner) if auth else None
    return JsonResponse({
        'ok': True,
        'authenticated': auth,
        'isOwner': _is_owner_account(owner) if auth else False,
        'username': owner.username if auth else '',
        'fullName': (profile or {}).get('fullName', '') or (owner.get_full_name() if auth else ''),
        'email': (profile or {}).get('email', '') or (owner.email if auth else ''),
        'profile': profile,
        'emailAccount': acct.to_status_dict() if acct else {'connected': False, 'provider': '', 'email': ''},
        'googleOAuthConfigured': is_google_oauth_configured(),
    })


@require_http_methods(['GET', 'POST'])
def api_auth_check_exists(request):
    data = _json_body(request) if request.method == 'POST' else {}
    email = str(data.get('email') or request.GET.get('email') or '').strip().lower()
    username = str(data.get('username') or request.GET.get('username') or '').strip()
    User = get_user_model()
    email_exists = bool(email and User.objects.filter(email__iexact=email).exists())
    username_exists = bool(username and User.objects.filter(username__iexact=username).exists())
    owner_reserved = (getattr(settings, 'OWNER_USERNAME', 'satish166') or 'satish166').strip().lower()
    reserved = bool(username and username.lower() == owner_reserved)
    return JsonResponse({
        'ok': True,
        'exists': email_exists or username_exists,
        'emailExists': email_exists,
        'usernameExists': username_exists,
        'reserved': reserved,
    })


@require_http_methods(['POST'])
def api_auth_signup(request):
    data = _json_body(request)
    email = str(data.get('email') or '').strip().lower()
    full_name = str(data.get('fullName') or data.get('full_name') or '').strip()
    username = str(data.get('username') or '').strip()[:40]
    password = str(data.get('password') or '')
    target_role = str(data.get('targetRole') or data.get('target_role') or '').strip()
    location = str(data.get('location') or '').strip()
    experience = str(data.get('experience') or '').strip() or '0-2 years'
    resume_url = str(data.get('resumeUrl') or data.get('resume_url') or '').strip()
    skills_csv = _parse_skills_csv(data.get('skills'))

    if len(full_name) < 2:
        return JsonResponse({'ok': False, 'requiredField': 'fullName', 'error': 'Full Name daalna zaroori hai (min 2 letters).'}, status=400)
    if not email or not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', email):
        return JsonResponse({'ok': False, 'requiredField': 'email', 'error': 'Valid Email address daalna zaroori hai.'}, status=400)
    if len(target_role) < 2:
        return JsonResponse({'ok': False, 'requiredField': 'targetRole', 'error': 'Target Job Role daalna zaroori hai (e.g. Python Developer).'}, status=400)
    if len(location) < 2:
        return JsonResponse({'ok': False, 'requiredField': 'location', 'error': 'Preferred City / Location daalna zaroori hai.'}, status=400)
    if not skills_csv:
        return JsonResponse({'ok': False, 'requiredField': 'skills', 'error': 'Kam se kam 1 skill daalna zaroori hai.'}, status=400)
    if len(password) < 6:
        return JsonResponse({'ok': False, 'requiredField': 'password', 'error': 'Password kam se kam 6 characters ka hona chahiye.'}, status=400)

    User = get_user_model()
    # Condition check: pehle se register hai ya nahi
    if User.objects.filter(email__iexact=email).exists():
        return JsonResponse({
            'ok': False,
            'alreadyRegistered': True,
            'error': 'Is email se account pehle se register hai! Please Sign In karein.',
        }, status=409)

    owner_reserved = (getattr(settings, 'OWNER_USERNAME', 'satish166') or 'satish166').strip().lower()
    if username and username.lower() == owner_reserved:
        owner_env_email = os.getenv('DEFAULT_PROFILE_EMAIL', '').strip().lower()
        if not owner_env_email or email != owner_env_email:
            return JsonResponse({'ok': False, 'error': 'This username is reserved. Please pick another username.'}, status=403)

    if username and User.objects.filter(username__iexact=username).exists():
        return JsonResponse({
            'ok': False,
            'alreadyRegistered': True,
            'error': 'Yeh username pehle se register hai! Please Sign In karein.',
        }, status=409)

    if not username:
        base_slug = re.sub(r'[^a-zA-Z0-9._-]+', '', email.split('@')[0])[:28] or 'user'
        if base_slug.lower() == owner_reserved:
            base_slug = f'{base_slug}_user'
        username = base_slug
        suffix = 1
        while User.objects.filter(username__iexact=username).exists() or username.lower() == owner_reserved:
            suffix += 1
            username = f'{base_slug[:24]}{suffix}'

    if not re.match(r'^[a-zA-Z0-9._-]{3,40}$', username):
        return JsonResponse({'ok': False, 'requiredField': 'username', 'error': 'Username must be 3–40 letters/numbers (._- allowed).'}, status=400)

    user = User.objects.create_user(
        username=username,
        email=email,
        password=password,
        first_name=full_name[:120],
    )
    login(request, user, backend='django.contrib.auth.backends.ModelBackend')
    profile = _get_profile(user)
    profile.full_name = full_name[:120]
    profile.email = email
    profile.target_role = target_role[:160]
    profile.location = location[:120]
    profile.experience = experience[:80]
    if resume_url:
        profile.resume_url = resume_url[:600]
    profile.skills_csv = skills_csv
    profile.save()
    return JsonResponse({
        'ok': True,
        'authenticated': True,
        'isOwner': _is_owner_account(user),
        'username': user.username,
        'email': user.email,
        'profile': profile.to_dict(),
        'emailAccount': {'connected': False, 'provider': '', 'email': ''},
    })


@require_http_methods(['POST'])
def api_auth_login(request):
    data = _json_body(request)
    ident = str(data.get('username') or data.get('email') or '').strip()
    password = str(data.get('password') or '')
    if not ident or not password:
        return JsonResponse({'ok': False, 'error': 'Username/Email aur Password dono daalo.'}, status=400)
    User = get_user_model()
    matched_user = None
    if '@' in ident:
        matched_user = User.objects.filter(email__iexact=ident).first() or User.objects.filter(username__iexact=ident).first()
    else:
        matched_user = User.objects.filter(username__iexact=ident).first()
    if matched_user is None:
        return JsonResponse({
            'ok': False,
            'notRegistered': True,
            'error': 'Yeh account abhi register nahi hai! Pehle Free Register tab par click karke account banao.',
        }, status=401)
    user = authenticate(request, username=matched_user.username, password=password)
    if not user:
        return JsonResponse({
            'ok': False,
            'wrongPassword': True,
            'error': 'Password galat hai! Sahi password daalo.',
        }, status=401)
    login(request, user)
    profile = _get_profile(user)
    acct = _get_email_account(user)
    return JsonResponse({
        'ok': True,
        'authenticated': True,
        'isOwner': _is_owner_account(user),
        'username': user.username,
        'email': user.email,
        'profile': profile.to_dict(),
        'emailAccount': acct.to_status_dict() if acct else {'connected': False, 'provider': '', 'email': ''},
    })


@require_http_methods(['POST'])
def api_auth_logout(request):
    logout(request)
    return JsonResponse({'ok': True, 'authenticated': False})


@require_http_methods(['GET'])
def api_auth_google_start(request):
    if not is_google_oauth_configured():
        return redirect('/?google_error=not_configured')
    intent = (request.GET.get('intent') or 'login').strip()
    if intent not in ('login', 'connect'):
        intent = 'login'
    state_token = secrets.token_urlsafe(24)
    request.session['google_oauth_state'] = state_token
    request.session['google_oauth_intent'] = intent
    return redirect(build_google_auth_url(request, state_token))


@require_http_methods(['GET'])
def api_auth_google_callback(request):
    err = (request.GET.get('error') or '').strip()
    if err:
        return redirect(f'/?google_error={err}')
    code = (request.GET.get('code') or '').strip()
    state = (request.GET.get('state') or '').strip()
    expected_state = request.session.pop('google_oauth_state', '')
    intent = request.session.pop('google_oauth_intent', 'login')
    if not code or not expected_state or state != expected_state:
        return redirect('/?google_error=invalid_state')
    if not is_google_oauth_configured():
        return redirect('/?google_error=not_configured')

    try:
        token_data = exchange_google_code(code, build_google_redirect_uri(request))
        access_token = str(token_data.get('access_token') or '').strip()
        info = fetch_google_userinfo(access_token)
        g_email = str(info.get('email') or '').strip().lower()
        g_name = str(info.get('name') or '').strip()
        if not g_email or '@' not in g_email:
            return redirect('/?google_error=no_email')

        User = get_user_model()
        if intent == 'connect' and request.user.is_authenticated:
            target_user = request.user
        else:
            target_user = User.objects.filter(email__iexact=g_email).first()
            if target_user is None:
                base_slug = re.sub(r'[^a-zA-Z0-9._-]+', '', g_email.split('@')[0])[:28] or 'user'
                owner_reserved = (getattr(settings, 'OWNER_USERNAME', 'satish166') or 'satish166').strip().lower()
                owner_env_email = os.getenv('DEFAULT_PROFILE_EMAIL', '').strip().lower()
                if owner_env_email and g_email == owner_env_email and not User.objects.filter(username__iexact=owner_reserved).exists():
                    candidate = owner_reserved
                else:
                    candidate = base_slug
                    n = 1
                    while User.objects.filter(username__iexact=candidate).exists() or candidate.lower() == owner_reserved:
                        n += 1
                        candidate = f'{base_slug[:24]}{n}'
                target_user = User.objects.create_user(
                    username=candidate,
                    password=secrets.token_urlsafe(24),
                    email=g_email,
                    first_name=g_name[:120],
                )
            login(request, target_user, backend='django.contrib.auth.backends.ModelBackend')

        prof = _get_profile(target_user)
        updated = False
        if not prof.email:
            prof.email = g_email
            updated = True
        if g_name and (not prof.full_name or prof.full_name == target_user.username):
            prof.full_name = g_name[:120]
            updated = True
        if updated:
            prof.save()

        acct = save_google_oauth_account(target_user, g_email, token_data)
        try:
            sync_user_gmail_jobs(acct, prof.to_dict(), max_messages=15)
        except Exception:
            pass
        return redirect('/?gmail_connected=1')
    except Exception:
        return redirect('/?google_error=oauth_failed')


@require_http_methods(['GET'])
def api_email_status(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Email connection status dekhne ke liye pehle Login karein.')
    acct = _get_email_account(owner)
    return JsonResponse({
        'ok': True,
        'isOwner': _is_owner_account(owner),
        'googleOAuthConfigured': is_google_oauth_configured(),
        'emailAccount': acct.to_status_dict() if acct else {'connected': False, 'provider': '', 'email': ''},
    })


@require_http_methods(['POST'])
def api_email_connect_app_password(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Apna Gmail connect karne ke liye pehle Login ya Register karein.')
    data = _json_body(request)
    gmail_addr = str(data.get('email') or '').strip().lower()
    app_pw = str(data.get('appPassword') or data.get('app_password') or '')
    try:
        acct = test_and_save_app_password(owner, gmail_addr, app_pw)
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({'ok': False, 'error': f'Gmail connect nahi ho paaya: {str(exc)[:140]}'}, status=502)

    prof = _get_profile(owner)
    if not prof.email:
        prof.email = gmail_addr
        prof.save(update_fields=['email', 'updated_at'])

    synced_jobs: list[dict] = []
    sync_error = None
    try:
        synced_jobs = sync_user_gmail_jobs(acct, prof.to_dict(), max_messages=15)
    except Exception as exc:
        sync_error = str(exc)[:160]

    return JsonResponse({
        'ok': True,
        'emailAccount': acct.to_status_dict(),
        'syncedCount': len(synced_jobs),
        'jobs': synced_jobs,
        'syncError': sync_error,
    })


@require_http_methods(['POST'])
def api_email_disconnect(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Login required.')
    UserEmailAccount.objects.filter(user=owner).delete()
    return JsonResponse({'ok': True, 'emailAccount': {'connected': False, 'provider': '', 'email': ''}})


@require_http_methods(['POST'])
def api_email_sync(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Apne Gmail se job alerts nikalne ke liye pehle Login karein.')
    acct = _get_email_account(owner)
    prof = _get_profile(owner).to_dict()
    if acct and acct.email:
        try:
            synced = sync_user_gmail_jobs(acct, prof, max_messages=25)
            return JsonResponse({
                'ok': True,
                'provider': acct.provider,
                'email': acct.email,
                'syncedCount': len(synced),
                'jobs': synced,
                'emailAccount': acct.to_status_dict(),
            })
        except Exception as exc:
            return JsonResponse({'ok': False, 'error': f'Gmail sync failed: {str(exc)[:180]}'}, status=502)

    if _is_owner_account(owner) and is_n8n_configured():
        ok, err = _sync_jobs_from_n8n(owner, fetch_gmail=True)
        cnt = _jobs_qs(owner).count()
        return JsonResponse({'ok': ok, 'provider': 'n8n', 'syncedCount': cnt, 'error': err})

    return JsonResponse({
        'ok': False,
        'needsEmailConnect': True,
        'error': 'Pehle Profile tab mein apna Gmail connect karein (Google OAuth ya 16-digit App Password).',
    }, status=400)


@require_http_methods(['GET', 'PUT', 'POST'])
def api_profile(request):
    owner = _owner_of(request)
    profile = _get_profile(owner)
    if request.method == 'GET':
        acct = _get_email_account(owner)
        return JsonResponse({
            'ok': True,
            'guestMode': owner is None,
            'isOwner': _is_owner_account(owner),
            'profile': profile.to_dict(),
            'emailAccount': acct.to_status_dict() if acct else {'connected': False, 'provider': '', 'email': ''},
        })
    if owner is None:
        return _auth_required('Apni profile save karne ke liye pehle Login ya Register karein.')

    data = _json_body(request)
    profile.full_name = str(data.get('fullName', profile.full_name)).strip()[:120] or profile.full_name
    profile.email = str(data.get('email', profile.email)).strip() or profile.email
    profile.phone = str(data.get('phone', profile.phone)).strip()[:40]
    profile.target_role = str(data.get('targetRole', profile.target_role)).strip()[:160]
    profile.experience = str(data.get('experience', profile.experience)).strip()[:80]
    profile.location = str(data.get('location', profile.location)).strip()[:120]
    skills = data.get('skills')
    if isinstance(skills, list):
        profile.skills_csv = ', '.join(str(s).strip() for s in skills if str(s).strip())
    elif isinstance(skills, str):
        profile.skills_csv = skills.strip()
    profile.resume_url = str(data.get('resumeUrl', profile.resume_url)).strip()[:600]
    profile.portfolio_url = str(data.get('portfolioUrl', profile.portfolio_url)).strip()[:600]
    profile.linkedin_url = str(data.get('linkedinUrl', profile.linkedin_url)).strip()[:600]
    profile.notice_period = str(data.get('noticePeriod', profile.notice_period)).strip()[:60]
    profile.expected_ctc = str(data.get('expectedCtc', profile.expected_ctc)).strip()[:60]
    profile.bio = str(data.get('bio', profile.bio)).strip()
    profile.save()
    return JsonResponse({'ok': True, 'profile': profile.to_dict()})


@require_http_methods(['POST'])
def api_profile_resume_upload(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Resume PDF upload aur parse karne ke liye pehle Login karein.')
    uploaded = request.FILES.get('file')
    if not uploaded:
        return JsonResponse({'ok': False, 'error': 'Please select a PDF resume file.'}, status=400)
    try:
        parsed = extract_profile_from_pdf_bytes(uploaded.read())
    except ValueError as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse({'ok': False, 'error': f'PDF parsing failed: {exc}'}, status=500)

    ext = parsed['extracted']
    profile = _get_profile(owner)
    if ext.get('fullName'):
        profile.full_name = ext['fullName'][:120]
    if ext.get('email'):
        profile.email = ext['email']
    if ext.get('phone'):
        profile.phone = ext['phone'][:40]
    if ext.get('skills'):
        profile.skills_csv = ', '.join(ext['skills'])
    if ext.get('experience'):
        profile.experience = ext['experience'][:80]
    if ext.get('linkedinUrl'):
        profile.linkedin_url = ext['linkedinUrl'][:600]
    if ext.get('portfolioUrl'):
        profile.portfolio_url = ext['portfolioUrl'][:600]
    if ext.get('bio'):
        profile.bio = ext['bio']
    profile.save()
    prof_dict = profile.to_dict()

    session_id = str(request.POST.get('sessionId') or '').strip()[:80]
    resp_payload = {
        'ok': True,
        'profile': prof_dict,
        'extractedFields': sorted(ext.keys()),
        'pages': parsed['pages'],
    }
    if session_id:
        filename = str(getattr(uploaded, 'name', '') or 'resume.pdf').strip()[:120] or 'resume.pdf'
        user_msg = ChatMessage.objects.create(
            owner=owner,
            session_id=session_id,
            role='user',
            content=f'📄 Resume uploaded: {filename}',
            source='user',
        )
        skills_list = prof_dict.get('skills') or []
        q_role = str(prof_dict.get('targetRole') or '').strip() or ' '.join(skills_list[:3]) or 'python software developer'
        loc = str(prof_dict.get('location') or 'India').strip() or 'India'
        fresher_hint = 'fresher' in str(prof_dict.get('experience') or '').lower() or 'intern' in q_role.lower()
        merged_jobs: dict[str, dict] = {}
        try:
            res = search_all_platforms(q_role, loc, fresher_hint, prof_dict, include_deep=True)
            for j in res.get('jobs', []):
                merged_jobs[j['dedupe_key']] = j
        except Exception:
            pass
        for gj in _build_gmail_discovered_jobs(q_role, loc, prof_dict, list(ALL_PLATFORM_KEYS), owner=owner):
            merged_jobs.setdefault(gj['dedupe_key'], gj)
        safe_matches = sorted(
            (j for j in merged_jobs.values() if not j.get('scamFlags')),
            key=lambda x: (int(x.get('score') or 0), _parse_posted_ts(x.get('posted_at'))),
            reverse=True,
        )[:5]
        cards = [{'type': 'job_picks', 'jobs': safe_matches}] if safe_matches else []
        skills_preview = ', '.join(str(s) for s in skills_list[:8]) or 'General profile'
        detected_str = ', '.join(sorted(ext.keys())) or 'basic details'
        match_line = (
            f"\n\nAapke updated resume ke hisab se **top {len(safe_matches)} matching jobs** neeche ready hain — "
            "kisi par bhi **1-click Mail / Apply / Save** karo ya bolo *\"job mail krwa k dekho\"*!"
            if safe_matches
            else "\n\nAb aap bol sakte ho *\"Python jobs dikhao\"* ya *\"Best job apply karo\"*!"
        )
        reply_text = (
            f"✅ Resume **`{filename}`** ({parsed['pages']} page) parse karke aapki profile update kar di hai!\n\n"
            f"- **Name:** {prof_dict.get('fullName', '')}\n"
            f"- **Updated Fields:** {detected_str}\n"
            f"- **Skills:** {skills_preview}"
            + match_line
        )
        assistant_msg = ChatMessage.objects.create(
            owner=owner,
            session_id=session_id,
            role='assistant',
            content=reply_text,
            source='local',
            cards_json=cards,
        )
        resp_payload['userMessage'] = user_msg.to_dict()
        resp_payload['assistantMessage'] = assistant_msg.to_dict()
    return JsonResponse(resp_payload)


@require_http_methods(['GET'])
def api_jobs_search(request):
    owner = _owner_of(request)
    profile = _get_profile(owner).to_dict()
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip() or (profile.get('location') if owner else '') or 'India'
    fresher = request.GET.get('fresher', '0').lower() in ('1', 'true', 'yes')
    refresh = request.GET.get('refresh', '0').lower() in ('1', 'true', 'yes')
    sync_gmail = request.GET.get('sync_gmail', '0').lower() in ('1', 'true', 'yes')
    deep_param = request.GET.get('deep', '').strip()
    wants_deep = (deep_param.lower() in ('1', 'true', 'yes')) or refresh or sync_gmail

    if owner is None and wants_deep:
        return _auth_required('Deep Search (All 18+ Boards, Personalized Match & Gmail Alerts) ke liye pehle Login ya Free Register karein.')

    include_deep = (owner is not None) if not deep_param else (deep_param.lower() in ('1', 'true', 'yes'))
    if not q:
        q = (str(profile.get('targetRole') or '').strip() if owner else '') or 'Python Software Developer'

    platforms_list = parse_selected_platforms(request.GET.get('platforms', '').strip() or None)
    platforms_key = ','.join(sorted(platforms_list))
    scope_tag = 'deep' if include_deep else 'guest'
    raw_cache_key = f'{scope_tag}:{(q or "jobs").lower()[:110]}|{location.lower()[:60]}|{int(fresher)}|{platforms_key}'
    cache_key = raw_cache_key if len(raw_cache_key) <= 255 else f'{raw_cache_key[:230]}|{hashlib.sha256(raw_cache_key.encode()).hexdigest()[:16]}'

    if owner is not None:
        acct = _get_email_account(owner)
        if acct and acct.email and sync_gmail:
            try:
                sync_user_gmail_jobs(acct, profile, max_messages=20)
            except Exception:
                pass
        elif _is_owner_account(owner) and is_n8n_configured() and (sync_gmail or refresh or _jobs_qs(owner).count() <= 5):
            _sync_jobs_from_n8n(owner, fetch_gmail=sync_gmail)

    cached = False
    cached_age_min = 0
    payload = None
    if not refresh:
        cutoff = timezone.now() - timedelta(hours=SEARCH_CACHE_TTL_HOURS)
        entry = SearchCache.objects.filter(cache_key=cache_key, updated_at__gte=cutoff).first()
        if entry and isinstance(entry.payload_json, dict) and entry.payload_json.get('jobs') is not None:
            cached = True
            cached_age_min = max(0, int((timezone.now() - entry.updated_at).total_seconds() // 60))
            payload = dict(entry.payload_json)
            if owner is not None:
                rescore_jobs = []
                for job in payload.get('jobs', []):
                    j_copy = dict(job)
                    sc, matched = compute_match_score(
                        f"{j_copy.get('company', '')} {j_copy.get('job_location', '')} {j_copy.get('reason', '')}",
                        str(j_copy.get('title') or ''),
                        profile,
                    )
                    j_copy['score'] = sc
                    j_copy['matchedSkills'] = matched
                    rescore_jobs.append(j_copy)
                payload['jobs'] = rescore_jobs

    if payload is None:
        result = search_all_platforms(q, location, fresher, profile, selected_platforms=platforms_list, include_deep=include_deep)
        has_error = any(s.get('status') == 'error' for s in result.get('sources', []))
        if (result.get('liveKeysConfigured') or not include_deep) and not has_error:
            SearchCache.objects.update_or_create(
                cache_key=cache_key,
                defaults={
                    'query': q[:200],
                    'location': location[:120],
                    'fresher': fresher,
                    'platforms': platforms_key[:120],
                    'payload_json': result,
                },
            )
        payload = result

    gmail_jobs = _build_gmail_discovered_jobs(q, location, profile, platforms_list, owner=owner)
    merged_by_key: dict[str, dict] = {}
    for job in payload.get('jobs', []):
        dk = str(job.get('dedupe_key') or '').lower()
        if dk:
            merged_by_key[dk] = job
    gmail_added = 0
    for gj in gmail_jobs:
        dk = str(gj.get('dedupe_key') or '').lower()
        if dk and dk not in merged_by_key:
            merged_by_key[dk] = gj
            gmail_added += 1

    merged_jobs = sorted(
        merged_by_key.values(),
        key=lambda j: (int(j.get('score') or 0), _parse_posted_ts(j.get('posted_at'))),
        reverse=True,
    )
    if owner is not None and include_deep and merged_jobs:
        own_emails = _own_emails_set(profile, owner=owner)
        updated_cnt = enrich_jobs_batch(merged_jobs, limit=10, exclude_emails=own_emails)
        if updated_cnt:
            for ej in merged_jobs[:10]:
                dk = str(ej.get('dedupe_key') or '').strip()
                new_em = sanitize_apply_email(ej.get('apply_email'), exclude_emails=own_emails)
                new_ph = str(ej.get('apply_phone') or '').strip()
                if dk and (new_em or new_ph):
                    tj = _jobs_qs(owner).filter(dedupe_key=dk).first()
                    if tj:
                        changed = False
                        if new_em and not tj.apply_email:
                            tj.apply_email = new_em[:200]
                            changed = True
                        if new_ph and not tj.apply_phone:
                            tj.apply_phone = new_ph[:40]
                            changed = True
                        if changed:
                            tj.save(update_fields=['apply_email', 'apply_phone', 'updated_at'])
    gmail_only_count = sum(1 for j in gmail_jobs if j.get('fromGmail'))
    sources = list(payload.get('sources', []))
    if owner is not None:
        acct = _get_email_account(owner)
        sources.insert(0, {
            'name': 'My Gmail Alerts' if acct else 'Gmail Alerts',
            'count': gmail_only_count,
            'status': 'ok' if (gmail_only_count or (acct and acct.email) or (_is_owner_account(owner) and is_n8n_configured())) else 'optional_unconfigured',
        })

    return JsonResponse({
        'ok': True,
        'query': q,
        'location': location,
        'fresher': fresher,
        'cached': cached,
        'cachedAgeMinutes': cached_age_min,
        'cacheTtlHours': SEARCH_CACHE_TTL_HOURS,
        'deepMode': bool(payload.get('deepMode', True)),
        'jobs': merged_jobs,
        'sources': sources,
        'launchers': payload.get('launchers', []),
        'selectedPlatforms': payload.get('selectedPlatforms', platforms_list),
        'liveKeysConfigured': bool(payload.get('liveKeysConfigured')),
    })


@require_http_methods(['POST'])
def api_jobs_find_contact(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Company HR email / phone web search karne ke liye pehle Login ya Register karein.')
    profile = _get_profile(owner).to_dict()
    own_emails = _own_emails_set(profile, owner=owner)
    data = _json_body(request)
    job = data.get('job') if isinstance(data.get('job'), dict) else data
    bypass = bool(data.get('_bypassTestGuard')) if getattr(settings, 'DEBUG', False) else False
    res = enrich_job_contact(
        job if isinstance(job, dict) else {},
        allow_web_search=True,
        exclude_emails=own_emails,
        _bypass_test_guard=bypass,
    )
    found_email = sanitize_apply_email(res.get('apply_email'), exclude_emails=own_emails)
    found_phone = str(res.get('apply_phone') or '').strip()
    dk = str((job or {}).get('dedupe_key') or '').strip()
    if dk and (found_email or found_phone):
        tj = _jobs_qs(owner).filter(dedupe_key=dk).first()
        if tj:
            changed = False
            if found_email and not sanitize_apply_email(tj.apply_email, exclude_emails=own_emails):
                tj.apply_email = found_email[:200]
                changed = True
            if found_phone and not tj.apply_phone:
                tj.apply_phone = found_phone[:40]
                changed = True
            if changed:
                tj.save(update_fields=['apply_email', 'apply_phone', 'updated_at'])
    comp = str((job or {}).get('company') or 'Company').strip()
    found_any = bool(found_email or found_phone)
    parts = [p for p in [f'✉️ {found_email}' if found_email else '', f'📱 {found_phone}' if found_phone else ''] if p]
    return JsonResponse({
        'ok': True,
        'found': found_any,
        'apply_email': found_email,
        'apply_phone': found_phone,
        'companyDomain': res.get('company_domain') or '',
        'contactSource': res.get('contact_source') or '',
        'message': (
            f'{comp} ka public HR/contact mila: {" · ".join(parts)}'
            if found_any
            else f'{comp} ki public website/web search par direct HR email ya number nahi mila — Apply link se official portal use karein.'
        ),
    })


@require_http_methods(['POST'])
def api_jobs_match(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('AI JD Match aur Cover Letter dekhne ke liye pehle Login ya Register karein.')
    profile = _get_profile(owner).to_dict()
    data = _json_body(request)
    job = data.get('job') if isinstance(data.get('job'), dict) else {}
    use_ai = bool(data.get('useAi', False))
    analysis = analyze_jd_match(job, profile)

    if use_ai and _is_owner_account(owner) and is_n8n_configured():
        try:
            prompt = (
                f'Write a crisp, human-sounding tailored cover note (under 130 words) and 3 short bullet resume tips '
                f'for the role "{job.get("title", "")}" at "{job.get("company", "")}". '
                f'Job info: {str(job.get("description") or job.get("reason") or "")[:500]}. '
                f'Candidate skills: {", ".join(profile.get("skills") or [])}. Experience: {profile.get("experience", "")}.'
            )
            remote = n8n_chat(message=prompt, session_id=f'match-{make_dedupe_key(str(job.get("company", "")), str(job.get("title", "")))[:30]}', profile=profile, context_jobs=[job])
            ai_text = str(remote.get('reply') or '').strip()
            if ai_text:
                analysis['coverLetter'] = ai_text
                analysis['mode'] = 'n8n_gpt'
        except Exception as exc:
            analysis['aiFallbackReason'] = str(exc)[:120]

    return JsonResponse({'ok': True, **analysis})


@require_http_methods(['GET'])
def api_jobs_followups(request):
    owner = _owner_of(request)
    if owner is None:
        return JsonResponse({
            'ok': True,
            'authRequired': True,
            'today': today_ist(),
            'dueCount': 0,
            'due': [],
            'upcoming': [],
        })
    profile = _get_profile(owner).to_dict()
    today = today_ist()
    soon = add_days_ist(today, 3)
    jobs = list(_jobs_qs(owner).exclude(status__in=['rejected', 'offer']))
    due_now = []
    upcoming = []
    for j in jobs:
        if not j.followup_due:
            continue
        if j.followup_due <= today:
            days_over = 0
            try:
                days_over = max(0, (datetime.strptime(today, '%Y-%m-%d') - datetime.strptime(j.followup_due, '%Y-%m-%d')).days)
            except ValueError:
                pass
            name = profile.get('fullName') or '[Your Name]'
            subj = f'Following up on {j.title} application - {name}'
            body = (
                f'Hi {j.company} Hiring Team,\n\n'
                f'I hope you are doing well! I applied for the {j.title} position on {j.run_date or "last week"} and wanted to kindly follow up on my application status.\n\n'
                f'I remain very excited about the opportunity to contribute to {j.company}.\n'
                + (f'Resume: {profile["resumeUrl"]}\n' if profile.get('resumeUrl') else '')
                + f'\nBest regards,\n{name}\n'
                + ' | '.join(x for x in (profile.get('email'), profile.get('phone')) if x)
            )
            wa_url = build_whatsapp_url(j.apply_phone, f'Hi {j.company} team, main {name} hoon. {j.title} role ke liye apply kiya tha — update mil sakta hai kya?') if j.apply_phone else ''
            due_now.append({
                **j.to_dict(),
                'daysOverdue': days_over,
                'followupSubject': subj,
                'followupBody': body,
                'followupWaUrl': wa_url,
            })
        elif j.followup_due <= soon:
            upcoming.append(j.to_dict())
    return JsonResponse({
        'ok': True,
        'today': today,
        'dueCount': len(due_now),
        'due': due_now,
        'upcoming': upcoming,
    })


@require_http_methods(['GET', 'POST'])
def api_jobs_log(request):
    owner = _owner_of(request)
    if request.method == 'GET':
        if owner is None:
            return JsonResponse({
                'ok': True,
                'authRequired': True,
                'jobs': [],
                'counts': {
                    'total': 0, 'saved': 0, 'applied': 0, 'interview': 0,
                    'rejected': 0, 'offer': 0, 'responseRate': 0,
                    'withPhone': 0, 'withEmail': 0, 'followupsDue': 0,
                },
                'today': today_ist(),
                'synced': False,
                'syncError': None,
                'storageMode': _safe_status_for_user(None)['storageMode'],
            })
        sync_error = None
        synced = False
        if request.GET.get('sync') in ('1', 'true'):
            fetch_gmail = request.GET.get('fetch_gmail') in ('1', 'true')
            if _is_owner_account(owner) and is_n8n_configured():
                synced, sync_error = _sync_jobs_from_n8n(owner, fetch_gmail=fetch_gmail)
            elif fetch_gmail:
                acct = _get_email_account(owner)
                if acct and acct.email:
                    try:
                        sync_user_gmail_jobs(acct, _get_profile(owner).to_dict(), max_messages=20)
                        synced = True
                    except Exception as exc:
                        sync_error = str(exc)[:180]
        today = today_ist()
        profile_dict = _get_profile(owner).to_dict()
        own_emails = _own_emails_set(profile_dict, owner=owner)
        _jobs_qs(owner).filter(dedupe_key__in=DUMMY_TEST_DEDUPE_KEYS).delete()
        _jobs_qs(owner).filter(source__iexact='Manual Test').delete()
        jobs = []
        for j in _jobs_qs(owner):
            if _is_dummy_test_row(j.dedupe_key, j.source, j.reason):
                continue
            if j.status == 'saved' and is_non_job_social_row(j.title, j.company, j.reason, j.apply_url):
                continue
            d = j.to_dict()
            d['apply_email'] = sanitize_apply_email(d.get('apply_email'), exclude_emails=own_emails)
            jobs.append(d)
        applied_total = sum(1 for j in jobs if j['status'] in ('applied', 'interview', 'offer', 'rejected'))
        responded = sum(1 for j in jobs if j['status'] in ('interview', 'offer'))
        counts = {
            'total': len(jobs),
            'saved': sum(1 for j in jobs if j['status'] == 'saved'),
            'applied': sum(1 for j in jobs if j['status'] == 'applied'),
            'interview': sum(1 for j in jobs if j['status'] == 'interview'),
            'rejected': sum(1 for j in jobs if j['status'] == 'rejected'),
            'offer': sum(1 for j in jobs if j['status'] == 'offer'),
            'responseRate': int(round((responded / applied_total) * 100)) if applied_total else 0,
            'withPhone': sum(1 for j in jobs if clean_whatsapp_digits(j['apply_phone'])),
            'withEmail': sum(1 for j in jobs if '@' in (j['apply_email'] or '')),
            'followupsDue': sum(
                1 for j in jobs
                if j['followup_due'] and j['followup_due'] <= today and j['status'] not in ('rejected', 'offer')
            ),
        }
        return JsonResponse({
            'ok': True,
            'jobs': jobs,
            'counts': counts,
            'today': today,
            'synced': synced,
            'syncError': sync_error,
            'storageMode': _safe_status_for_user(owner)['storageMode'],
        })

    if owner is None:
        return _auth_required('Jobs save ya status update karne ke liye pehle Login ya Register karein.')
    data = _json_body(request)
    title = str(data.get('title') or '').strip()
    company = str(data.get('company') or '').strip()
    if not title or not company:
        return JsonResponse({'ok': False, 'error': 'Title and company are required.'}, status=400)

    dedupe_key = str(data.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()[:180]
    status = normalize_status(data.get('status'))
    run_date = str(data.get('run_date') or today_ist()).strip()
    followup_due = str(data.get('followup_due') or '').strip()
    if status == 'applied' and not followup_due:
        followup_due = add_days_ist(run_date, 7)

    raw_phone = str(data.get('apply_phone') or '').strip()
    clean_digits = clean_whatsapp_digits(raw_phone)
    stored_phone = f'+{clean_digits}' if clean_digits else raw_phone

    own_emails = _own_emails_set(_get_profile(owner).to_dict(), owner=owner)
    existing = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
    defaults = {
        **_clamp_tracked_fields({
            'title': title,
            'company': company,
            'job_location': str(data.get('job_location') or ''),
            'apply_url': str(data.get('apply_url') or ''),
            'apply_email': sanitize_apply_email(data.get('apply_email'), exclude_emails=own_emails),
            'apply_phone': stored_phone,
            'source': str(data.get('source') or 'UniJobHub Web'),
            'status': status,
            'run_date': run_date,
            'followup_due': followup_due,
        }),
        'score': max(0, min(10, int(data.get('score') or 0))),
        'reason': str(data.get('reason') or '').strip(),
    }
    if existing:
        for k, v in defaults.items():
            setattr(existing, k, v)
        existing.save()
        job, created = existing, False
    else:
        job = TrackedJob.objects.create(owner=owner, dedupe_key=dedupe_key, **defaults)
        created = True

    n8n_synced = False
    n8n_error = None
    if _is_owner_account(owner) and is_n8n_configured():
        try:
            remote = n8n_upsert_job(job.to_dict())
            if isinstance(remote.get('id'), int):
                job.n8n_row_id = remote['id']
                job.save(update_fields=['n8n_row_id'])
            n8n_synced = True
        except Exception as exc:
            n8n_error = str(exc)

    return JsonResponse({
        'ok': True,
        'created': created,
        'job': job.to_dict(),
        'n8nSynced': n8n_synced,
        'n8nError': n8n_error,
    })


@require_http_methods(['DELETE'])
def api_job_delete(request, dedupe_key: str):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Login required to delete saved jobs.')
    key = unquote(dedupe_key).lower().strip()
    deleted, _ = _jobs_qs(owner).filter(dedupe_key=key).delete()
    if not deleted and key != dedupe_key.lower().strip():
        key = dedupe_key.lower().strip()
        deleted, _ = _jobs_qs(owner).filter(dedupe_key=key).delete()
    if not deleted:
        return JsonResponse({'ok': False, 'error': 'Job not found.'}, status=404)
    if _is_owner_account(owner) and is_n8n_configured():
        try:
            n8n_delete_job(key)
        except Exception:
            pass
    return JsonResponse({'ok': True, 'deleted': key})


@require_http_methods(['POST'])
def api_jobs_parse(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('JD Paste & Parse karne ke liye pehle Login karein.')
    data = _json_body(request)
    raw_text = str(data.get('text') or '').strip()
    if not raw_text:
        return JsonResponse({'ok': False, 'error': 'Paste a job post or description first.'}, status=400)
    profile = _get_profile(owner).to_dict()
    parsed = parse_job_post_text(raw_text, profile)
    parsed['draft'] = build_application_draft(parsed, profile)
    parsed['dedupe_key'] = make_dedupe_key(parsed['company'], parsed['title'])
    existing = _jobs_qs(owner).filter(dedupe_key=parsed['dedupe_key']).first()
    parsed['alreadyTracked'] = existing.status if existing else ''
    return JsonResponse({'ok': True, 'parsed': parsed})


@require_http_methods(['GET'])
def api_whatsapp_queue(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('WhatsApp Queue dekhne ke liye pehle Login karein.')
    profile = _get_profile(owner).to_dict()
    return JsonResponse(_build_whatsapp_queue_payload(profile, owner))


@require_http_methods(['POST'])
def api_apply_whatsapp_sent(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('WhatsApp par apply karne ke liye pehle Login ya Register karein.')
    data = _json_body(request)
    dedupe_key = str(data.get('dedupe_key') or '').lower().strip()[:180]
    job = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
    if not job:
        title = str(data.get('title') or '').strip()
        company = str(data.get('company') or '').strip()
        if not title or not company:
            return JsonResponse({'ok': False, 'error': 'Job identifier required.'}, status=400)
        wa_fields = _clamp_tracked_fields({
            'dedupe_key': make_dedupe_key(company, title),
            'title': title,
            'company': company,
            'apply_phone': str(data.get('apply_phone') or ''),
            'apply_url': str(data.get('apply_url') or ''),
            'source': str(data.get('source') or 'WhatsApp Apply'),
        })
        job = TrackedJob.objects.create(owner=owner, **wa_fields)
    job.whatsapp_sent = True
    job.whatsapp_sent_at = datetime.now().strftime('%Y-%m-%d %H:%M IST')
    if job.status == 'saved':
        job.status = 'applied'
    if not job.run_date:
        job.run_date = today_ist()
    if not job.followup_due:
        job.followup_due = add_days_ist(today_ist(), 7)
    job.save()

    n8n_synced = False
    if _is_owner_account(owner) and is_n8n_configured():
        try:
            n8n_upsert_job(job.to_dict())
            n8n_synced = True
        except Exception:
            pass

    return JsonResponse({'ok': True, 'job': job.to_dict(), 'n8nSynced': n8n_synced})


@require_http_methods(['GET'])
def api_tracker_export_csv(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Tracker CSV export karne ke liye pehle Login karein.')

    def safe_cell(val) -> str:
        s = str(val if val is not None else '')
        # Neutralize CSV formula injection in Excel/Sheets
        if s and s[0] in ('=', '+', '-', '@', '\t', '\r'):
            return "'" + s
        return s

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        'Title', 'Company', 'Location', 'Status', 'Score', 'Source',
        'Apply URL', 'Apply Email', 'Apply Phone', 'WhatsApp Sent',
        'Run Date', 'Follow-up Due', 'Notes',
    ])
    for j in _jobs_qs(owner):
        writer.writerow([
            safe_cell(j.title), safe_cell(j.company), safe_cell(j.job_location),
            safe_cell(j.status), j.score, safe_cell(j.source),
            safe_cell(j.apply_url), safe_cell(j.apply_email), safe_cell(j.apply_phone),
            'Yes' if j.whatsapp_sent else 'No',
            safe_cell(j.run_date), safe_cell(j.followup_due), safe_cell(j.reason),
        ])
    resp = HttpResponse(buf.getvalue(), content_type='text/csv; charset=utf-8')
    resp['Content-Disposition'] = f'attachment; filename="unijobhub_tracker_{today_ist()}.csv"'
    return resp


@require_http_methods(['POST'])
def api_apply_email(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Recruiter ko email apply karne ke liye pehle Login ya Free Register karein.')
    data = _json_body(request)
    to = str(data.get('to') or '').strip()
    subject = str(data.get('subject') or '').strip()
    body = str(data.get('body') or '').strip()
    confirmed = bool(data.get('confirmed', False))
    job_meta = data.get('job') or {}

    if not confirmed:
        return JsonResponse({'ok': False, 'error': 'Explicit confirmation is required before sending email.'}, status=400)
    if not to or not re.match(r'^[^\s@]+@[^\s@]+\.[^\s@]+$', to) or not subject or not body:
        return JsonResponse({'ok': False, 'error': 'Valid recipient email, subject, and body are required.'}, status=400)

    own_emails = _own_emails_set(_get_profile(owner).to_dict(), owner=owner)
    if to.strip().lower() in own_emails:
        return JsonResponse({
            'ok': False,
            'error': 'Aap apni hi email par application nahi bhej sakte — recruiter/HR ki email daalo.',
        }, status=400)

    scam_flags = detect_scam_flags(f'{job_meta.get("title", "")} {job_meta.get("description", "")} {job_meta.get("reason", "")}')
    if scam_flags:
        return JsonResponse({
            'ok': False,
            'error': 'Blocked by scam guard: ' + ', '.join(scam_flags),
            'scamFlags': scam_flags,
        }, status=400)

    mailto_url = build_mailto_url(to, subject, body)
    sent_via = 'mailto_fallback'
    pending_approval = False
    cancelled = False
    message_id = ''
    n8n_error = None
    from_email = ''

    user_acct = _get_email_account(owner)
    user_send_error = None
    if user_acct and user_acct.email:
        try:
            send_res = send_via_user_gmail(user_acct, to_email=to, subject=subject, body_text=body)
            sent_via = 'user_gmail'
            message_id = str(send_res.get('messageId') or '')
            from_email = str(send_res.get('fromEmail') or user_acct.email)
        except Exception as exc:
            user_send_error = str(exc)
            n8n_error = user_send_error
    elif _is_owner_account(owner) and is_n8n_configured():
        try:
            res = n8n_send_email(
                to=to,
                subject=subject,
                body=body,
                confirmed=True,
                profile=_get_profile(owner).to_dict(),
            )
            if res.get('cancelled'):
                cancelled = True
                sent_via = 'n8n_cancelled'
            else:
                sent_via = 'n8n_gmail'
                message_id = str(res.get('messageId') or '')
        except Exception as exc:
            err_str = str(exc)
            if 'timed out' in err_str.lower() or 'timeout' in err_str.lower():
                pending_approval = True
                sent_via = 'n8n_pending_approval'
            else:
                n8n_error = err_str

    if user_send_error:
        return JsonResponse({
            'ok': False,
            'sent': False,
            'sentVia': 'user_gmail_error',
            'fromEmail': user_acct.email if user_acct else '',
            'mailtoUrl': mailto_url,
            'error': f'Aapki Gmail ({user_acct.email}) se mail send nahi ho paayi: {user_send_error[:180]}',
        }, status=502)

    # Log application in DB (and sync to owner n8n only for owner account) when Gmail actually sent
    tracked_job = None
    title = str(job_meta.get('title') or '').strip()
    company = str(job_meta.get('company') or '').strip()
    did_send = sent_via in ('user_gmail', 'n8n_gmail')
    if did_send and title and company:
        dedupe_key = str(job_meta.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()[:180]
        tracked_job = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
        email_defaults = {
            **_clamp_tracked_fields({
                'title': title,
                'company': company,
                'job_location': str(job_meta.get('job_location') or ''),
                'apply_url': str(job_meta.get('apply_url') or ''),
                'apply_email': to,
                'apply_phone': str(job_meta.get('apply_phone') or ''),
                'source': str(job_meta.get('source') or 'UniJobHub Web'),
                'status': 'applied',
                'run_date': today_ist(),
                'followup_due': add_days_ist(today_ist(), 7),
            }),
            'score': int(job_meta.get('score') or 0),
            'reason': f'Applied via Gmail from UniJobHub ({today_ist()})',
        }
        if tracked_job:
            for k, v in email_defaults.items():
                setattr(tracked_job, k, v)
            tracked_job.save()
        else:
            tracked_job = TrackedJob.objects.create(owner=owner, dedupe_key=dedupe_key, **email_defaults)
        if _is_owner_account(owner) and is_n8n_configured():
            try:
                n8n_upsert_job(tracked_job.to_dict())
            except Exception:
                pass

    return JsonResponse({
        'ok': True,
        'sent': did_send,
        'pendingApproval': pending_approval,
        'cancelled': cancelled,
        'sentVia': sent_via,
        'fromEmail': from_email,
        'messageId': message_id,
        'mailtoUrl': mailto_url,
        'n8nError': n8n_error,
        'job': tracked_job.to_dict() if tracked_job else None,
        'message': (
            f'Email sent via {from_email or "Gmail"} to {to} and logged as applied (follow-up in 7 days)!'
            if did_send
            else (
                'Confirmation email aapke Gmail par bhej diya gaya hai! Inbox mein "Approve & Send Email" click karte hi recruiter ko mail send ho jayegi.'
                if pending_approval
                else (
                    'Email cancelled in Gmail approval — nothing was sent.'
                    if cancelled
                    else 'Apna Gmail connect karne ke liye Profile mein jayein — abhi aapke device mail app (mailto:) khol rahe hain!'
                )
            )
        ),
    })


def _extract_named_target(lower: str) -> tuple[str, list[str]]:
    cleaned_target = re.sub(
        r'\b(job|jobs|opening|openings|role|position|company|ko|ka|ki|ke|par|pe|se|mein|me|to|for|on|via|'
        r'please|pls|bhai|yaar|aur|and|e?-?mails?|apply|bhej\w*|send\w*|karo|krdo|kardo|karna|krna|'
        r'krwa\w*|karwa\w*|khol\w*|open|draft\w*|dikhao|dikha|daskho|dekho|banao|bana\s*do|bhi|abhi|'
        r'is|ye|yeh|wal[aei]?|best|top|good|recruiter|hr|direct|official|mere|behalf|behave|auto|lagao|'
        r'search|find|dhund\w*|nikal\w*|pata|check|info|details?|contact|number|phone|web|laao|lao|mail\s*id)\b',
        ' ',
        lower,
    )
    cleaned_target = re.sub(r'[^a-z0-9]+', ' ', cleaned_target).strip()
    target_tokens = [t for t in cleaned_target.split() if len(t) >= 3]
    return cleaned_target, target_tokens


def _pick_apply_candidate(
    lower: str,
    pool: list[dict],
    own_emails: set[str],
    prefers_email: bool,
) -> tuple[dict | None, str]:
    """Select the target job for mail/apply commands by ordinal, company/title, or best email-bearing match."""
    safe_jobs = [j for j in pool if not j.get('scamFlags')]
    if not safe_jobs:
        return None, 'empty'

    def _valid_email(job: dict) -> str:
        return sanitize_apply_email(job.get('apply_email'), exclude_emails=own_emails)

    ordinal_rules = (
        (r'\b(pehli|pehla|first|1st|no\.?\s*1|number\s*1)\b', 0),
        (r'\b(doosri|dusri|dusra|doosra|second|2nd|no\.?\s*2|number\s*2)\b', 1),
        (r'\b(teesri|tisri|teesra|tisra|third|3rd|no\.?\s*3|number\s*3)\b', 2),
        (r'\b(chauthi|fourth|4th|no\.?\s*4|number\s*4)\b', 3),
        (r'\b(paanchvi|fifth|5th|no\.?\s*5|number\s*5)\b', 4),
    )
    for pat, idx in ordinal_rules:
        if re.search(pat, lower) and idx < len(safe_jobs):
            return safe_jobs[idx], 'ordinal'
    if re.search(r'\b(last|aakhri|akhri)\b', lower):
        return safe_jobs[-1], 'ordinal'

    cleaned_target, target_tokens = _extract_named_target(lower)
    if target_tokens:
        scored: list[tuple[tuple[int, int, int], dict]] = []
        for job in safe_jobs:
            comp = str(job.get('company') or '').lower()
            title = str(job.get('title') or '').lower()
            hay = f"{comp} {title} {str(job.get('source') or '').lower()}"
            phrase_pts = (6 if cleaned_target in comp else 0) + (4 if cleaned_target in title else 0)
            tok_pts = sum(2 if tok in comp else (1 if tok in hay else 0) for tok in target_tokens)
            total_match = phrase_pts + tok_pts
            if total_match > 0:
                rank = (total_match, 1 if _valid_email(job) else 0, int(job.get('score') or 0))
                scored.append((rank, job))
        if scored:
            scored.sort(key=lambda pair: pair[0], reverse=True)
            return scored[0][1], 'named'

    ranked = sorted(
        safe_jobs,
        key=lambda j: (
            (1 if _valid_email(j) else 0, int(j.get('score') or 0), 1 if j.get('apply_phone') else 0, j.get('posted_at') or '')
            if prefers_email
            else (int(j.get('score') or 0) + (2 if _valid_email(j) else 0) + (2 if j.get('apply_phone') else 0), j.get('posted_at') or '')
        ),
        reverse=True,
    )
    return ranked[0], 'best'


def _conversational_assistant_reply(message: str, lower: str, profile: dict, owner=None) -> str | None:
    """Handle natural Hinglish greetings, small talk, wellbeing checks, and resume-sharing chat."""
    has_actionable_command = bool(
        re.search(
            r'\b('
            r'jobs?\s*(?:dikha\w*|dhund\w*|search|find|fetch|nikal\w*|batao|list|laao|lao)'
            r'|(?:python|django|fastapi|react|node|java|sql|ml|ai|data\s*science|fresher|intern|remote)\b.*\b(?:jobs?|openings?|dikha\w*|dhund\w*|search|find|nikal\w*)'
            r'|sync\s*gmail|from\s*gmail|sirf\s+email|sirf\s+whi|saved\s+jobs|tracker|follow[\s-]?up'
            r'|mail\s*(?:kar\w*|kr\w*|bhej\w*|draft\w*|apply\w*)|email\s*(?:kar\w*|kr\w*|bhej\w*|draft\w*)'
            r'|whatsapp|wa\.me|best\s*job|top\s*job|apply\s*kar|mere\s*behalf|auto\s*apply'
            r')\b',
            lower,
        )
    )
    if has_actionable_command:
        return None

    name = str(profile.get('fullName') or '').strip()
    greet_name = f" **{name}**" if name and name.lower() not in ('your name', 'guest', 'friend') else ''
    role = str(profile.get('targetRole') or 'Python / Tech').strip()
    skills_list = profile.get('skills') or []
    skills_txt = ', '.join(str(s) for s in skills_list[:6]) or 'Python, SQL'
    resume_url = str(profile.get('resumeUrl') or '').strip()
    loc = str(profile.get('location') or 'India / Remote').strip()

    # Resume share / profile conversation ("apna resume share krdo me job share kr dunga")
    if (
        re.search(r'\b(resume|cv|biodata|portfolio|profile)\b', lower)
        and re.search(r'\b(share|bhej\w*|dikha\w*|do|de\s*do|de|add|kl?rdo|kar\s*do|kardo|job\s*share|dunga|dungi|kaise|kase)\b', lower)
        and not re.search(r'\b(upload|attach|parse)\b', lower)
    ):
        resume_line = f"`{resume_url}`" if resume_url else "Abhi profile mein saved nahi hai — **Profile & Setup -> Upload Resume PDF** se upload kar sakte ho (ya drive link daal do)."
        return (
            f"Hello{greet_name}! 😊 Bilkul, aapka career details aur resume context ready rakh kar main aapke liye matching jobs turant share kar sakta hoon:\n\n"
            f"- **Target Role:** {role} ({loc})\n"
            f"- **Skills:** {skills_txt}\n"
            f"- **Resume:** {resume_line}\n\n"
            "Agar aapke paas koi job post hai to upar **Add / Paste Job** mein paste kar do, ya bas likho **\"Python jobs dikhao\"** / **\"job mail karwao\"** — main matching jobs aur ready Email/WhatsApp draft share kar dunga!"
        )

    # Wellbeing / "kaise ho" / "kase ho" / "how are you" / "kya haal hai"
    if re.search(r'\b(k[ae]i?se\s*ho|kya\s*haal|how\s+are\s+you|how\s+r\s+u|sab\s*badhiya|sab\s*thik|sab\s*theek|kya\s*chal\s*rha|kya\s*chal\s*raha|theek\s*ho|thik\s*ho)\b', lower):
        return (
            f"Main bilkul theek hoon{greet_name}, shukriya! 😊 Aap kaise ho?\n"
            "Main aapka **UniJobHub AI Career Assistant** hoon — main aapki target role aur skills ke hisab se jobs dhundhne, resume match check karne, aur 1-click Email/WhatsApp apply karne mein help karta hoon.\n\n"
            f"Batao aaj **{role}** ke liye jobs dhundhein, ya kisi opening par mail draft ready karwaun?"
        )

    # Pure greetings ("hello", "hi", "hey", "namaste", "good morning", etc.)
    if re.match(r'^(?:hi+|hello+|hlo+|hey+|namaste|namaskar|salam|sat\s*sri\s*akal|good\s*(?:morning|afternoon|evening|night)|yo|hii+)[!.,?\s]*(?:bro|bhai|yaar|ji|sir|maam|assistant|ai|friend)?[!.,?\s]*$', lower):
        return (
            f"Hello{greet_name}! 👋 Kaise ho aap?\n"
            "Main aapka **UniJobHub AI Career Assistant** hoon — jobs dhundhne, aapke Gmail alerts laane, aur 1-click Email/WhatsApp apply karne mein poori help karta hoon.\n\n"
            "Aap mujhse normal baat bhi kar sakte ho ya seedha bolo: *\"Python jobs dikhao\"*, *\"Apna resume kaise upload karu\"*, ya *\"job mail krwa k dekho\"*!"
        )

    # Identity / capability / "kaun ho" / "kya kar sakte ho"
    if re.search(r'\b(kaun\s*ho|kon\s*ho|who\s+are\s+you|what\s+can\s+you\s+do|tum\s*kya|aap\s*kya|kya\s+karte\s+ho|introduce\s+yourself|apna\s+naam)\b', lower):
        return (
            f"Main **UniJobHub AI Career Assistant** hoon{greet_name}! 🤖✨\n"
            "Main aapki career search aur applying easy banane ke liye bana hoon:\n"
            "- **Live Job Search:** 18+ platforms + aapke Gmail job alerts se matching roles dhundhna\n"
            "- **1-Click Mail & WhatsApp Drafts:** Recruiter ke liye personalized email aur WhatsApp message ready karna\n"
            "- **Profile & Resume:** Resume parse karke skills match aur mock interview practice karwana\n\n"
            "Batao abhi kis cheez mein help karun?"
        )

    # Casual replies & thanks ("thik hu", "badhiya", "thanks", "ok", "nice")
    if re.match(r'^(?:(?:main|me|mein)\s*(?:bhi)?\s*)?(?:thik|theek|thk|badhiya|badiya|mast|good|fine|great|awesome|nice|cool|ok|okay|haan|han|ji|thanks|thank\s*you|thx|shukriya|dhanyawad|welcome|sahi\s*hai)(?:[\s,]*(?:hoon|hu|hun|hai|bhai|bro|ji|yaar|thanks|thank\s*you|thx|shukriya|bht\s*badhiya))*[!.,?\s]*$', lower):
        return (
            f"Bahut badhiya{greet_name}! 😊 Main hamesha ready hoon help karne ke liye.\n"
            "Jab bhi chaho bas bol dena — *\"Python jobs dikhao\"*, *\"job mail karwao\"*, ya apni pasand ka koi bhi role likh do!"
        )

    return None


def _local_assistant_reply(message: str, profile: dict, context_jobs: list[dict], owner=None, session_id: str = 'default') -> tuple[str, list[dict], dict | None]:
    """Smart local AI assistant fallback that works seamlessly without API keys."""
    lower = message.lower().strip()
    cards: list[dict] = []
    client_action: dict | None = None

    # 00R. Explicit Resume PDF Upload inside Assistant
    if re.search(r'\b(resume|cv|biodata)\b', lower) and re.search(r'\b(upload|attach|parse)\b', lower):
        if owner is None:
            return (
                '🔒 Resume PDF upload karne ke liye pehle Login ya Free Register karein!',
                [],
                {'type': 'require_auth', 'message': 'Resume upload karne ke liye pehle Login karein.'},
            )
        cards.append({
            'type': 'action_button',
            'action': 'upload_resume',
            'label': '📄 Choose Resume PDF (Auto-Fill & Match Jobs)',
        })
        return (
            "📄 Apna **Resume PDF** (max 5 MB) upload karne ke liye neeche **Choose Resume PDF** button dabao "
            "(ya chat box ke paas wala **📄 Upload icon** click karo).\n\n"
            "Upload hote hi main aapki **skills, experience aur profile auto-fill** karke turant matching jobs dikha dunga!",
            cards,
            {'type': 'open_resume_picker', 'preferLocal': True},
        )

    conv_reply = _conversational_assistant_reply(message, lower, profile, owner=owner)
    if conv_reply is not None:
        return conv_reply, cards, None

    # 0A. Live Gmail Inbox & n8n Sync
    if re.search(r'\b(sync gmail|gmail sync|refresh gmail|gmail se.*(?:nikal\w*|fetch|laao|lao|sync|check)|email se jobs nikal\w*)\b', lower):
        acct = _get_email_account(owner)
        synced = False
        err = None
        if acct and acct.email:
            try:
                sync_user_gmail_jobs(acct, profile, max_messages=20)
                synced = True
            except Exception as exc:
                err = str(exc)[:160]
        elif _is_owner_account(owner) and is_n8n_configured():
            synced, err = _sync_jobs_from_n8n(owner, fetch_gmail=True)
        gmail_jobs = _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner, gmail_only=True)
        gmail_jobs.sort(key=lambda j: (int(j.get('score') or 0), _parse_posted_ts(j.get('posted_at'))), reverse=True)
        if gmail_jobs:
            cards.append({'type': 'job_picks', 'jobs': gmail_jobs[:5]})
        client_action = {'type': 'sync_gmail', 'preferLocal': True}
        if synced:
            reply = (
                f"Gmail Alerts sync complete! Ab total **{len(gmail_jobs)} Gmail-fetched job(s)** ready hain "
                f"(LinkedIn / Indeed / Glassdoor / Naukri main tag + `From Gmail` badge ke saath)."
                + (f"\n⚠️ Note: {err}" if err else '')
            )
        elif not (acct and acct.email) and not _is_owner_account(owner):
            reply = (
                "Apna Gmail connect karne ke liye **Profile & Setup -> Connect My Gmail** mein jaao "
                "(Google se Sign In karo ya 16-digit Gmail App Password daalo) — phir main aapke inbox se saari real job alerts automatic fetch kar dunga!"
            )
        else:
            reply = (
                f"Abhi aapke account mein **{len(gmail_jobs)} Gmail alert job(s)** loaded hain."
                + (f" ({err})" if err else '')
            )
        return reply, cards, client_action

    # 0B. Filter / show "From Gmail" jobs
    if (
        re.search(r'\b(from gmail|gmail jobs|gmail wale|gmail wali|gmail alerts?|sirf gmail|only gmail)\b|\bgmail\s+se\b.*\b(aayi|aye|fetch|jobs?)\b', lower)
        and re.search(r'\b(dikhao|dikha|show|filter|karo|krdo|kardo|open|batao|list|whi|wohi|wo|sirf|only)\b', lower)
    ):
        gmail_jobs = _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner, gmail_only=True)
        gmail_jobs.sort(key=lambda j: (int(j.get('score') or 0), _parse_posted_ts(j.get('posted_at'))), reverse=True)
        if gmail_jobs:
            cards.append({'type': 'job_picks', 'jobs': gmail_jobs[:5]})
        client_action = {'type': 'filter_gmail', 'preferLocal': True}
        reply = (
            f"Yeh rahi **Gmail se fetched {len(gmail_jobs)} job(s)** (har ek par uska portal tag jaise LinkedIn/Indeed/Glassdoor aur alag `From Gmail` tag laga hai):"
            if gmail_jobs
            else "Abhi koi Gmail-fetched job database mein nahi dikh rahi. Live Gmail alerts ke liye `.env` mein `N8N_JOB_DHUNDO_API_KEY` active karke **\"Gmail se nayi jobs nikalo\"** bolo!"
        )
        return reply, cards, client_action

    # 0C. Filter by contact (Email / Phone / Any) — e.g. "sirf whi dikhao jisme mail ho", "mails kinme hai isme se"
    want_page_switch = bool(re.search(r'\b(page|tab|section|kholo|jao|jaa|chalo)\b', lower))
    if (
        re.search(r'\b(e?-?mails?|mail\s*ids?|gmail\s*ids?|hr\s*e?-?mails?)\b', lower)
        and re.search(r'\b(sirf|only|jisme|jinme|kisme|kinme|kis\s*me|kin\s*me|isme\s*se|inme\s*se|kaunsi|kaunse|kon\s*si|kon\s*se|konsi|konse|dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|whi|wohi|wo|wale|wali|batao|bata|list|check|hai|h)\b', lower)
        and not re.search(r'\b(bhej\w*|send\w*|draft\w*|apply|likh\w*|paste|update|add|daal\w*|dal\w*|set|gmail\s+se|from\s+gmail|krwa\w*|karwa\w*|khol\w*|open|pehli|first|1st|doosri|dusri|second|2nd|teesri|third|3rd|best|top|is\s+job|ye\s+job|search|dhund\w*|nikal\w*|pata|find|company|info|contact)\b|(?:ko|par|pe)\s+e?-?mail', lower)
    ):
        own_emails = _own_emails_set(profile, owner=owner)
        email_jobs = [j for j in (context_jobs or []) if sanitize_apply_email(j.get('apply_email'), exclude_emails=own_emails)]
        if not email_jobs:
            all_saved = _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner, gmail_only=False)
            email_jobs = [j for j in all_saved if sanitize_apply_email(j.get('apply_email'), exclude_emails=own_emails)]
        if email_jobs:
            cards.append({'type': 'job_picks', 'jobs': email_jobs[:6]})
        client_action = {'type': 'filter_contact', 'value': 'email', 'preferLocal': True, 'switchTab': want_page_switch}
        if email_jobs:
            lines = [f"Sirf recruiter email wali **{len(email_jobs)} job(s)** hain (direct **Mail** button ready hai):"]
            for idx, j in enumerate(email_jobs[:6], 1):
                lines.append(f"{idx}. **{j.get('title')}** @ {j.get('company')} — ✉️ `{j.get('apply_email')}` ({j.get('source')})")
            reply = '\n'.join(lines)
        else:
            reply = "Abhi current list mein direct email wali jobs nahi mili (saare platforms / Gmail sync check karo ya **Paste JD** se add karo)."
        return reply, cards, client_action

    if (
        re.search(r'\b(phones?|numbers?|mobiles?|wa\b|whatsapp)\b', lower)
        and re.search(r'\b(sirf|only|jisme|jinme|kisme|kinme|kis\s*me|kin\s*me|isme\s*se|inme\s*se|kaunsi|kaunse|kon\s*si|kon\s*se|konsi|konse|dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|whi|wohi|wo|wale|wali|batao|bata|list|check|hai|h)\b', lower)
        and not re.search(r'\b(bhejo|send|msg|message|call|update|add|daalo|set|queue|tab|page)\b', lower)
    ):
        phone_jobs = [j for j in (context_jobs or []) if clean_whatsapp_digits(j.get('apply_phone') or j.get('hr_phone'))]
        if not phone_jobs:
            all_saved = _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner, gmail_only=False)
            phone_jobs = [j for j in all_saved if clean_whatsapp_digits(j.get('apply_phone') or j.get('hr_phone'))]
        if phone_jobs:
            cards.append({'type': 'job_picks', 'jobs': phone_jobs[:6]})
        client_action = {'type': 'filter_contact', 'value': 'phone', 'preferLocal': True, 'switchTab': want_page_switch}
        if phone_jobs:
            lines = [f"Sirf phone/WhatsApp number wali **{len(phone_jobs)} job(s)** hain:"]
            for idx, j in enumerate(phone_jobs[:6], 1):
                ph = j.get('apply_phone') or j.get('hr_phone')
                lines.append(f"{idx}. **{j.get('title')}** @ {j.get('company')} — 📱 `{ph}` ({j.get('source')})")
            reply = '\n'.join(lines)
        else:
            reply = "Abhi current list mein phone number wali koi job nahi hai."
        return reply, cards, client_action

    # 0D. Web Search Company Contact ("Yoummday ki mail search karo", "GitLab ka HR contact info?")
    if (
        re.search(r'\b(find|dhund\w*|search|nikal\w*|laao|lao|pata|check|bata\w*|info|details?)\b', lower)
        and re.search(r'\b(hr\s*(?:e?-?mail|contact|number|phone)|company\s*(?:ki\s*|ka\s*)?(?:e?-?mail|contact|number|phone)|recruiter\s*(?:e?-?mail|contact|number|phone)|e?-?mail\s*id|contact\s*(?:info|details|e?-?mail|number|phone)|(?:e?-?mail|number|phone)\s*(?:search|dhund\w*|nikal\w*|find|pata|info))\b|(?:company|hr)\s+e?-?mail', lower)
        and not re.search(r'\b(sirf|only|jisme|jinme|from\s+gmail|gmail\s+se|sync\s+gmail|profile)\b', lower)
    ):
        if owner is None:
            return (
                '🔒 Company contact web search karne ke liye pehle Login ya Register karein!',
                [],
                {'type': 'require_auth', 'message': 'Contact search karne ke liye pehle Login karein.'},
            )
        own_emails = _own_emails_set(profile, owner=owner)
        pool = list(context_jobs or []) or _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner)
        target_phrase, target_tokens = _extract_named_target(lower)
        target, pick_kind = _pick_apply_candidate(lower, pool, own_emails, prefers_email=False)
        if target_tokens and pick_kind not in ('named', 'ordinal'):
            # Company wasn't in top context slice — search cached/company directly instead of falling back to an unrelated pool[0]!
            target = {
                'company': target_phrase.title(),
                'title': 'Careers / HR Contact',
                'dedupe_key': '',
                'apply_url': '',
                'source': 'Web Contact Search',
            }
        if not target:
            return 'Kis company ka HR email / number search karna hai? Company ka naam likho (jaise "GitLab ki company mail search karo")!', [], None
        enriched = enrich_job_contact(target, allow_web_search=True, exclude_emails=own_emails)
        updated = dict(target)
        if enriched.get('apply_email'):
            updated['apply_email'] = enriched['apply_email']
        if enriched.get('apply_phone'):
            updated['apply_phone'] = enriched['apply_phone']
        cards.append({'type': 'job_picks', 'jobs': [updated]})
        em_found = sanitize_apply_email(updated.get('apply_email'), exclude_emails=own_emails)
        ph_found = str(updated.get('apply_phone') or '').strip()
        if em_found or ph_found:
            dk = str(updated.get('dedupe_key') or '').strip()
            if dk:
                tj = _jobs_qs(owner).filter(dedupe_key=dk).first()
                if tj:
                    ch = False
                    if em_found and not sanitize_apply_email(tj.apply_email, exclude_emails=own_emails):
                        tj.apply_email = em_found[:200]
                        ch = True
                    if ph_found and not tj.apply_phone:
                        tj.apply_phone = ph_found[:40]
                        ch = True
                    if ch:
                        tj.save(update_fields=['apply_email', 'apply_phone', 'updated_at'])
            lines = [f"**{updated.get('company')}** ({updated.get('title')}) ke liye web/official page se contact details mili:"]
            if em_found:
                lines.append(f"- ✉️ Email: `{em_found}`")
            if ph_found:
                lines.append(f"- 📱 Phone: `{ph_found}`")
            if updated.get('apply_url'):
                lines.append(f"- 🔗 Apply Link: {updated.get('apply_url')}")
            return '\n'.join(lines), cards, None
        return (
            f"**{updated.get('company')}** ki official website aur web search check kiya, par public direct HR email/number nahi mila — "
            "neeche card ke **Apply** button se unke official portal par apply karein!",
            cards,
            None,
        )

    # 1. Batch WhatsApp scan ("job list me jiska number ho usko whatsapp msg bhejo")
    wants_email_only = bool(re.search(r'\b(e?-?mail|mail\b)', lower)) and not re.search(r'(whatsapp|wa\.me|phone|number)', lower)
    if re.search(r'(whatsapp|number|wa\.me|msg\s*bhejo|message\s*karo|saare\s*number)', lower) and not wants_email_only:
        q_payload = _build_whatsapp_queue_payload(profile, owner)
        cards.append({'type': 'whatsapp_batch', **q_payload})
        if q_payload['readyCount'] > 0:
            reply = (
                f"Job list scan complete! **{q_payload['readyCount']}** job(s) mein WhatsApp/phone number mila "
                f"({q_payload['skippedCount']} skipped kyunki number nahi tha).\n\n"
                "Neeche har number ke liye **cleaned +91 number, scam check, personalized message aur 1-click `wa.me` link** ready hai. "
                "WhatsApp Business Cloud API connected nahi hai, isliye ye free & zero-ban-risk 1-click links hain!"
            )
        else:
            reply = (
                f"Abhi job list ke **{q_payload['totalJobs']}** saved jobs mein se **kisi mein bhi phone/WhatsApp number (`apply_phone`) nahi hai**.\n\n"
                "Jaise hi tum **Add / Paste JD** button se phone number wala job post paste karoge (ya Tracker mein number edit karoge), "
                "yahan sabke liye instant **1-click WhatsApp links** ban jayenge!"
            )
        return reply, cards, None

    # 2. Best job apply / mail draft / apply on my behalf ("best job apply karo", "job mail krwao", "Yoummday ko mail bhejo")
    wants_mail_intent = bool(
        re.search(
            r'\b(?:e?-?mails?\s*(?:kar\w*|kr\w*|bhej\w*|send\w*|draft\w*|likh\w*|apply\w*|khol\w*|open)'
            r'|send\w*\s*(?:an?\s*)?e?-?mail'
            r'|apply\s*(?:via|by|through|with|on)?\s*e?-?mail'
            r'|mail\s*(?:apply|krwa\w*|karwa\w*|krdo|kardo|karo|bhej\w*|send\w*)'
            r'|(?:ko|par|pe)\s+e?-?mail)\b',
            lower,
        )
    ) and not re.search(
        r'\b(profile|connect|password|app\s*password|oauth|smtp|disconnect|settings?|filter|sirf|only|jisme|jinme|kisme|kinme|from\s+gmail|gmail\s+se)\b',
        lower,
    )
    if re.search(r'(best\s*job|top\s*job|apply\s*kar|mere\s*behalf|behave|auto\s*apply)', lower) or wants_mail_intent:
        if owner is None:
            return (
                '🔒 Job par apply karne ke liye pehle Login ya Free Register karein!',
                [],
                {'type': 'require_auth', 'message': 'Apply karne ke liye pehle Login karein.'},
            )
        own_emails = _own_emails_set(profile, owner=owner)
        prefers_email = bool(re.search(r'\b(e?-?mails?|draft\w*|bhej\w*|send\w*|mail)\b', lower))
        pool_map: dict[str, dict] = {}
        for idx_p, cj in enumerate(context_jobs or []):
            if isinstance(cj, dict):
                dk = str(cj.get('dedupe_key') or cj.get('id') or f"{cj.get('title','')}-{cj.get('company','')}-{idx_p}").strip().lower()
                if dk and dk not in pool_map:
                    pool_map[dk] = cj
        for gj in _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner):
            pool_map.setdefault(str(gj['dedupe_key']).lower(), gj)
        pool = list(pool_map.values())
        if not pool:
            res = search_all_platforms(profile.get('targetRole') or 'python data science', profile.get('location') or 'India', True, profile, include_deep=True)
            pool = res['jobs']
        best, _pick_kind = _pick_apply_candidate(lower, pool, own_emails, prefers_email)
        if not best:
            return 'Abhi koi safe matching job pool mein nahi mili. Pehle Discover tab mein live search chalao!', [], None
        valid_email = sanitize_apply_email(best.get('apply_email'), exclude_emails=own_emails)
        best_copy = dict(best, apply_email=valid_email)
        existing = _jobs_qs(owner).filter(dedupe_key=make_dedupe_key(best_copy.get('company', ''), best_copy.get('title', ''))).first()
        draft = build_application_draft(best_copy, profile)

        safe_pool = [j for j in pool if not j.get('scamFlags')]
        email_alts = [
            dict(j, apply_email=sanitize_apply_email(j.get('apply_email'), exclude_emails=own_emails))
            for j in safe_pool
            if sanitize_apply_email(j.get('apply_email'), exclude_emails=own_emails)
            and str(j.get('dedupe_key') or '').lower() != str(best_copy.get('dedupe_key') or '').lower()
        ]
        email_alts.sort(key=lambda j: int(j.get('score') or 0), reverse=True)
        other_picks = email_alts[:3] if (prefers_email or not valid_email) else [
            j for j in safe_pool if str(j.get('dedupe_key') or '').lower() != str(best_copy.get('dedupe_key') or '').lower()
        ][:2]

        cards.append({'type': 'job_picks', 'jobs': ([best_copy] + other_picks)[:4]})
        cards.append({
            'type': 'email_draft',
            'job': best_copy,
            'to': valid_email,
            'subject': draft['subject'],
            'body': draft['emailBody'],
            'whatsappUrl': build_whatsapp_url(best_copy.get('apply_phone', ''), draft['whatsappBody']) if best_copy.get('apply_phone') else '',
            'alreadyApplied': bool(existing and existing.status == 'applied'),
        })
        skills_str = ', '.join(best_copy.get('matchedSkills') or profile.get('skills', [])[:3])
        user_acct = _get_email_account(owner)
        acct_status = user_acct.to_status_dict() if user_acct else {}
        can_send = bool(acct_status.get('canSendEmail'))
        sender_hint = (
            f"\n- ✉️ **Email Draft Modal** open kar diya hai! Modal mein **Confirm & Send Gmail** dabao ya yahin chat mein `Confirm send` likho — mail **aapki Gmail (`{user_acct.email}`)** se send hogi."
            if (user_acct and user_acct.email and can_send)
            else (
                "\n- ✉️ **Email Draft Modal** open kar diya hai — Confirm & Send dabate hi Gmail confirmation ke baad send hogi."
                if _is_owner_account(owner)
                else "\n- ℹ️ **Email Draft Modal** open kar diya hai. Direct 1-click send ke liye **Profile -> My Gmail Access** mein apna Gmail connect karein (ya Mail App se bhejein)."
            )
        )
        alt_hint = ''
        if not valid_email and email_alts:
            alt_lines = [
                f"  - **{a.get('title')}** @ {a.get('company')} (`{a.get('apply_email')}`)"
                for a in email_alts[:3]
            ]
            alt_hint = '\n- 💡 **Direct Email wali jobs** bhi neeche cards mein di hain (1-click Mail ready):\n' + '\n'.join(alt_lines)
        extra = (
            f"\n- Direct Recruiter Email mila: `{valid_email}`{sender_hint}"
            if valid_email
            else (
                "\n- Is listing par board ne direct recruiter email ID nahi di hai (official portal apply hai)."
                "\n- Maine **Email Draft Modal** open kar diya hai (`To` field khaali hai — recruiter email daal kar **Confirm & Send Gmail** dabao, ya **Official Apply Portal** kholo)!"
                + alt_hint
            )
        )
        reply = (
            f"Maine **{best_copy.get('title')}** @ **{best_copy.get('company')}** ({best_copy.get('source', 'Live Feed')}) ke liye **Email Draft** ready kar diya hai (Match Score: **{best_copy.get('score', 0)}/10**):\n"
            f"- Location: {best_copy.get('job_location', 'Remote')}\n"
            f"- Matching skills: {skills_str or 'General alignment'}"
            + (f"\n- ⚠️ Warning: Is job par pehle se status `{existing.status}` logged hai!" if existing else '')
            + extra
        )
        client_action = {
            'type': 'open_apply_modal',
            'preferLocal': True,
            'job': best_copy,
            'to': valid_email,
            'subject': draft['subject'],
            'body': draft['emailBody'],
            'hasEmail': bool(valid_email),
            'focusTo': not bool(valid_email),
        }
        return reply, cards, client_action

    # 3. Tracker / follow-up status ("saved jobs", "follow up", "kitne apply")
    if re.search(r'(saved|tracker|applied|follow[\s-]?up|status|list\s*dikhao)', lower):
        jobs = list(_jobs_qs(owner))
        today = today_ist()
        overdue = [j for j in jobs if j.followup_due and j.followup_due <= today and j.status not in ('rejected', 'offer')]
        lines = [f"Tumhare tracker mein **{len(jobs)} jobs** hain (**{sum(1 for j in jobs if j.status == 'applied')} applied**, **{sum(1 for j in jobs if clean_whatsapp_digits(j.apply_phone))} with WhatsApp number**, **{len(overdue)} follow-up due**):"]
        for j in jobs[:8]:
            phone_tag = f' · 📱 {j.apply_phone}' if j.apply_phone else ''
            due_tag = f' · Follow-up: {j.followup_due}' if j.followup_due else ''
            gmail_tag = ' [From Gmail]' if _is_from_gmail_job(j.source, j.reason) else ''
            lines.append(f"- **{j.title}** @ {j.company} ({j.source}{gmail_tag}) — `{j.status}`{phone_tag}{due_tag}")
        return '\n'.join(lines), cards, None

    # 4. Job search on user's behalf
    if re.search(r'(search|dhund|find|job|opening|hiring|remote|fresher|intern|python|ml|data|react|django)', lower):
        cleaned_q = re.sub(r'\b(search|find|dhundo|dhund|jobs?|openings?|ke liye|mere|liye|karo|dikhao|please|pls|batao)\b', ' ', lower)
        cleaned_q = re.sub(r'\s+', ' ', cleaned_q).strip() or (profile.get('targetRole') or 'data science python')
        res = search_all_platforms(cleaned_q, profile.get('location') or 'India', 'fresher' in lower or 'intern' in lower, profile, include_deep=(owner is not None))
        gmail_matches = _build_gmail_discovered_jobs(cleaned_q, profile.get('location') or 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner)
        merged = {j['dedupe_key']: j for j in res['jobs']}
        for gj in gmail_matches:
            merged.setdefault(gj['dedupe_key'], gj)
        merged_list = sorted(merged.values(), key=lambda x: (int(x.get('score') or 0), _parse_posted_ts(x.get('posted_at'))), reverse=True)
        cards.append({'type': 'job_picks', 'jobs': merged_list[:5]})
        return (
            f"**{len(merged_list)} jobs** mili multiple platforms{' + Gmail Alerts' if owner else ''} se for *\"{cleaned_q}\"*!\n"
            "Neeche top matching picks hain — har card se **1-click Apply, Direct Mail, WhatsApp, ya Save** kar sakte ho. "
            "Agar kisi best job par draft banana ho to bas bolo: *\"best job apply karo\"*.",
            cards,
            None,
        )

    # 4B. Conversational follow-up ("dikhana", "show", "batao") using session history
    if re.match(r'^(?:dikhana|dikha\s*do|dikhao|dikha|show(?:\s+me|\s+them|\s+all)?|batao|bata|kaun\s*si(?:\s*hai)?|list|dikhaona)[!?.]*$', lower):
        prev_msgs = list(_chats_qs(owner).filter(session_id=session_id).order_by('-id')[:4])
        prev_blob = ' '.join((m.content or '').lower() for m in prev_msgs)
        gmail_jobs = _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner, gmail_only=True)
        pool = gmail_jobs if 'gmail' in prev_blob and gmail_jobs else (list(context_jobs or []) or _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner))
        if not pool:
            res = search_all_platforms(profile.get('targetRole') or 'python data science', profile.get('location') or 'India', True, profile, include_deep=(owner is not None))
            pool = res['jobs']
        pool.sort(key=lambda j: (int(j.get('score') or 0), _parse_posted_ts(j.get('posted_at'))), reverse=True)
        if pool:
            cards.append({'type': 'job_picks', 'jobs': pool[:5]})
            lines = [f"Yeh rahi top **{len(pool)} matching job(s)** (neeche cards par Apply / Mail / Save kar sakte ho):"]
            for idx, j in enumerate(pool[:5], 1):
                g = ' · `From Gmail`' if j.get('fromGmail') else ''
                lines.append(f"{idx}. **{j.get('title')}** @ {j.get('company')} ({j.get('source')}{g}) — {j.get('score', 0)}/10")
            return '\n'.join(lines), cards, {'type': 'filter_gmail' if ('gmail' in prev_blob and gmail_jobs) else 'show_discover', 'preferLocal': True}
        return 'Abhi database aur live feed mein koi matching job nahi mili — Search query ya Gmail sync try karo!', [], None

    # 5. Explicit help request ONLY — otherwise run smart pool/keyword search!
    if re.search(r'\b(help|madad|commands?|kya\s+kar\s+sakte)\b', lower):
        return (
            "Main tumhara **UniJobHub AI Career Assistant** hoon! Ready hoon poori site control karne aur madad karne ke liye.\n\n"
            "Yeh try karo:\n"
            "- *\"Gmail se nayi jobs nikalo\"* / *\"From Gmail jobs dikhao\"*\n"
            "- *\"Sirf whi dikhao jisme mail ho\"* / *\"Jisme number ho wo dikhao\"*\n"
            "- *\"Big 4 dikhao\"* / *\"Startups dikhao\"* / *\"Sirf LinkedIn dikhao\"*\n"
            "- *\"Remote Python Data Science fresher jobs dhundo\"*\n"
            "- *\"Best job apply karo\"* / *\"WhatsApp msg bhejo\"*",
            cards,
            None,
        )

    tokens = [
        t for t in re.split(r'[^a-z0-9]+', lower)
        if len(t) >= 3 and t not in {
            'hai', 'hain', 'karo', 'kardo', 'krdo', 'sirf', 'dikhao', 'dikhana',
            'wohi', 'whi', 'jisme', 'mujhe', 'abhi', 'kya', 'kaise', 'kase',
            'aap', 'tum', 'main', 'mein', 'mera', 'meri', 'mere', 'apna', 'apni',
            'hello', 'hey', 'hii', 'bro', 'bhai', 'yaar', 'share', 'please',
            'pls', 'help', 'madad', 'bataye', 'batao', 'dunga', 'dungi', 'ho',
        }
    ]
    pool = list(context_jobs or []) or _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner)
    hits = [j for j in pool if tokens and any(tok in f"{j.get('title','')} {j.get('company','')} {j.get('source','')} {j.get('reason','')}".lower() for tok in tokens)]
    if hits:
        cards.append({'type': 'job_picks', 'jobs': hits[:5]})
        return f"**{len(hits)} matching job(s)** dikha raha hoon (neeche Apply / Mail / Save kar sakte ho):", cards, {'type': 'show_discover', 'preferLocal': True}
    return (
        "Haan ji, main sun raha hoon! 😊 Agar aap normal baat kar rahe ho to welcome, aur agar main aapki **jobs dhundhne, resume check karne, ya recruiter ko mail draft karne** mein madad karun to bas role ya sawal likh do (jaise *\"Python jobs dikhao\"* ya *\"job mail krwa k dekho\"*).",
        cards,
        None,
    )


@require_http_methods(['GET', 'POST', 'DELETE'])
def api_assistant_chat(request):
    owner = _owner_of(request)
    session_id = (request.GET.get('sessionId') or 'default').strip()[:80]
    if owner is None:
        if request.method == 'GET':
            return JsonResponse({'ok': True, 'messages': [], 'n8nConfigured': False, 'guestMode': True})
        if request.method == 'DELETE':
            return JsonResponse({'ok': True, 'cleared': True})
        data = _json_body(request)
        message = str(data.get('message') or '').strip()
        if not message:
            return JsonResponse({'ok': False, 'error': 'Message cannot be empty.'}, status=400)
        low = message.lower()
        protected_kw = (
            'apply', 'gmail', 'mail bhej', 'send mail', 'whatsapp', 'wa queue',
            'deep search', 'tracker', 'save ', 'saved', 'followup',
            'mock interview', 'match', 'paste jd', 'sync', 'my profile',
        )
        if any(k in low for k in protected_kw):
            return JsonResponse({
                'ok': True,
                'userMessage': {'role': 'user', 'content': message, 'source': 'user', 'timestamp': ''},
                'assistantMessage': {
                    'role': 'assistant',
                    'content': (
                        '🔒 **Login Required**\n\n'
                        'Deep Search, Gmail Job Alerts, Apply / Mail / WhatsApp aur Personal Tracker sirf logged-in users ke liye hai — '
                        'taaki aapka data aur email privacy bilkul safe rahe.\n\n'
                        'Upar **Login / Free Register** button par click karke apna account banao (ya Google se connect karo), phir yeh command turant chalegi!'
                    ),
                    'source': 'local',
                    'cards': [],
                    'timestamp': '',
                },
                'source': 'local',
                'clientAction': {'type': 'require_auth', 'message': 'Is feature ke liye Login ya Register karein.'},
            })
        profile = _get_profile(None).to_dict()
        context_jobs = data.get('contextJobs') if isinstance(data.get('contextJobs'), list) else []
        local_reply, local_cards, client_action = _local_assistant_reply(message, profile, context_jobs[:12], None, session_id=session_id)
        return JsonResponse({
            'ok': True,
            'userMessage': {'role': 'user', 'content': message, 'source': 'user', 'timestamp': ''},
            'assistantMessage': {
                'role': 'assistant',
                'content': local_reply,
                'source': 'local',
                'cards': local_cards,
                'timestamp': '',
            },
            'source': 'local',
            'clientAction': client_action,
        })

    is_owner_acct = _is_owner_account(owner)
    if request.method == 'GET':
        msgs = [m.to_dict() for m in _chats_qs(owner).filter(session_id=session_id)[:100]]
        return JsonResponse({'ok': True, 'messages': msgs, 'n8nConfigured': bool(is_owner_acct and is_n8n_configured())})

    if request.method == 'DELETE':
        _chats_qs(owner).filter(session_id=session_id).delete()
        return JsonResponse({'ok': True, 'cleared': True})

    data = _json_body(request)
    message = str(data.get('message') or '').strip()
    session_id = str(data.get('sessionId') or session_id or 'default').strip()[:80]
    context_jobs = data.get('contextJobs') if isinstance(data.get('contextJobs'), list) else []
    if not message:
        return JsonResponse({'ok': False, 'error': 'Message cannot be empty.'}, status=400)

    profile = _get_profile(owner).to_dict()
    user_msg = ChatMessage.objects.create(owner=owner, session_id=session_id, role='user', content=message, source='user')

    merged_ctx_map: dict[str, dict] = {}
    for idx_cj, cj in enumerate(context_jobs):
        if isinstance(cj, dict):
            dk = str(cj.get('dedupe_key') or cj.get('id') or f"{cj.get('title','')}-{cj.get('company','')}-{idx_cj}").strip().lower()
            if dk and dk not in merged_ctx_map:
                merged_ctx_map[dk] = cj
    db_tail = []
    for gj in _build_gmail_discovered_jobs('', 'India', profile, list(ALL_PLATFORM_KEYS), owner=owner)[:30]:
        gdk = str(gj['dedupe_key']).lower()
        if gdk not in merged_ctx_map:
            db_tail.append(gj)
    db_tail.sort(key=lambda x: int(x.get('score') or 0), reverse=True)
    enriched_context = list(merged_ctx_map.values())[:45] + db_tail[:25]

    cards: list[dict] = []
    source = 'local'
    reply_text = ''
    n8n_error = None

    local_reply, local_cards, client_action = _local_assistant_reply(message, profile, enriched_context, owner, session_id=session_id)
    cards = local_cards

    if is_owner_acct and is_n8n_configured() and not (client_action and client_action.get('preferLocal')):
        try:
            remote = n8n_chat(
                message=message,
                session_id=session_id,
                profile=profile,
                context_jobs=enriched_context,
            )
            reply_text = str(remote.get('reply') or '').strip() or local_reply
            source = 'n8n'
        except Exception as exc:
            err_str = str(exc)
            if 'timed out' in err_str.lower() or 'timeout' in err_str.lower():
                reply_text = (
                    'Confirmation email aapke Gmail inbox par bhej diya gaya hai! '
                    'Wahan **"Approve & Send Email"** dabate hi recruiter ko email send ho jayegi '
                    '(ya **"Cancel"** se rok sakte ho).'
                )
                source = 'n8n'
                cards = []
            else:
                n8n_error = err_str
                reply_text = local_reply
                source = 'local'
    else:
        reply_text = local_reply

    assistant_msg = ChatMessage.objects.create(
        owner=owner,
        session_id=session_id,
        role='assistant',
        content=reply_text,
        source=source,
        cards_json=cards,
    )

    return JsonResponse({
        'ok': True,
        'userMessage': user_msg.to_dict(),
        'assistantMessage': assistant_msg.to_dict(),
        'source': source,
        'n8nError': n8n_error,
        'clientAction': client_action,
    })


@require_http_methods(['POST'])
def api_assistant_voice(request):
    owner = _owner_of(request)
    if owner is None:
        return _auth_required('Live Voice / Mock Interview ke liye pehle Login karein.')
    data = _json_body(request)
    message = str(data.get('message') or '').strip()
    session_id = str(data.get('sessionId') or 'voice-job-dhundo').strip()[:60]
    mode = str(data.get('mode') or 'career_coach').strip()
    lang = str(data.get('lang') or 'hi-IN').strip()
    job = data.get('job') if isinstance(data.get('job'), dict) else {}
    turn_index = int(data.get('turnIndex') or 0)
    if not message:
        return JsonResponse({'ok': False, 'error': 'Empty transcript.'}, status=400)

    if mode == 'mock_interview' and job:
        profile = _get_profile(owner).to_dict()
        if _is_owner_account(owner) and is_n8n_configured():
            try:
                prompt = (
                    f'You are taking a short live Hindi/Hinglish mock interview for "{job.get("title", "")}" at "{job.get("company", "")}". '
                    f'JD snippet: {str(job.get("description") or job.get("reason") or "")[:400]}. '
                    f'Candidate answer: "{message}". '
                    f'Give 1 sentence of honest feedback and ask 1 crisp next interview question (under 75 words total).'
                    + (' Also give final readiness score out of 10.' if turn_index >= 3 else '')
                )
                res = n8n_chat(message=prompt, session_id=session_id, profile=profile, context_jobs=[job])
                reply = str(res.get('reply') or '').strip()
                if reply:
                    return JsonResponse({'ok': True, 'reply': reply, 'source': 'n8n_mock_interview'})
            except Exception:
                pass
        return JsonResponse({
            'ok': True,
            'reply': build_local_interview_reply(job, message, turn_index),
            'source': 'local_mock_interview',
        })

    if not _is_owner_account(owner):
        return JsonResponse({
            'ok': True,
            'reply': 'Voice coach ready hai! "Search Python jobs", "Deep search karo", ya "Apply best job" bolo.',
            'source': 'local_voice',
        })
    try:
        res = n8n_voice_chat(message=message, session_id=session_id, mode=mode, lang=lang)
        return JsonResponse({'ok': True, 'reply': res.get('reply', ''), 'source': 'n8n_voice'})
    except Exception as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=503)
