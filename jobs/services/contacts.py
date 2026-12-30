"""Public web and career-page contact enrichment for discovering actual HR emails and phones."""
from __future__ import annotations

import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import quote_plus, urlparse

import requests

from jobs.services.utils import clean_whatsapp_digits, extract_emails, extract_mailto_emails, sanitize_apply_email, strip_html

WEB_HEADERS = {
    'User-Agent': (
        'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 '
        '(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36'
    ),
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
}

AGGREGATOR_HOSTS = (
    'linkedin.com', 'indeed.com', 'indeed.co.in', 'naukri.com', 'glassdoor.com',
    'glassdoor.co.in', 'internshala.com', 'wellfound.com', 'cutshort.io',
    'instahyre.com', 'foundit.in', 'monsterindia.com', 'shine.com', 'hirist.com',
    'remotive.com', 'remoteok.com', 'jobicy.com', 'arbeitnow.com', 'himalayas.app',
    'boards.greenhouse.io', 'job-boards.greenhouse.io', 'jobs.lever.co', 'jobs.ashbyhq.com',
)

GENERIC_COMPANY_NAMES = {
    '', 'company', 'unknown', 'hiring company', 'confidential', 'undisclosed', 'n/a', 'na',
}

HR_LOCAL_PRIORITY = (
    'hr', 'careers', 'career', 'jobs', 'talent', 'recruiting',
    'recruitment', 'hiring', 'people', 'apply', 'campus',
)

_MEM_CONTACT_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_TTL_SEC = 60 * 60 * 12


def _is_test_runtime() -> bool:
    return any(arg == 'test' or arg.endswith('/pytest') for arg in sys.argv)


def _rank_email(email_addr: str, company_domain: str = '') -> int:
    e = (email_addr or '').lower().strip()
    if '@' not in e:
        return -1
    local, dom = e.split('@', 1)
    score = 1
    if company_domain and (dom == company_domain or dom.endswith('.' + company_domain)):
        score += 25
    if any(local == k or local.startswith(k + '.') or local.startswith(k + '_') or local.endswith('.' + k) for k in HR_LOCAL_PRIORITY):
        score += 40
    elif local in ('hello', 'team', 'work', 'contact', 'join', 'founders', 'office', 'info'):
        score += 12
    return score


def pick_best_company_email(candidates: list[str], company_domain: str = '') -> str:
    clean = [sanitize_apply_email(c) for c in candidates]
    unique = list(dict.fromkeys(c for c in clean if c))
    if not unique:
        return ''
    unique.sort(key=lambda e: _rank_email(e, company_domain), reverse=True)
    return unique[0]


def extract_strict_phones(html_text: str) -> list[str]:
    """Extract genuine phone/WhatsApp numbers from tel: links and visible text only (never raw HTML attributes)."""
    if not html_text:
        return []
    found: list[str] = []
    for raw_tel in re.findall(r'href=["\']tel:([^"\'<>?]+)', html_text, flags=re.I):
        digits = clean_whatsapp_digits(raw_tel)
        if digits and not re.match(r'^(19|20)\d{2}', digits):
            found.append(f'+{digits}')

    plain = strip_html(html_text)
    for m in re.finditer(
        r'(?:phone|tel|call|whatsapp|mobile|contact|hr)\s*[:\-]?\s*(\+?\d[\d\s().-]{8,17}\d)'
        r'|(\+\d{1,3}[\s.-]?\(?\d{2,5}\)?[\s.-]?\d{3,5}[\s.-]?\d{4,5})',
        plain,
        flags=re.I,
    ):
        raw_num = m.group(1) or m.group(2)
        digits = clean_whatsapp_digits(raw_num)
        if not digits or len(digits) < 10 or len(digits) > 13:
            continue
        if len(digits) == 10 and re.match(r'^(19|20)\d{2}', digits):
            continue
        if (digits.startswith('91') and len(digits) == 12 and digits[2] in '6789') or (raw_num or '').strip().startswith('+'):
            found.append(f'+{digits}')
    return list(dict.fromkeys(found))


def _company_slug(company: str) -> str:
    return re.sub(r'[^a-z0-9]+', '', (company or '').lower())


def _company_tokens(company: str) -> list[str]:
    stop = {'pvt', 'ltd', 'limited', 'private', 'inc', 'llc', 'corp', 'india', 'solutions', 'technologies', 'tech', 'group', 'services', 'hiring'}
    return [t for t in re.split(r'[^a-z0-9]+', (company or '').lower()) if len(t) >= 3 and t not in stop]


def _domain_matches_company(domain: str, company: str) -> bool:
    dom_root = re.sub(r'^www\.', '', (domain or '').lower()).split('.')[0]
    toks = _company_tokens(company)
    if not dom_root or not toks:
        return False
    # Exact root match (e.g. cohere -> cohere.com) or clean hyphen/token boundary match (never cohere -> coherentmarketinsights)
    dom_parts = [p for p in re.split(r'[^a-z0-9]+', re.sub(r'^www\.', '', (domain or '').lower()).rsplit('.', 1)[0]) if p]
    for t in toks:
        if dom_root == t or t in dom_parts:
            return True
        if dom_root.startswith(t) and len(dom_root) <= len(t) + 4 and dom_root[len(t):] in {'', 'ai', 'hq', 'io', 'in', 'dev', 'app', 'co', 'inc', 'labs', 'tech'}:
            return True
    return False


def resolve_company_domain(company: str, apply_url: str = '') -> str:
    """Find the company's official domain from direct apply URL or Clearbit suggest API."""
    if apply_url:
        host = (urlparse(apply_url).netloc or '').lower().split(':')[0]
        if host.startswith('www.'):
            host = host[4:]
        if host and not any(host == a or host.endswith('.' + a) for a in AGGREGATOR_HOSTS):
            return host

    clean_name = re.sub(r'\s+', ' ', (company or '').strip())
    if clean_name.lower() in GENERIC_COMPANY_NAMES or len(clean_name) < 2:
        return ''
    try:
        r = requests.get(
            'https://autocomplete.clearbit.com/v1/companies/suggest',
            params={'query': clean_name},
            headers={'Accept': 'application/json', 'User-Agent': WEB_HEADERS['User-Agent']},
            timeout=2.2,
        )
        if r.ok and r.content:
            items = r.json()
            if isinstance(items, list) and items:
                toks = _company_tokens(clean_name)
                clean_low = re.sub(r'[^a-z0-9 ]+', '', clean_name.lower()).strip()
                for it in items:
                    dom = str((it or {}).get('domain') or '').strip().lower()
                    nm = str((it or {}).get('name') or '').strip().lower()
                    nm_clean = re.sub(r'[^a-z0-9 ]+', '', nm).strip()
                    nm_words = set(nm_clean.split())
                    if dom and (
                        nm_clean == clean_low
                        or (toks and all(t in nm_words for t in toks))
                        or _domain_matches_company(dom, clean_name)
                    ):
                        return dom
    except Exception:
        pass
    return ''


def _fetch_html(url: str, timeout: float = 2.8) -> str:
    if not url or not re.match(r'^https?://', url, re.I):
        return ''
    try:
        resp = requests.get(url, headers=WEB_HEADERS, timeout=timeout, allow_redirects=True)
        if resp.status_code != 200:
            return ''
        ctype = (resp.headers.get('Content-Type') or '').lower()
        if ctype and 'html' not in ctype and 'text' not in ctype and 'json' not in ctype:
            return ''
        return resp.text[:220000]
    except Exception:
        return ''


def _extract_contacts_from_html(html_text: str, domain_hint: str = '') -> tuple[list[str], list[str]]:
    if not html_text:
        return [], []
    mailto = extract_mailto_emails(html_text)
    plain = strip_html(html_text)
    body_emails = extract_emails(plain)
    emails = list(dict.fromkeys([*mailto, *body_emails]))
    phones = extract_strict_phones(html_text)
    return emails, phones


def _search_duckduckgo_lite(company: str, domain: str = '') -> tuple[list[str], list[str], str]:
    """Query DuckDuckGo Lite if accessible cleanly without anti-bot gates."""
    q = f'"{company}" (careers OR hr OR hiring OR contact) email phone'
    if domain:
        q = f'("@{domain}" OR "{company}") (careers OR hr OR jobs OR recruiting OR contact) email'
    try:
        resp = requests.get(
            f'https://lite.duckduckgo.com/lite/?q={quote_plus(q)}',
            headers=WEB_HEADERS,
            timeout=3.2,
        )
        if resp.status_code != 200:
            return [], [], ''
        low = resp.text.lower()
        if 'captcha' in low or 'anomaly-modal' in low or 'bots use duckduckgo' in low:
            return [], [], ''
        emails, phones = _extract_contacts_from_html(resp.text, domain_hint=domain)
        filtered = [
            e for e in emails
            if (domain and (e.split('@')[-1] == domain or e.split('@')[-1].endswith('.' + domain)))
            or (not domain and _domain_matches_company(e.split('@')[-1], company))
        ]
        # Keep phones ONLY when the search page actually contains the verified domain or exact company phrase
        company_present = (domain and domain in low) or bool(re.search(rf'\b{re.escape(company.lower())}\b', low))
        return filtered, (phones if company_present else []), f'https://lite.duckduckgo.com/lite/?q={quote_plus(q)}'
    except Exception:
        return [], [], ''


def enrich_job_contact(
    job: dict,
    *,
    allow_web_search: bool = True,
    exclude_emails: set[str] | None = None,
    _bypass_test_guard: bool = False,
) -> dict:
    """Enrich a job dict with genuine HR/company email and phone via job page, company site, and public web search."""
    cur_email = sanitize_apply_email(job.get('apply_email'), exclude_emails=exclude_emails)
    cur_phone = str(job.get('apply_phone') or '').strip()
    if cur_email and cur_phone:
        return {
            'apply_email': cur_email,
            'apply_phone': cur_phone,
            'company_domain': '',
            'contact_source': 'existing',
        }

    company = str(job.get('company') or '').strip()
    apply_url = str(job.get('apply_url') or '').strip()
    if (not _bypass_test_guard and _is_test_runtime()) or company.lower() in GENERIC_COMPANY_NAMES:
        return {
            'apply_email': cur_email,
            'apply_phone': cur_phone,
            'company_domain': '',
            'contact_source': '',
        }

    cache_key = _company_slug(company)
    now = time.time()
    cached = _MEM_CONTACT_CACHE.get(cache_key)
    if cache_key and cached and (now - cached[0]) < _CACHE_TTL_SEC:
        c = cached[1]
        best_em = cur_email or sanitize_apply_email(c.get('apply_email'), exclude_emails=exclude_emails)
        best_ph = cur_phone or str(c.get('apply_phone') or '')
        if best_em or best_ph or c.get('checked'):
            return {
                'apply_email': best_em,
                'apply_phone': best_ph,
                'company_domain': c.get('company_domain', ''),
                'contact_source': c.get('contact_source', 'cache'),
            }

    collected_emails: list[str] = []
    collected_phones: list[str] = []
    sources_used: list[str] = []

    # 1. Inspect direct apply_url when it's not a walled aggregator
    host = (urlparse(apply_url).netloc or '').lower().split(':')[0].lstrip('www.')
    if apply_url and not any(host == a or host.endswith('.' + a) for a in ('linkedin.com', 'glassdoor.com', 'glassdoor.co.in', 'indeed.com', 'indeed.co.in', 'naukri.com')):
        page_html = _fetch_html(apply_url, timeout=2.8)
        if page_html:
            em_list, ph_list = _extract_contacts_from_html(page_html, domain_hint=host)
            collected_emails.extend(em_list)
            collected_phones.extend(ph_list)
            if em_list or ph_list:
                sources_used.append('job_page')

    # 2. Resolve company official domain and check /careers, /contact, /en/contact
    domain = resolve_company_domain(company, apply_url)
    if domain and not collected_emails:
        for path in ('/careers', '/contact', '/contact-us', '/en/contact', '/jobs', ''):
            html_txt = _fetch_html(f'https://{domain}{path}', timeout=2.2)
            if not html_txt:
                html_txt = _fetch_html(f'https://www.{domain}{path}', timeout=2.2)
            if html_txt:
                em_list, ph_list = _extract_contacts_from_html(html_txt, domain_hint=domain)
                dom_emails = [e for e in em_list if e.endswith('@' + domain) or e.endswith('.' + domain)]
                collected_emails.extend(dom_emails)
                collected_phones.extend(ph_list)
                if dom_emails:
                    sources_used.append(f'company_site:{domain}{path or "/"}')
                    break

    # 3. Public DuckDuckGo Lite web search fallback if email still missing
    if allow_web_search and not collected_emails and company:
        ddg_emails, ddg_phones, _ = _search_duckduckgo_lite(company, domain=domain)
        if ddg_emails or ddg_phones:
            collected_emails.extend(ddg_emails)
            collected_phones.extend(ddg_phones)
            sources_used.append('web_search')

    filtered_emails = [sanitize_apply_email(e, exclude_emails=exclude_emails) for e in collected_emails]
    best_email = cur_email or pick_best_company_email(filtered_emails, company_domain=domain)
    best_phone = cur_phone or (collected_phones[0] if collected_phones else '')
    result = {
        'apply_email': best_email,
        'apply_phone': best_phone,
        'company_domain': domain,
        'contact_source': ', '.join(sources_used) if sources_used else ('checked_none'),
        'checked': True,
    }
    if cache_key:
        _MEM_CONTACT_CACHE[cache_key] = (now, result)
    return result


def enrich_jobs_batch(
    jobs: list[dict],
    *,
    limit: int = 12,
    exclude_emails: set[str] | None = None,
    _bypass_test_guard: bool = False,
) -> int:
    """Concurrently enrich up to `limit` top jobs missing HR email or phone within a tight time budget."""
    if not jobs or (not _bypass_test_guard and _is_test_runtime()):
        return 0
    targets = [j for j in jobs if not sanitize_apply_email(j.get('apply_email'), exclude_emails=exclude_emails)][:limit]
    if not targets:
        return 0

    enriched_count = 0
    with ThreadPoolExecutor(max_workers=5) as pool:
        future_map = {
            pool.submit(
                enrich_job_contact,
                job,
                allow_web_search=True,
                exclude_emails=exclude_emails,
                _bypass_test_guard=_bypass_test_guard,
            ): job
            for job in targets
        }
        try:
            for fut in as_completed(future_map, timeout=5.5):
                job = future_map[fut]
                try:
                    res = fut.result()
                    if res.get('apply_email') and not sanitize_apply_email(job.get('apply_email'), exclude_emails=exclude_emails):
                        job['apply_email'] = res['apply_email']
                        enriched_count += 1
                    if res.get('apply_phone') and not job.get('apply_phone'):
                        job['apply_phone'] = res['apply_phone']
                        enriched_count += 1
                except Exception:
                    continue
        except TimeoutError:
            pass
    return enriched_count
