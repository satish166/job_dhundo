"""Per-user Gmail integration via Google OAuth 2.0 or Gmail App Password (IMAP/SMTP).

All user credentials are encrypted at rest with an authenticated SHA-256 CTR stream cipher
keyed from Django SECRET_KEY and are strictly isolated to the owning User account.
"""
from __future__ import annotations

import base64
import email
import hashlib
import hmac
import imaplib
import re
import secrets
import smtplib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone as dt_timezone
from email.header import decode_header
from email.message import EmailMessage
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone

from jobs.models import TrackedJob, UserEmailAccount
from jobs.services.platforms import PLATFORM_META
from jobs.services.utils import (
    compute_match_score,
    extract_emails,
    extract_phones,
    extract_urls,
    make_dedupe_key,
    sanitize_apply_email,
    strip_html,
    today_ist,
)

GMAIL_SCOPES = 'openid email profile https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send'
JOB_EMAIL_KEYWORDS = (
    'job',
    'hiring',
    'vacancy',
    'opening',
    'developer',
    'engineer',
    'analyst',
    'intern',
    'resume',
    'interview',
    'recruiter',
    'linkedin',
    'naukri',
    'indeed',
    'glassdoor',
    'internshala',
    'wellfound',
    'cutshort',
    'instahyre',
    'foundit',
    'career',
    'position',
    'opportunity',
)
SKIP_URL_PATTERNS = re.compile(
    r'(unsubscribe|opt[-_]?out|preferences|privacy|terms|settings|manage[-_]?alerts|help\.|support\.|accounts\.google|mailto:|tel:|doubleclick|facebook\.com|instagram\.com|twitter\.com|x\.com|youtube\.com|play\.google\.com|apps\.apple\.com|\.(png|jpg|jpeg|gif|svg|css|js)(\?|$))',
    re.I,
)
PREFERRED_JOB_DOMAINS = (
    'linkedin.com/jobs',
    'linkedin.com/comm/jobs',
    'naukri.com',
    'indeed.com',
    'glassdoor',
    'internshala.com',
    'wellfound.com',
    'cutshort.io',
    'instahyre.com',
    'foundit.in',
    'boards.greenhouse.io',
    'jobs.lever.co',
    'jobs.ashbyhq.com',
)
NOREPLY_HINTS = ('noreply', 'no-reply', 'donotreply', 'do-not-reply', 'mailer-daemon', 'notification', 'alerts-noreply')


def _cipher_keys() -> tuple[bytes, bytes]:
    secret = (settings.SECRET_KEY or 'job-dhundo-dev-fallback').encode('utf-8')
    enc_key = hashlib.sha256(b'jobdhundo-enc-v1:' + secret).digest()
    mac_key = hashlib.sha256(b'jobdhundo-mac-v1:' + secret).digest()
    return enc_key, mac_key


def _xor_keystream(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    offset = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, 'big')).digest()
        take = min(32, len(data) - offset)
        for i in range(take):
            out[offset + i] = data[offset + i] ^ block[i]
        offset += take
        counter += 1
    return bytes(out)


def encrypt_secret(plaintext: str) -> str:
    raw = str(plaintext or '').encode('utf-8')
    if not raw:
        return ''
    enc_key, mac_key = _cipher_keys()
    nonce = secrets.token_bytes(16)
    cipher = _xor_keystream(enc_key, nonce, raw)
    tag = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
    payload = base64.urlsafe_b64encode(nonce + tag + cipher).decode('ascii')
    return f'v1:{payload}'


def decrypt_secret(token: str) -> str:
    text = str(token or '').strip()
    if not text or not text.startswith('v1:'):
        return ''
    try:
        raw = base64.urlsafe_b64decode(text[3:].encode('ascii'))
        if len(raw) < 48:
            return ''
        nonce, tag, cipher = raw[:16], raw[16:48], raw[48:]
        enc_key, mac_key = _cipher_keys()
        expected = hmac.new(mac_key, nonce + cipher, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            return ''
        return _xor_keystream(enc_key, nonce, cipher).decode('utf-8')
    except Exception:
        return ''


def is_google_oauth_configured() -> bool:
    return bool(settings.GOOGLE_OAUTH_CLIENT_ID and settings.GOOGLE_OAUTH_CLIENT_SECRET)


def build_google_redirect_uri(request) -> str:
    if settings.GOOGLE_OAUTH_REDIRECT_URI:
        return settings.GOOGLE_OAUTH_REDIRECT_URI
    return request.build_absolute_uri('/api/auth/google/callback/')


def build_google_auth_url(request, state_token: str) -> str:
    params = {
        'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
        'redirect_uri': build_google_redirect_uri(request),
        'response_type': 'code',
        'scope': GMAIL_SCOPES,
        'access_type': 'offline',
        'include_granted_scopes': 'true',
        'prompt': 'consent',
        'state': state_token,
    }
    return f'https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}'


def exchange_google_code(code: str, redirect_uri: str) -> dict:
    resp = requests.post(
        'https://oauth2.googleapis.com/token',
        data={
            'code': code,
            'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
            'client_secret': settings.GOOGLE_OAUTH_CLIENT_SECRET,
            'redirect_uri': redirect_uri,
            'grant_type': 'authorization_code',
        },
        timeout=15,
    )
    data = resp.json() if resp.content else {}
    if not resp.ok:
        raise RuntimeError(str(data.get('error_description') or data.get('error') or f'Google OAuth HTTP {resp.status_code}'))
    return data


def fetch_google_userinfo(access_token: str) -> dict:
    resp = requests.get(
        'https://oauth2.googleapis.com/userinfo/v2/me',
        headers={'Authorization': f'Bearer {access_token}'},
        timeout=12,
    )
    if not resp.ok:
        resp = requests.get(
            'https://openidconnect.googleapis.com/v1/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=12,
        )
    resp.raise_for_status()
    return resp.json()


def save_google_oauth_account(user, user_email: str, token_data: dict) -> UserEmailAccount:
    account, _ = UserEmailAccount.objects.get_or_create(user=user)
    account.provider = 'google_oauth'
    account.email = str(user_email or '').strip().lower()
    access_token = str(token_data.get('access_token') or '').strip()
    refresh_token = str(token_data.get('refresh_token') or '').strip()
    if access_token:
        account.access_token_enc = encrypt_secret(access_token)
    if refresh_token:
        account.refresh_token_enc = encrypt_secret(refresh_token)
    expires_in = int(token_data.get('expires_in') or 3500)
    account.token_expires_at = timezone.now() + timedelta(seconds=max(60, expires_in))
    if token_data.get('scope'):
        account.scopes = str(token_data.get('scope'))
    account.app_password_enc = ''
    account.last_error = ''
    account.save()
    return account


def get_valid_google_token(account: UserEmailAccount) -> str:
    now = timezone.now()
    cached = decrypt_secret(account.access_token_enc)
    if cached and account.token_expires_at and account.token_expires_at > (now + timedelta(seconds=90)):
        return cached
    refresh = decrypt_secret(account.refresh_token_enc)
    if not refresh:
        if cached:
            return cached
        raise RuntimeError('Google OAuth token expired. Please reconnect your Gmail account.')
    resp = requests.post(
        'https://oauth2.googleapis.com/token',
        data={
            'client_id': settings.GOOGLE_OAUTH_CLIENT_ID,
            'client_secret': settings.GOOGLE_OAUTH_CLIENT_SECRET,
            'refresh_token': refresh,
            'grant_type': 'refresh_token',
        },
        timeout=15,
    )
    data = resp.json() if resp.content else {}
    if not resp.ok:
        err = str(data.get('error_description') or data.get('error') or 'Token refresh failed')
        account.last_error = err[:300]
        account.save(update_fields=['last_error', 'updated_at'])
        raise RuntimeError(err)
    new_token = str(data.get('access_token') or '').strip()
    if not new_token:
        raise RuntimeError('Google did not return a valid access token.')
    account.access_token_enc = encrypt_secret(new_token)
    account.token_expires_at = now + timedelta(seconds=max(60, int(data.get('expires_in') or 3500)))
    account.last_error = ''
    account.save(update_fields=['access_token_enc', 'token_expires_at', 'last_error', 'updated_at'])
    return new_token


def clean_app_password(raw: str) -> str:
    return ''.join(str(raw or '').split())


def test_and_save_app_password(user, gmail_address: str, app_password: str) -> UserEmailAccount:
    email_clean = str(gmail_address or '').strip().lower()
    pw_clean = clean_app_password(app_password)
    if '@' not in email_clean:
        raise ValueError('Valid Gmail address daalo (e.g. name@gmail.com).')
    if len(pw_clean) < 8:
        raise ValueError('Valid 16-character Google App Password daalo (normal Gmail password kaam nahi karega).')

    imap = None
    try:
        imap = imaplib.IMAP4_SSL('imap.gmail.com', 993, timeout=15)
        imap.login(email_clean, pw_clean)
        status, _ = imap.select('INBOX', readonly=True)
        if status != 'OK':
            raise RuntimeError('Gmail INBOX open nahi ho paaya.')
    except imaplib.IMAP4.error as exc:
        raise ValueError(
            f'Gmail login failed ({str(exc)[:100]}). Google Account -> Security -> 2-Step Verification -> App Passwords se 16-digit password bana kar daalo.'
        ) from exc
    finally:
        if imap is not None:
            try:
                imap.logout()
            except Exception:
                pass

    account, _ = UserEmailAccount.objects.get_or_create(user=user)
    account.provider = 'app_password'
    account.email = email_clean
    account.app_password_enc = encrypt_secret(pw_clean)
    account.access_token_enc = ''
    account.refresh_token_enc = ''
    account.token_expires_at = None
    account.scopes = 'imap,smtp'
    account.last_error = ''
    account.save()
    return account


def _decode_mime_header(value: str | None) -> str:
    raw = str(value or '').strip()
    if not raw:
        return ''
    parts = []
    for chunk, charset in decode_header(raw):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or 'utf-8', errors='replace'))
        else:
            parts.append(str(chunk))
    return ''.join(parts).strip()


def _extract_email_bodies(msg: email.message.Message) -> tuple[str, str]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or '').lower()
            disp = str(part.get('Content-Disposition') or '').lower()
            if 'attachment' in disp:
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or 'utf-8'
            decoded = payload.decode(charset, errors='replace')
            if ctype == 'text/plain':
                plain_parts.append(decoded)
            elif ctype == 'text/html':
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        decoded = payload.decode(msg.get_content_charset() or 'utf-8', errors='replace') if payload else str(msg.get_payload() or '')
        if (msg.get_content_type() or '').lower() == 'text/html':
            html_parts.append(decoded)
        else:
            plain_parts.append(decoded)
    return '\n'.join(plain_parts), '\n'.join(html_parts)


def _extract_gmail_payload_bodies(payload: dict) -> tuple[str, str]:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    def walk(node: dict):
        if not isinstance(node, dict):
            return
        mime = str(node.get('mimeType') or '').lower()
        body_data = (node.get('body') or {}).get('data') or ''
        if body_data and mime in ('text/plain', 'text/html'):
            padded = body_data + '=' * (-len(body_data) % 4)
            text = base64.urlsafe_b64decode(padded.encode('ascii')).decode('utf-8', errors='replace')
            if mime == 'text/html':
                html_parts.append(text)
            else:
                plain_parts.append(text)
        for child in node.get('parts') or []:
            walk(child)

    walk(payload or {})
    return '\n'.join(plain_parts), '\n'.join(html_parts)


def _infer_email_platform_name(sender: str, subject: str, body_text: str, urls: list[str]) -> str:
    hay = f'{sender} {subject} {" ".join(urls[:5])}'.lower()
    for key, meta in PLATFORM_META.items():
        if key == 'gmail':
            continue
        if key in hay or any(d in hay for d in meta.get('domains', ())):
            return meta.get('name') or key.title()
    return 'Gmail Alert'


def _extract_job_links_with_titles(html_text: str, plain_text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    if html_text:
        for m in re.finditer(r'<a[^>]+href=["\'](https?://[^"\'\s<>]+)["\'][^>]*>(.*?)</a>', html_text, re.I | re.S):
            url = m.group(1).strip()
            anchor = re.sub(r'\s+', ' ', strip_html(m.group(2))).strip()
            if SKIP_URL_PATTERNS.search(url):
                continue
            norm_u = url.split('#')[0]
            if norm_u in seen_urls:
                continue
            seen_urls.add(norm_u)
            found.append((norm_u, anchor))
    for url in extract_urls(plain_text):
        if SKIP_URL_PATTERNS.search(url):
            continue
        norm_u = url.split('#')[0]
        if norm_u not in seen_urls:
            seen_urls.add(norm_u)
            found.append((norm_u, ''))

    # Rank job-board links before generic links
    found.sort(
        key=lambda item: (
            1 if any(dom in item[0].lower() for dom in PREFERRED_JOB_DOMAINS) else 0,
            1 if len(item[1]) >= 8 else 0,
        ),
        reverse=True,
    )
    return found


def _clean_subject_title(subject: str) -> tuple[str, str]:
    s = re.sub(r'^(re|fwd|fw)\s*:\s*', '', str(subject or '').strip(), flags=re.I)
    s = re.sub(r'^(new\s+jobs?\s+for\s+|job\s+alert\s*:\s*|recommended\s+jobs?\s*:\s*)', '', s, flags=re.I).strip()
    m_at = re.match(r'^(.{3,90}?)\s+(?:at|@)\s+(.{2,60})$', s, re.I)
    if m_at:
        return m_at.group(1).strip(' -|'), m_at.group(2).strip(' -|')
    m_dash = re.match(r'^(.{3,90}?)\s+[-|]\s+(.{2,60})$', s)
    if m_dash and not any(w in m_dash.group(2).lower() for w in ('job alert', 'linkedin', 'naukri', 'indeed')):
        return m_dash.group(1).strip(), m_dash.group(2).strip()
    return s[:120] or 'Job Opportunity', ''


def _score_candidate(title: str, company: str, location: str, raw_desc: str, profile: dict) -> tuple[int, list[str]]:
    return compute_match_score(f'{company} {location} {raw_desc[:1200]}', title, profile)


def parse_job_alert_email(
    *,
    sender: str,
    subject: str,
    plain_text: str,
    html_text: str,
    received_iso: str,
    user_email: str,
    profile: dict,
) -> list[dict]:
    sender_name, sender_addr = parseaddr(sender or '')
    sender_addr = (sender_addr or '').strip().lower()
    if sender_addr and sender_addr == (user_email or '').strip().lower():
        return []

    clean_plain = (plain_text or '').strip()
    if not clean_plain and html_text:
        clean_plain = strip_html(html_text)
    combined_lower = f'{sender} {subject} {clean_plain[:2000]}'.lower()
    if not any(kw in combined_lower for kw in JOB_EMAIL_KEYWORDS):
        return []

    links_with_titles = _extract_job_links_with_titles(html_text, clean_plain)
    urls_only = [u for u, _ in links_with_titles]
    source_label = _infer_email_platform_name(sender, subject, clean_plain, urls_only)

    exclude_emails = {e for e in [(user_email or '').strip().lower()] if e}
    if any(hint in sender_addr for hint in NOREPLY_HINTS):
        exclude_emails.add(sender_addr)

    found_emails = extract_emails(f'{sender_addr if sender_addr not in exclude_emails else ""} {clean_plain}', exclude_emails=exclude_emails)
    apply_email = sanitize_apply_email(
        found_emails[0] if found_emails else ('' if sender_addr in exclude_emails else sender_addr),
        exclude_emails=exclude_emails,
    )
    phones = extract_phones(clean_plain[:4000])
    apply_phone = phones[0] if phones else ''

    # Detect location hints in email
    loc_match = re.search(
        r'\b(Remote|Hybrid|Work\s+from\s+home|Bengaluru|Bangalore|Noida|Gurgaon|Gurugram|Hyderabad|Pune|Mumbai|Chennai|Chandigarh|Mohali|Delhi|India)\b',
        f'{subject} {clean_plain[:1200]}',
        re.I,
    )
    job_location = loc_match.group(1) if loc_match else (profile.get('location') or 'India')

    fallback_title, fallback_company = _clean_subject_title(subject)
    if not fallback_company:
        domain = sender_addr.split('@')[-1].split('.')[0] if '@' in sender_addr else ''
        fallback_company = (sender_name.strip() or domain.title() or 'Hiring Company')[:80]
        if any(b in fallback_company.lower() for b in ('linkedin', 'naukri', 'indeed', 'glassdoor', 'job alert')):
            fallback_company = f'{fallback_company} Hiring'

    # If multiple job-board links with readable titles exist in a digest email, split up to 5 clean cards
    digest_items = [
        (u, t) for u, t in links_with_titles
        if any(dom in u.lower() for dom in PREFERRED_JOB_DOMAINS) and 5 <= len(t) <= 100
        and not any(bad in t.lower() for bad in ('view all', 'see more', 'unsubscribe', 'apply now', 'view job', 'click here', 'manage alert'))
    ][:5]

    snippet = re.sub(r'\s+', ' ', clean_plain)[:240]
    from_prefix = f'From: {sender_addr} · ' if sender_addr else ''

    rows: list[dict] = []
    if digest_items:
        for url, anchor_title in digest_items:
            t_clean, c_clean = _clean_subject_title(anchor_title)
            title = t_clean or fallback_title
            company = c_clean or fallback_company
            score, _ = _score_candidate(title, company, job_location, clean_plain, profile)
            rows.append({
                'dedupe_key': make_dedupe_key(company, title),
                'title': title[:200],
                'company': company[:160],
                'job_location': job_location[:180],
                'apply_url': url,
                'apply_email': apply_email,
                'apply_phone': apply_phone,
                'source': source_label[:80],
                'score': score,
                'reason': f'{from_prefix}{snippet}'[:600],
                'run_date': (received_iso or today_ist())[:10],
            })
    else:
        primary_url = urls_only[0] if urls_only else ''
        if not primary_url and not apply_email and not apply_phone:
            return []
        score, _ = _score_candidate(fallback_title, fallback_company, job_location, clean_plain, profile)
        rows.append({
            'dedupe_key': make_dedupe_key(fallback_company, fallback_title),
            'title': fallback_title[:200],
            'company': fallback_company[:160],
            'job_location': job_location[:180],
            'apply_url': primary_url,
            'apply_email': apply_email,
            'apply_phone': apply_phone,
            'source': source_label[:80],
            'score': score,
            'reason': f'{from_prefix}{snippet}'[:600],
            'run_date': (received_iso or today_ist())[:10],
        })
    return rows


def _upsert_parsed_email_jobs(user, parsed_rows: list[dict]) -> list[dict]:
    saved_dicts: list[dict] = []
    seen_dk: set[str] = set()
    for r in parsed_rows:
        dk = str(r.get('dedupe_key') or '').strip()[:180]
        if not dk or dk.lower() in seen_dk:
            continue
        seen_dk.add(dk.lower())
        existing = TrackedJob.objects.filter(owner=user, dedupe_key=dk).first()
        if existing:
            changed = False
            for field in ('apply_url', 'apply_email', 'apply_phone'):
                val = str(r.get(field) or '').strip()
                if val and not getattr(existing, field):
                    setattr(existing, field, val[:200] if field == 'apply_email' else (val[:40] if field == 'apply_phone' else val))
                    changed = True
            if r.get('reason') and 'from:' not in (existing.reason or '').lower():
                existing.reason = str(r['reason'])
                changed = True
            if changed:
                existing.save()
            saved_dicts.append(existing.to_dict())
        else:
            created_job = TrackedJob.objects.create(
                owner=user,
                dedupe_key=dk,
                title=str(r['title'])[:200],
                company=str(r['company'])[:160],
                job_location=str(r.get('job_location') or '')[:180],
                apply_url=str(r.get('apply_url') or ''),
                apply_email=str(r.get('apply_email') or '')[:200],
                apply_phone=str(r.get('apply_phone') or '')[:40],
                source=str(r.get('source') or 'Gmail Alert')[:80],
                score=max(0, min(10, int(r.get('score') or 0))),
                status='saved',
                reason=str(r.get('reason') or ''),
                run_date=str(r.get('run_date') or today_ist())[:20],
            )
            saved_dicts.append(created_job.to_dict())
    return saved_dicts


def _fetch_gmail_api_messages(access_token: str, max_messages: int) -> list[dict]:
    search_resp = requests.get(
        'https://gmail.googleapis.com/gmail/v1/users/me/messages',
        headers={'Authorization': f'Bearer {access_token}'},
        params={
            'q': '(job OR hiring OR vacancy OR linkedin OR naukri OR indeed OR glassdoor OR internshala OR recruiter OR interview) newer_than:21d',
            'maxResults': min(30, max(5, max_messages)),
        },
        timeout=15,
    )
    if not search_resp.ok:
        raise RuntimeError(f'Gmail API search error ({search_resp.status_code}): {search_resp.text[:160]}')
    msg_refs = search_resp.json().get('messages') or []
    if not msg_refs:
        return []

    def fetch_one(msg_id: str) -> dict | None:
        r = requests.get(
            f'https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg_id}',
            headers={'Authorization': f'Bearer {access_token}'},
            params={'format': 'full'},
            timeout=12,
        )
        return r.json() if r.ok else None

    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = [pool.submit(fetch_one, ref['id']) for ref in msg_refs[:max_messages] if ref.get('id')]
        for fut in as_completed(futs):
            item = fut.result()
            if item:
                results.append(item)
    return results


def _fetch_imap_messages(email_addr: str, app_pw: str, max_messages: int) -> list[dict]:
    imap = imaplib.IMAP4_SSL('imap.gmail.com', 993, timeout=18)
    try:
        imap.login(email_addr, app_pw)
        imap.select('INBOX', readonly=True)
        since_str = (datetime.now(dt_timezone.utc) - timedelta(days=21)).strftime('%d-%b-%Y')
        status, data = imap.search(None, f'(SINCE "{since_str}")')
        if status != 'OK' or not data or not data[0]:
            return []
        msg_nums = data[0].split()[-max(max_messages * 2, 40):]
        parsed_msgs: list[dict] = []
        for num in reversed(msg_nums):
            st, fetched = imap.fetch(num, '(RFC822)')
            if st != 'OK' or not fetched or not isinstance(fetched[0], tuple):
                continue
            raw_bytes = fetched[0][1]
            msg = email.message_from_bytes(raw_bytes)
            sender = _decode_mime_header(msg.get('From'))
            subject = _decode_mime_header(msg.get('Subject'))
            date_hdr = _decode_mime_header(msg.get('Date'))
            try:
                received_iso = parsedate_to_datetime(date_hdr).astimezone(dt_timezone.utc).isoformat()
            except Exception:
                received_iso = datetime.now(dt_timezone.utc).isoformat()
            plain_t, html_t = _extract_email_bodies(msg)
            parsed_msgs.append({
                'sender': sender,
                'subject': subject,
                'plain': plain_t,
                'html': html_t,
                'received_iso': received_iso,
            })
            if len(parsed_msgs) >= max_messages * 2:
                break
        return parsed_msgs
    finally:
        try:
            imap.logout()
        except Exception:
            pass


def sync_user_gmail_jobs(account: UserEmailAccount, profile: dict, max_messages: int = 20) -> list[dict]:
    if not account or not account.email:
        raise RuntimeError('No Gmail account connected for this user.')
    parsed_jobs: list[dict] = []

    try:
        if account.provider == 'google_oauth':
            token = get_valid_google_token(account)
            raw_msgs = _fetch_gmail_api_messages(token, max_messages=max_messages)
            for item in raw_msgs:
                payload = item.get('payload') or {}
                headers = {str(h.get('name') or '').lower(): str(h.get('value') or '') for h in (payload.get('headers') or [])}
                sender = headers.get('from', '')
                subject = headers.get('subject', '')
                date_hdr = headers.get('date', '')
                try:
                    received_iso = parsedate_to_datetime(date_hdr).astimezone(dt_timezone.utc).isoformat()
                except Exception:
                    received_iso = datetime.now(dt_timezone.utc).isoformat()
                plain_t, html_t = _extract_gmail_payload_bodies(payload)
                parsed_jobs.extend(parse_job_alert_email(
                    sender=sender,
                    subject=subject,
                    plain_text=plain_t or str(item.get('snippet') or ''),
                    html_text=html_t,
                    received_iso=received_iso,
                    user_email=account.email,
                    profile=profile,
                ))
        elif account.provider == 'app_password':
            app_pw = decrypt_secret(account.app_password_enc)
            if not app_pw:
                raise RuntimeError('App Password decrypt nahi hua. Please reconnect Gmail.')
            raw_msgs = _fetch_imap_messages(account.email, app_pw, max_messages=max_messages)
            for item in raw_msgs:
                parsed_jobs.extend(parse_job_alert_email(
                    sender=item['sender'],
                    subject=item['subject'],
                    plain_text=item['plain'],
                    html_text=item['html'],
                    received_iso=item['received_iso'],
                    user_email=account.email,
                    profile=profile,
                ))
        else:
            raise RuntimeError('Unsupported email provider.')
    except Exception as exc:
        account.last_error = str(exc)[:300]
        account.save(update_fields=['last_error', 'updated_at'])
        raise

    saved = _upsert_parsed_email_jobs(account.user, parsed_jobs)
    account.last_synced_at = timezone.now()
    account.last_sync_count = len(saved)
    account.last_error = ''
    account.save(update_fields=['last_synced_at', 'last_sync_count', 'last_error', 'updated_at'])
    return saved


def send_via_user_gmail(account: UserEmailAccount, *, to_email: str, subject: str, body_text: str) -> dict:
    if not account or not account.email:
        raise RuntimeError('No connected Gmail account.')
    msg = EmailMessage()
    msg['From'] = account.email
    msg['To'] = to_email
    msg['Subject'] = subject
    msg.set_content(body_text)

    if account.provider == 'google_oauth':
        if 'gmail.send' not in (account.scopes or ''):
            raise RuntimeError('Google connection lacks gmail.send scope. Reconnect Gmail with send permission.')
        token = get_valid_google_token(account)
        raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode('ascii')
        resp = requests.post(
            'https://gmail.googleapis.com/gmail/v1/users/me/messages/send',
            headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
            json={'raw': raw_b64},
            timeout=20,
        )
        data = resp.json() if resp.content else {}
        if not resp.ok:
            raise RuntimeError(str((data.get('error') or {}).get('message') or f'Gmail Send HTTP {resp.status_code}'))
        return {'sent': True, 'via': 'google_oauth', 'messageId': data.get('id', ''), 'fromEmail': account.email}

    if account.provider == 'app_password':
        app_pw = decrypt_secret(account.app_password_enc)
        if not app_pw:
            raise RuntimeError('App Password missing. Reconnect Gmail in Profile.')
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20) as smtp:
            smtp.login(account.email, app_pw)
            smtp.send_message(msg)
        return {'sent': True, 'via': 'gmail_smtp', 'fromEmail': account.email}

    raise RuntimeError('Unsupported email provider.')
