"""Views and JSON API endpoints for the Job Dhundo Django application."""
from __future__ import annotations

import csv
import io
import json
import os
import re
from datetime import datetime, timedelta
from urllib.parse import unquote

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods

from .models import ChatMessage, SearchCache, TrackedJob, UserProfile
from .services.n8n_client import (
    get_integration_status,
    is_n8n_configured,
    n8n_chat,
    n8n_list_jobs,
    n8n_send_email,
    n8n_upsert_job,
    n8n_voice_chat,
)
from .services.platforms import parse_selected_platforms, search_all_platforms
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
    detect_scam_flags,
    format_phone_display,
    make_dedupe_key,
    normalize_status,
    parse_job_post_text,
    today_ist,
)


SEARCH_CACHE_TTL_HOURS = 6


def _owner_of(request):
    user = getattr(request, 'user', None)
    return user if (user is not None and user.is_authenticated) else None


def _get_profile(owner=None) -> UserProfile:
    if owner is not None:
        profile, _ = UserProfile.objects.get_or_create(
            owner=owner,
            defaults={
                'full_name': owner.get_full_name() or owner.username,
                'email': owner.email or '',
            },
        )
        return profile
    profile = UserProfile.objects.filter(owner__isnull=True).order_by('id').first()
    if profile:
        return profile
    return UserProfile.objects.create(
        owner=None,
        full_name=os.getenv('DEFAULT_PROFILE_NAME', '').strip() or 'Your Name',
        email=os.getenv('DEFAULT_PROFILE_EMAIL', '').strip(),
        phone=os.getenv('DEFAULT_PROFILE_PHONE', '').strip(),
        resume_url=os.getenv('DEFAULT_RESUME_URL', '').strip(),
    )


def _jobs_qs(owner=None):
    return TrackedJob.objects.filter(owner=owner) if owner is not None else TrackedJob.objects.filter(owner__isnull=True)


def _chats_qs(owner=None):
    return ChatMessage.objects.filter(owner=owner) if owner is not None else ChatMessage.objects.filter(owner__isnull=True)


def _json_body(request) -> dict:
    try:
        return json.loads(request.body.decode('utf-8') or '{}')
    except (ValueError, UnicodeDecodeError):
        return {}


def _sync_jobs_from_n8n(owner=None) -> tuple[bool, str | None]:
    if owner is not None or not is_n8n_configured():
        return False, None
    try:
        remote_rows = n8n_list_jobs()
        for r in remote_rows:
            title = str(r.get('title') or '').strip()
            company = str(r.get('company') or '').strip()
            dedupe_key = str(r.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()
            if not dedupe_key:
                continue
            existing = _jobs_qs(None).filter(dedupe_key=dedupe_key).first()
            if existing:
                existing.title = title or existing.title
                existing.company = company or existing.company
                existing.job_location = str(r.get('job_location') or existing.job_location)
                existing.apply_url = str(r.get('apply_url') or existing.apply_url)
                existing.apply_email = str(r.get('apply_email') or existing.apply_email)
                if str(r.get('apply_phone') or '').strip():
                    existing.apply_phone = str(r.get('apply_phone')).strip()
                existing.source = str(r.get('source') or existing.source)
                existing.score = int(r.get('score') if r.get('score') is not None else existing.score)
                existing.status = normalize_status(r.get('status') or existing.status)
                existing.reason = str(r.get('reason') or existing.reason)
                existing.run_date = str(r.get('run_date') or existing.run_date)
                existing.followup_due = str(r.get('followup_due') or existing.followup_due)
                existing.n8n_row_id = r.get('id') if isinstance(r.get('id'), int) else existing.n8n_row_id
                existing.save()
            else:
                TrackedJob.objects.create(
                    owner=None,
                    dedupe_key=dedupe_key,
                    title=title or 'Untitled Role',
                    company=company or 'Unknown Company',
                    job_location=str(r.get('job_location') or ''),
                    apply_url=str(r.get('apply_url') or ''),
                    apply_email=str(r.get('apply_email') or ''),
                    apply_phone=str(r.get('apply_phone') or ''),
                    source=str(r.get('source') or 'n8n'),
                    score=int(r.get('score') or 0),
                    status=normalize_status(r.get('status')),
                    reason=str(r.get('reason') or ''),
                    run_date=str(r.get('run_date') or today_ist()),
                    followup_due=str(r.get('followup_due') or ''),
                    n8n_row_id=r.get('id') if isinstance(r.get('id'), int) else None,
                )
        return True, None
    except Exception as exc:
        return False, str(exc)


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


@ensure_csrf_cookie
def index(request):
    owner = _owner_of(request)
    profile = _get_profile(owner)
    return render(
        request,
        'jobs/index.html',
        {
            'initial_status': get_integration_status(),
            'profile_name': profile.full_name,
        },
    )


@require_http_methods(['GET'])
def api_status(request):
    owner = _owner_of(request)
    return JsonResponse({
        'ok': True,
        **get_integration_status(),
        'authenticated': owner is not None,
        'username': owner.username if owner else '',
    })


@require_http_methods(['GET'])
def api_auth_me(request):
    owner = _owner_of(request)
    return JsonResponse({
        'ok': True,
        'authenticated': owner is not None,
        'username': owner.username if owner else '',
        'email': owner.email if owner else '',
    })


@require_http_methods(['POST'])
def api_auth_signup(request):
    data = _json_body(request)
    username = str(data.get('username') or '').strip()[:40]
    email = str(data.get('email') or '').strip()
    password = str(data.get('password') or '')
    if not re.match(r'^[a-zA-Z0-9._-]{3,40}$', username):
        return JsonResponse({'ok': False, 'error': 'Username must be 3–40 letters/numbers (._- allowed).'}, status=400)
    if len(password) < 6:
        return JsonResponse({'ok': False, 'error': 'Password must be at least 6 characters.'}, status=400)
    User = get_user_model()
    if User.objects.filter(username__iexact=username).exists():
        return JsonResponse({'ok': False, 'error': 'Username already exists. Please sign in.'}, status=400)
    user = User.objects.create_user(username=username, email=email, password=password)
    login(request, user)
    profile = _get_profile(user)
    return JsonResponse({'ok': True, 'authenticated': True, 'username': user.username, 'email': user.email, 'profile': profile.to_dict()})


@require_http_methods(['POST'])
def api_auth_login(request):
    data = _json_body(request)
    username = str(data.get('username') or '').strip()
    password = str(data.get('password') or '')
    user = authenticate(request, username=username, password=password)
    if not user:
        return JsonResponse({'ok': False, 'error': 'Invalid username or password.'}, status=401)
    login(request, user)
    profile = _get_profile(user)
    return JsonResponse({'ok': True, 'authenticated': True, 'username': user.username, 'email': user.email, 'profile': profile.to_dict()})


@require_http_methods(['POST'])
def api_auth_logout(request):
    logout(request)
    return JsonResponse({'ok': True, 'authenticated': False})


@require_http_methods(['GET', 'PUT', 'POST'])
def api_profile(request):
    owner = _owner_of(request)
    profile = _get_profile(owner)
    if request.method == 'GET':
        return JsonResponse({'ok': True, 'profile': profile.to_dict()})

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
    return JsonResponse({
        'ok': True,
        'profile': profile.to_dict(),
        'extractedFields': sorted(ext.keys()),
        'pages': parsed['pages'],
    })


@require_http_methods(['GET'])
def api_jobs_search(request):
    owner = _owner_of(request)
    profile = _get_profile(owner).to_dict()
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip() or 'India'
    fresher = request.GET.get('fresher', '0').lower() in ('1', 'true', 'yes')
    refresh = request.GET.get('refresh', '0').lower() in ('1', 'true', 'yes')
    platforms_list = parse_selected_platforms(request.GET.get('platforms', '').strip() or None)
    platforms_key = ','.join(sorted(platforms_list))
    cache_key = f'{(q or "jobs").lower()[:120]}|{location.lower()[:60]}|{int(fresher)}|{platforms_key}'

    if not refresh:
        cutoff = timezone.now() - timedelta(hours=SEARCH_CACHE_TTL_HOURS)
        entry = SearchCache.objects.filter(cache_key=cache_key, updated_at__gte=cutoff).first()
        if entry and isinstance(entry.payload_json, dict) and entry.payload_json.get('jobs') is not None:
            age_min = max(0, int((timezone.now() - entry.updated_at).total_seconds() // 60))
            return JsonResponse({
                'ok': True,
                'query': q,
                'location': location,
                'fresher': fresher,
                'cached': True,
                'cachedAgeMinutes': age_min,
                'cacheTtlHours': SEARCH_CACHE_TTL_HOURS,
                **entry.payload_json,
            })

    result = search_all_platforms(q, location, fresher, profile, selected_platforms=platforms_list)
    has_error = any(s.get('status') == 'error' for s in result.get('sources', []))
    if result.get('liveKeysConfigured') and not has_error:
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
    return JsonResponse({
        'ok': True,
        'query': q,
        'location': location,
        'fresher': fresher,
        'cached': False,
        'cachedAgeMinutes': 0,
        'cacheTtlHours': SEARCH_CACHE_TTL_HOURS,
        **result,
    })


@require_http_methods(['POST'])
def api_jobs_match(request):
    owner = _owner_of(request)
    profile = _get_profile(owner).to_dict()
    data = _json_body(request)
    job = data.get('job') if isinstance(data.get('job'), dict) else {}
    use_ai = bool(data.get('useAi', False))
    analysis = analyze_jd_match(job, profile)

    if use_ai and is_n8n_configured():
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
        sync_error = None
        synced = False
        if request.GET.get('sync') in ('1', 'true'):
            synced, sync_error = _sync_jobs_from_n8n(owner)
        today = today_ist()
        jobs = [j.to_dict() for j in _jobs_qs(owner)]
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
            'storageMode': get_integration_status()['storageMode'],
        })

    data = _json_body(request)
    title = str(data.get('title') or '').strip()
    company = str(data.get('company') or '').strip()
    if not title or not company:
        return JsonResponse({'ok': False, 'error': 'Title and company are required.'}, status=400)

    dedupe_key = str(data.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()
    status = normalize_status(data.get('status'))
    run_date = str(data.get('run_date') or today_ist()).strip()
    followup_due = str(data.get('followup_due') or '').strip()
    if status == 'applied' and not followup_due:
        followup_due = add_days_ist(run_date, 7)

    raw_phone = str(data.get('apply_phone') or '').strip()
    clean_digits = clean_whatsapp_digits(raw_phone)
    stored_phone = f'+{clean_digits}' if clean_digits else raw_phone

    existing = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
    defaults = {
        'title': title[:200],
        'company': company[:160],
        'job_location': str(data.get('job_location') or '').strip()[:180],
        'apply_url': str(data.get('apply_url') or '').strip()[:800],
        'apply_email': str(data.get('apply_email') or '').strip()[:200],
        'apply_phone': stored_phone[:40],
        'source': str(data.get('source') or 'Job Dhundo Web').strip()[:80],
        'score': max(0, min(10, int(data.get('score') or 0))),
        'status': status,
        'reason': str(data.get('reason') or '').strip(),
        'run_date': run_date,
        'followup_due': followup_due,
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
    if owner is None and is_n8n_configured():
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
    key = unquote(dedupe_key).lower().strip()
    deleted, _ = _jobs_qs(owner).filter(dedupe_key=key).delete()
    if not deleted and key != dedupe_key.lower().strip():
        deleted, _ = _jobs_qs(owner).filter(dedupe_key=dedupe_key.lower().strip()).delete()
    if not deleted:
        return JsonResponse({'ok': False, 'error': 'Job not found.'}, status=404)
    return JsonResponse({'ok': True, 'deleted': key})


@require_http_methods(['POST'])
def api_jobs_parse(request):
    owner = _owner_of(request)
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
    profile = _get_profile(owner).to_dict()
    return JsonResponse(_build_whatsapp_queue_payload(profile, owner))


@require_http_methods(['POST'])
def api_apply_whatsapp_sent(request):
    owner = _owner_of(request)
    data = _json_body(request)
    dedupe_key = str(data.get('dedupe_key') or '').lower().strip()
    job = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
    if not job:
        title = str(data.get('title') or '').strip()
        company = str(data.get('company') or '').strip()
        if not title or not company:
            return JsonResponse({'ok': False, 'error': 'Job identifier required.'}, status=400)
        job = TrackedJob.objects.create(
            owner=owner,
            dedupe_key=make_dedupe_key(company, title),
            title=title,
            company=company,
            apply_phone=str(data.get('apply_phone') or '').strip(),
            apply_url=str(data.get('apply_url') or '').strip(),
            source=str(data.get('source') or 'WhatsApp Apply').strip(),
        )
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
    if owner is None and is_n8n_configured():
        try:
            n8n_upsert_job(job.to_dict())
            n8n_synced = True
        except Exception:
            pass

    return JsonResponse({'ok': True, 'job': job.to_dict(), 'n8nSynced': n8n_synced})


@require_http_methods(['GET'])
def api_tracker_export_csv(request):
    owner = _owner_of(request)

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
    resp['Content-Disposition'] = f'attachment; filename="job_dhundo_tracker_{today_ist()}.csv"'
    return resp


@require_http_methods(['POST'])
def api_apply_email(request):
    owner = _owner_of(request)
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

    if is_n8n_configured():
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

    # Log application in SQLite (and sync to n8n) when Gmail actually sent
    tracked_job = None
    title = str(job_meta.get('title') or '').strip()
    company = str(job_meta.get('company') or '').strip()
    if sent_via == 'n8n_gmail' and title and company:
        dedupe_key = str(job_meta.get('dedupe_key') or make_dedupe_key(company, title)).lower().strip()
        tracked_job = _jobs_qs(owner).filter(dedupe_key=dedupe_key).first()
        email_defaults = {
            'title': title,
            'company': company,
            'job_location': str(job_meta.get('job_location') or ''),
            'apply_url': str(job_meta.get('apply_url') or ''),
            'apply_email': to,
            'apply_phone': str(job_meta.get('apply_phone') or ''),
            'source': str(job_meta.get('source') or 'Job Dhundo Web'),
            'score': int(job_meta.get('score') or 0),
            'status': 'applied',
            'reason': f'Applied via 1-click Gmail from Job Dhundo ({today_ist()})',
            'run_date': today_ist(),
            'followup_due': add_days_ist(today_ist(), 7),
        }
        if tracked_job:
            for k, v in email_defaults.items():
                setattr(tracked_job, k, v)
            tracked_job.save()
        else:
            tracked_job = TrackedJob.objects.create(owner=owner, dedupe_key=dedupe_key, **email_defaults)
        if owner is None:
            try:
                n8n_upsert_job(tracked_job.to_dict())
            except Exception:
                pass

    return JsonResponse({
        'ok': True,
        'sent': sent_via == 'n8n_gmail',
        'pendingApproval': pending_approval,
        'cancelled': cancelled,
        'sentVia': sent_via,
        'messageId': message_id,
        'mailtoUrl': mailto_url,
        'n8nError': n8n_error,
        'job': tracked_job.to_dict() if tracked_job else None,
        'message': (
            f'Email sent via Gmail to {to} and logged as applied (follow-up in 7 days)!'
            if sent_via == 'n8n_gmail'
            else (
                'Confirmation email aapke Gmail par bhej diya gaya hai! Inbox mein "Approve & Send Email" click karte hi recruiter ko mail send ho jayegi.'
                if pending_approval
                else (
                    'Email cancelled in Gmail approval — nothing was sent.'
                    if cancelled
                    else 'n8n Gmail API key not configured yet — opening pre-filled mail client link (mailto:) instead!'
                )
            )
        ),
    })


def _local_assistant_reply(message: str, profile: dict, context_jobs: list[dict], owner=None) -> tuple[str, list[dict]]:
    """Smart local AI assistant fallback that works seamlessly without API keys."""
    lower = message.lower()
    cards: list[dict] = []

    # 1. Batch WhatsApp scan ("job list me jiska number ho usko whatsapp msg bhejo")
    if re.search(r'(whatsapp|number|wa\.me|msg\s*bhejo|message\s*karo|saare\s*number)', lower):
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
        return reply, cards

    # 2. Best job apply / apply on my behalf ("best job apply karo", "mere behalf pe apply")
    if re.search(r'(best\s*job|top\s*job|apply\s*kar|mere\s*behalf|behave|auto\s*apply)', lower):
        pool = list(context_jobs or [])
        if not pool:
            res = search_all_platforms(profile.get('targetRole') or 'python data science', profile.get('location') or 'India', True, profile)
            pool = res['jobs']
        # Pick highest-scoring non-scam job, preferring ones with email/phone or apply URL
        safe_jobs = [j for j in pool if not j.get('scamFlags')]
        if not safe_jobs:
            return 'Abhi koi safe matching job pool mein nahi mili. Pehle Discover tab mein live search chalao!', []
        safe_jobs.sort(
            key=lambda j: (
                int(j.get('score') or 0)
                + (2 if j.get('apply_email') else 0)
                + (2 if j.get('apply_phone') else 0),
                j.get('posted_at') or '',
            ),
            reverse=True,
        )
        best = safe_jobs[0]
        existing = _jobs_qs(owner).filter(dedupe_key=make_dedupe_key(best.get('company', ''), best.get('title', ''))).first()
        draft = build_application_draft(best, profile)
        cards.append({'type': 'job_picks', 'jobs': safe_jobs[:3]})
        cards.append({
            'type': 'email_draft',
            'job': best,
            'to': best.get('apply_email') or '',
            'subject': draft['subject'],
            'body': draft['emailBody'],
            'whatsappUrl': build_whatsapp_url(best.get('apply_phone', ''), draft['whatsappBody']) if best.get('apply_phone') else '',
            'alreadyApplied': bool(existing and existing.status == 'applied'),
        })
        skills_str = ', '.join(best.get('matchedSkills') or profile.get('skills', [])[:3])
        extra = (
            f"\n- Direct Email mila: `{best['apply_email']}` — neeche **1-Click Confirm & Send** ready hai!"
            if best.get('apply_email')
            else '\n- Is listing mein direct email nahi diya hai — neeche **1-Click Official Apply** se apply karo ya Apply Modal mein email add karo!'
        )
        reply = (
            f"Tumhari profile ke basis par maine **best matching job** pick ki hai:\n\n"
            f"**{best['title']}** @ **{best['company']}** ({best.get('source', 'Live Feed')}) — Match Score: **{best.get('score', 0)}/10**\n"
            f"- Location: {best.get('job_location', 'Remote')}\n"
            f"- Matching skills: {skills_str or 'General alignment'}"
            + (f"\n- ⚠️ Warning: Is job par pehle se status `{existing.status}` logged hai!" if existing else '')
            + extra
        )
        return reply, cards

    # 3. Tracker / follow-up status ("saved jobs", "follow up", "kitne apply")
    if re.search(r'(saved|tracker|applied|follow[\s-]?up|status|list\s*dikhao)', lower):
        jobs = list(_jobs_qs(owner))
        today = today_ist()
        overdue = [j for j in jobs if j.followup_due and j.followup_due <= today and j.status not in ('rejected', 'offer')]
        lines = [f"Tumhare tracker mein **{len(jobs)} jobs** hain (**{sum(1 for j in jobs if j.status == 'applied')} applied**, **{sum(1 for j in jobs if clean_whatsapp_digits(j.apply_phone))} with WhatsApp number**, **{len(overdue)} follow-up due**):"]
        for j in jobs[:8]:
            phone_tag = f' · 📱 {j.apply_phone}' if j.apply_phone else ''
            due_tag = f' · Follow-up: {j.followup_due}' if j.followup_due else ''
            lines.append(f"- **{j.title}** @ {j.company} — `{j.status}`{phone_tag}{due_tag}")
        return '\n'.join(lines), cards

    # 4. Job search on user's behalf
    if re.search(r'(search|dhund|find|job|opening|hiring|remote|fresher|intern|python|ml|data|react|django)', lower):
        cleaned_q = re.sub(r'\b(search|find|dhundo|dhund|jobs?|openings?|ke liye|mere|liye|karo|dikhao|please|pls|batao)\b', ' ', lower)
        cleaned_q = re.sub(r'\s+', ' ', cleaned_q).strip() or (profile.get('targetRole') or 'data science python')
        res = search_all_platforms(cleaned_q, profile.get('location') or 'India', 'fresher' in lower or 'intern' in lower, profile)
        top = res['jobs'][:5]
        cards.append({'type': 'job_picks', 'jobs': top})
        return (
            f"**{len(res['jobs'])} live jobs** fetch hui multiple platforms se for *\"{cleaned_q}\"*!\n"
            "Neeche top matching picks hain — har card se **1-click Apply, Direct Mail, WhatsApp, ya Save** kar sakte ho. "
            "Agar kisi best job par draft banana ho to bas bolo: *\"best job apply karo\"*.",
            cards,
        )

    # 5. Default helpful Hinglish response
    return (
        "Main tumhara **Job Dhundo AI Career Assistant** hoon! Ready hoon madad karne ke liye.\n\n"
        "Yeh try karo:\n"
        "- *\"Remote Python Data Science fresher jobs dhundo\"*\n"
        "- *\"Best job apply karo\"*\n"
        "- *\"Job list me jiska number ho usko WhatsApp msg bhejo\"*\n"
        "- *\"Mere saved jobs aur follow-ups dikhao\"*",
        cards,
    )


@require_http_methods(['GET', 'POST', 'DELETE'])
def api_assistant_chat(request):
    owner = _owner_of(request)
    session_id = (request.GET.get('sessionId') or 'default').strip()[:80]
    if request.method == 'GET':
        msgs = [m.to_dict() for m in _chats_qs(owner).filter(session_id=session_id)[:100]]
        return JsonResponse({'ok': True, 'messages': msgs, 'n8nConfigured': is_n8n_configured()})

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

    cards: list[dict] = []
    source = 'local'
    reply_text = ''
    n8n_error = None

    local_reply, local_cards = _local_assistant_reply(message, profile, context_jobs, owner)
    cards = local_cards

    if is_n8n_configured():
        try:
            remote = n8n_chat(
                message=message,
                session_id=session_id,
                profile=profile,
                context_jobs=context_jobs,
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
    })


@require_http_methods(['POST'])
def api_assistant_voice(request):
    owner = _owner_of(request)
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
        if is_n8n_configured():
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

    try:
        res = n8n_voice_chat(message=message, session_id=session_id, mode=mode, lang=lang)
        return JsonResponse({'ok': True, 'reply': res.get('reply', ''), 'source': 'n8n_voice'})
    except Exception as exc:
        return JsonResponse({'ok': False, 'error': str(exc)}, status=503)
