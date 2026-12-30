"""Live multi-platform job fetcher — 100% real API listings, zero mock data."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import re
from urllib.parse import quote

import requests
from django.conf import settings

from .utils import (
    compute_match_score,
    detect_scam_flags,
    extract_emails,
    extract_phones,
    extract_skills,
    make_dedupe_key,
    strip_html,
)

HEADERS = {'User-Agent': 'UniJobHub-Django/1.0 (+https://unijobhub.duckdns.org)', 'Accept': 'application/json'}

# Verified 200-OK live public ATS boards (zero API keys, direct company career portals)
GREENHOUSE_BOARDS = [
    ('groww', 'Groww'),
    ('databricks', 'Databricks'),
    ('scaleai', 'Scale AI'),
    ('anthropic', 'Anthropic'),
    ('stripe', 'Stripe'),
    ('gitlab', 'GitLab'),
    ('mongodb', 'MongoDB'),
]

LEVER_BOARDS = [
    ('meesho', 'Meesho'),
    ('paytm', 'Paytm'),
    ('cred', 'CRED'),
]

ASHBY_BOARDS = [
    ('openai', 'OpenAI'),
    ('langchain', 'LangChain'),
    ('cohere', 'Cohere'),
    ('perplexity', 'Perplexity'),
    ('supabase', 'Supabase'),
]


ALL_PLATFORM_KEYS = (
    'linkedin', 'indeed', 'naukri', 'glassdoor',
    'internshala', 'wellfound', 'cutshort', 'instahyre',
    'foundit', 'remotive', 'remoteok', 'jobicy', 'arbeitnow',
    'himalayas', 'greenhouse', 'lever', 'ashby', 'gmail',
)

PLATFORM_META = {
    'linkedin': {'name': 'LinkedIn', 'color': '#0A66C2', 'badge': 'LinkedIn Jobs', 'domains': ('linkedin.com',)},
    'indeed': {'name': 'Indeed', 'color': '#2164F3', 'badge': 'Indeed India', 'domains': ('indeed.com', 'indeed.co.in')},
    'naukri': {'name': 'Naukri', 'color': '#275DF5', 'badge': 'Naukri.com', 'domains': ('naukri.com',)},
    'glassdoor': {'name': 'Glassdoor', 'color': '#0CAA41', 'badge': 'Glassdoor', 'domains': ('glassdoor.',)},
    'internshala': {'name': 'Internshala', 'color': '#008BDC', 'badge': 'Fresher / Intern', 'domains': ('internshala.com',)},
    'wellfound': {'name': 'Wellfound', 'color': '#18181B', 'badge': 'Startups', 'domains': ('wellfound.com', 'angel.co')},
    'cutshort': {'name': 'Cutshort', 'color': '#4F46E5', 'badge': 'Direct HR', 'domains': ('cutshort.io',)},
    'instahyre': {'name': 'Instahyre', 'color': '#0D9488', 'badge': 'Curated', 'domains': ('instahyre.com',)},
    'foundit': {'name': 'Foundit / Monster', 'color': '#6D28D9', 'badge': 'Foundit India', 'domains': ('foundit.in', 'monsterindia.com')},
    'remotive': {'name': 'Remotive', 'color': '#0284C7', 'badge': 'Free Live API', 'domains': ('remotive.com',)},
    'remoteok': {'name': 'RemoteOK', 'color': '#EF4444', 'badge': 'Free Live API', 'domains': ('remoteok.com',)},
    'jobicy': {'name': 'Jobicy', 'color': '#7C3AED', 'badge': 'Free Live API', 'domains': ('jobicy.com',)},
    'arbeitnow': {'name': 'Arbeitnow', 'color': '#EA580C', 'badge': 'Free Live API', 'domains': ('arbeitnow.com',)},
    'himalayas': {'name': 'Himalayas', 'color': '#2563EB', 'badge': 'Free Live API', 'domains': ('himalayas.app',)},
    'greenhouse': {'name': 'Greenhouse ATS', 'color': '#16A34A', 'badge': 'Direct Careers', 'domains': ('greenhouse.io',)},
    'lever': {'name': 'Lever ATS', 'color': '#0F766E', 'badge': 'India Careers', 'domains': ('lever.co',)},
    'ashby': {'name': 'Ashby ATS', 'color': '#4338CA', 'badge': 'AI Careers', 'domains': ('ashbyhq.com',)},
    'gmail': {'name': 'Gmail / Other', 'color': '#D97706', 'badge': 'Mail & Saved', 'domains': ()},
}


def parse_selected_platforms(raw: str | list[str] | None) -> list[str]:
    if isinstance(raw, list):
        items = [str(x).strip().lower() for x in raw]
    elif isinstance(raw, str) and raw.strip():
        items = [x.strip().lower() for x in raw.split(',')]
    else:
        return list(ALL_PLATFORM_KEYS)
    picked = [p for p in ALL_PLATFORM_KEYS if p in items]
    return picked if picked else list(ALL_PLATFORM_KEYS)


def _match_allowed_platform(source_text: str, url_text: str, allowed: list[str]) -> str:
    src_l = (source_text or '').lower()
    url_l = (url_text or '').lower()
    for key in allowed:
        if key == 'gmail':
            continue
        meta = PLATFORM_META[key]
        if key in src_l or any(d in url_l for d in meta['domains']):
            return key
    return ''


def build_platform_launchers(query: str, location: str, fresher: bool = False) -> list[dict]:
    q = (query or '').strip() or 'jobs'
    loc = (location or '').strip() or 'India'
    enc_q = quote(q, safe='')
    enc_loc = quote(loc, safe='')
    slug_q = re.sub(r'[^a-z0-9]+', '-', q.lower()).strip('-')
    slug_loc = re.sub(r'[^a-z0-9]+', '-', loc.lower()).strip('-')
    naukri_loc = f'-in-{slug_loc}' if slug_loc and slug_loc != 'remote' else ''
    return [
        {'key': 'linkedin', 'name': 'LinkedIn', 'badge': 'Last 7 days', 'url': f'https://www.linkedin.com/jobs/search/?keywords={enc_q}&location={enc_loc}&f_TPR=r604800' + ('&f_E=2' if fresher else ''), 'color': '#0A66C2'},
        {'key': 'indeed', 'name': 'Indeed', 'badge': 'Indeed India', 'url': f'https://in.indeed.com/jobs?q={enc_q}&l={enc_loc}&fromage=7', 'color': '#2164F3'},
        {'key': 'naukri', 'name': 'Naukri', 'badge': 'India #1', 'url': f'https://www.naukri.com/{slug_q}-jobs{naukri_loc}' + ('?experience=0' if fresher else ''), 'color': '#275DF5'},
        {'key': 'glassdoor', 'name': 'Glassdoor', 'badge': 'Pay + Reviews', 'url': f'https://www.glassdoor.co.in/Job/jobs.htm?sc.keyword={enc_q}', 'color': '#0CAA41'},
        {'key': 'internshala', 'name': 'Internshala', 'badge': 'Fresher / Intern', 'url': f'https://internshala.com/jobs/keywords-{enc_q}/', 'color': '#008BDC'},
        {'key': 'wellfound', 'name': 'Wellfound', 'badge': 'Startups', 'url': f'https://wellfound.com/jobs?q={enc_q}', 'color': '#18181B'},
        {'key': 'cutshort', 'name': 'Cutshort', 'badge': 'Direct HR', 'url': f'https://cutshort.io/jobs?q={enc_q}', 'color': '#4F46E5'},
        {'key': 'instahyre', 'name': 'Instahyre', 'badge': 'Curated', 'url': f'https://www.instahyre.com/search-jobs/?job_functions=&skills={enc_q}', 'color': '#0D9488'},
        {'key': 'foundit', 'name': 'Foundit / Monster', 'badge': 'India Jobs', 'url': f'https://www.foundit.in/srp/results?query={enc_q}&locations={enc_loc}', 'color': '#6D28D9'},
        {'key': 'gmail', 'name': 'Gmail / Other', 'badge': 'Mail Alerts', 'url': '', 'color': '#D97706'},
        {'key': 'remotive', 'name': 'Remotive', 'badge': 'Free Live API', 'url': 'https://remotive.com/', 'color': '#0284C7'},
        {'key': 'remoteok', 'name': 'RemoteOK', 'badge': 'Free Live API', 'url': 'https://remoteok.com/', 'color': '#EF4444'},
        {'key': 'jobicy', 'name': 'Jobicy', 'badge': 'Free Live API', 'url': 'https://jobicy.com/', 'color': '#7C3AED'},
        {'key': 'arbeitnow', 'name': 'Arbeitnow', 'badge': 'Free Live API', 'url': 'https://www.arbeitnow.com/', 'color': '#EA580C'},
        {'key': 'himalayas', 'name': 'Himalayas', 'badge': 'Free Live API', 'url': 'https://himalayas.app/', 'color': '#2563EB'},
        {'key': 'greenhouse', 'name': 'Greenhouse ATS', 'badge': 'Direct Careers', 'url': 'https://boards.greenhouse.io/', 'color': '#16A34A'},
        {'key': 'lever', 'name': 'Lever ATS', 'badge': 'India Careers', 'url': 'https://jobs.lever.co/', 'color': '#0F766E'},
        {'key': 'ashby', 'name': 'Ashby ATS', 'badge': 'AI Careers', 'url': 'https://jobs.ashbyhq.com/', 'color': '#4338CA'},
        {
            'key': '',
            'name': 'LinkedIn +91 / WA',
            'badge': 'Phone Posts · 7d',
            'url': f'https://www.google.com/search?q={quote(f"site:linkedin.com/posts \"{q}\" (\"+91\" OR \"whatsapp\" OR \"call\") hiring", safe="")}&tbs=qdr:w',
            'color': '#16A34A',
        },
        {
            'key': '',
            'name': 'Direct HR Phone',
            'badge': 'WhatsApp Posts · 7d',
            'url': f'https://www.google.com/search?q={quote(f"\"{q}\" {loc} (\"whatsapp\" OR \"send resume\" OR \"call\") \"+91\" hiring", safe="")}&tbs=qdr:w',
            'color': '#15803D',
        },
    ]


def _query_tokens(query: str) -> list[str]:
    return [w for w in re.split(r'[^a-z0-9]+', (query or '').lower()) if len(w) >= 2]


def _location_match_rank(loc_text: str, target_location: str) -> int:
    tl = (target_location or '').lower()
    ll = (loc_text or '').lower()
    if tl and tl in ll:
        return 2
    if any(k in ll for k in ('india', 'bengaluru', 'bangalore', 'noida', 'gurgaon', 'gurugram', 'chandigarh', 'mohali', 'hyderabad', 'pune', 'mumbai', 'delhi', 'remote', 'anywhere')):
        return 1
    return 0


def _parse_posted_ts(raw: str | None) -> float:
    s = (raw or '').strip()
    if not s:
        return 0.0
    try:
        dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _normalize_job(
    *,
    job_id: str,
    title: str,
    company: str,
    location: str,
    url: str,
    source: str,
    posted_at: str = '',
    posted_label: str = 'Posted',
    salary: str = '',
    job_type: str = '',
    tags: list[str] | None = None,
    raw_desc: str = '',
    profile: dict,
) -> dict:
    plain = strip_html(raw_desc)
    emails = extract_emails(plain)
    phones = extract_phones(plain)
    extracted = extract_skills(f'{title} {plain}')
    merged_tags = list(dict.fromkeys([*(tags or []), *extracted]))[:8]
    score, matched_skills = compute_match_score(f'{plain} {" ".join(merged_tags)}', title, profile)
    scam_flags = detect_scam_flags(f'{title} {plain}')
    return {
        'id': job_id,
        'dedupe_key': make_dedupe_key(company, title),
        'title': title.strip(),
        'company': company.strip(),
        'job_location': (location or 'Remote').strip(),
        'apply_url': (url or '').strip(),
        'apply_email': emails[0] if emails else '',
        'apply_phone': phones[0] if phones else '',
        'source': source,
        'posted_at': posted_at,
        'posted_label': posted_label,
        'salary': salary,
        'job_type': job_type,
        'tags': merged_tags,
        'description': plain[:420],
        'score': score,
        'matchedSkills': matched_skills,
        'scamFlags': scam_flags,
    }


def _fetch_remotive(query: str, profile: dict) -> list[dict]:
    resp = requests.get(
        'https://remotive.com/api/remote-jobs',
        params={'search': query, 'limit': 20},
        headers=HEADERS,
        timeout=9,
    )
    resp.raise_for_status()
    jobs = resp.json().get('jobs', [])[:15]
    return [
        _normalize_job(
            job_id=f'remotive-{j.get("id")}',
            title=str(j.get('title') or ''),
            company=str(j.get('company_name') or ''),
            location=str(j.get('candidate_required_location') or 'Remote'),
            url=str(j.get('url') or ''),
            source='Remotive',
            posted_at=str(j.get('publication_date') or ''),
            salary=str(j.get('salary') or ''),
            job_type=str(j.get('job_type') or ''),
            tags=[str(t) for t in (j.get('tags') or [])],
            raw_desc=str(j.get('description') or ''),
            profile=profile,
        )
        for j in jobs
    ]


def _fetch_arbeitnow(query: str, profile: dict) -> list[dict]:
    resp = requests.get('https://www.arbeitnow.com/api/job-board-api', headers=HEADERS, timeout=9)
    resp.raise_for_status()
    raw = resp.json().get('data', [])
    tokens = _query_tokens(query)
    matched = [
        j for j in raw
        if not tokens or any(
            t in f'{j.get("title", "")} {j.get("company_name", "")} {" ".join(j.get("tags") or [])}'.lower()
            for t in tokens
        )
    ]
    results = []
    for j in matched[:12]:
        created_ts = j.get('created_at')
        posted = datetime.fromtimestamp(created_ts, tz=timezone.utc).isoformat() if isinstance(created_ts, (int, float)) else ''
        loc = f'Remote · {j.get("location") or "Global"}' if j.get('remote') else str(j.get('location') or 'Global')
        results.append(
            _normalize_job(
                job_id=f'arbeitnow-{j.get("slug")}',
                title=str(j.get('title') or ''),
                company=str(j.get('company_name') or ''),
                location=loc,
                url=str(j.get('url') or ''),
                source='Arbeitnow',
                posted_at=posted,
                job_type=', '.join(str(x) for x in (j.get('job_types') or [])),
                tags=[str(t) for t in (j.get('tags') or [])],
                raw_desc=str(j.get('description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_jobicy(query: str, profile: dict) -> list[dict]:
    tag = (query.strip().split() or ['python'])[0]
    resp = requests.get(
        'https://jobicy.com/api/v2/remote-jobs',
        params={'count': 15, 'tag': tag},
        headers=HEADERS,
        timeout=9,
    )
    resp.raise_for_status()
    jobs = resp.json().get('jobs', [])[:12]
    results = []
    for j in jobs:
        smin, smax = j.get('annualSalaryMin'), j.get('annualSalaryMax')
        cur = j.get('salaryCurrency') or 'USD'
        sal = f'{cur} {smin or ""}–{smax or ""}' if (smin or smax) else ''
        jtype = j.get('jobType')
        results.append(
            _normalize_job(
                job_id=f'jobicy-{j.get("id")}',
                title=str(j.get('jobTitle') or ''),
                company=str(j.get('companyName') or ''),
                location=str(j.get('jobGeo') or 'Remote'),
                url=str(j.get('url') or ''),
                source='Jobicy',
                posted_at=str(j.get('pubDate') or ''),
                salary=sal,
                job_type=', '.join(map(str, jtype)) if isinstance(jtype, list) else str(jtype or ''),
                tags=[str(t) for t in (j.get('jobIndustry') or [])],
                raw_desc=str(j.get('jobDescription') or j.get('jobExcerpt') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_himalayas(query: str, profile: dict) -> list[dict]:
    resp = requests.get('https://himalayas.app/jobs/api', params={'limit': 25}, headers=HEADERS, timeout=9)
    resp.raise_for_status()
    raw = resp.json().get('jobs', [])
    tokens = _query_tokens(query)
    matched = [
        j for j in raw
        if not tokens or any(
            t in f'{j.get("title", "")} {j.get("companyName", "")} {" ".join(j.get("categories") or [])}'.lower()
            for t in tokens
        )
    ]
    results = []
    for j in matched[:10]:
        locs = ', '.join(str(x) for x in (j.get('locationRestrictions') or [])[:3]) or 'Worldwide Remote'
        smin, smax = j.get('minSalary'), j.get('maxSalary')
        cur = j.get('currency') or 'USD'
        sal = f'{cur} {smin or ""}–{smax or ""}' if (smin or smax) else ''
        pub = j.get('pubDate')
        posted = datetime.fromtimestamp(pub, tz=timezone.utc).isoformat() if isinstance(pub, (int, float)) else ''
        results.append(
            _normalize_job(
                job_id=f'himalayas-{j.get("guid") or j.get("applicationLink")}',
                title=str(j.get('title') or ''),
                company=str(j.get('companyName') or ''),
                location=locs,
                url=str(j.get('applicationLink') or ''),
                source='Himalayas',
                posted_at=posted,
                salary=sal,
                job_type=str(j.get('employmentType') or ''),
                tags=[str(t) for t in (j.get('categories') or [])[:5]],
                raw_desc=str(j.get('excerpt') or j.get('description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_remoteok(query: str, profile: dict) -> list[dict]:
    resp = requests.get('https://remoteok.com/api', headers=HEADERS, timeout=9)
    resp.raise_for_status()
    raw = [x for x in resp.json() if isinstance(x, dict) and x.get('position')]
    tokens = _query_tokens(query)
    matched = [
        j for j in raw
        if not tokens or any(
            t in f'{j.get("position", "")} {j.get("company", "")} {" ".join(j.get("tags") or [])}'.lower()
            for t in tokens
        )
    ]
    results = []
    for j in matched[:12]:
        smin, smax = j.get('salary_min'), j.get('salary_max')
        sal = f'USD {smin:,}–{smax:,}' if (isinstance(smin, (int, float)) and smin > 0 and isinstance(smax, (int, float)) and smax > 0) else ''
        results.append(
            _normalize_job(
                job_id=f'remoteok-{j.get("id")}',
                title=str(j.get('position') or ''),
                company=str(j.get('company') or ''),
                location=str(j.get('location') or 'Remote Worldwide'),
                url=str(j.get('apply_url') or j.get('url') or ''),
                source='RemoteOK',
                posted_at=str(j.get('date') or ''),
                salary=sal,
                tags=[str(t) for t in (j.get('tags') or [])[:6]],
                raw_desc=str(j.get('description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_greenhouse_all(query: str, location: str, profile: dict) -> list[dict]:
    tokens = _query_tokens(query)
    candidates: list[tuple[int, dict]] = []

    def one(slug: str, company_name: str):
        r = requests.get(f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs', headers=HEADERS, timeout=7)
        if r.status_code != 200:
            return []
        out = []
        for j in r.json().get('jobs', []):
            title = str(j.get('title') or '')
            loc = str((j.get('location') or {}).get('name') or '')
            if tokens and not any(t in title.lower() for t in tokens):
                continue
            rank = _location_match_rank(loc, location)
            out.append((rank, company_name, slug, j))
        out.sort(key=lambda x: x[0], reverse=True)
        return out[:3]

    with ThreadPoolExecutor(max_workers=len(GREENHOUSE_BOARDS)) as pool:
        for res in pool.map(lambda b: one(b[0], b[1]), GREENHOUSE_BOARDS):
            for rank, company_name, slug, j in res:
                candidates.append((rank, {'company': company_name, 'slug': slug, 'raw': j}))

    candidates.sort(key=lambda x: x[0], reverse=True)
    results = []
    for _, item in candidates[:18]:
        j = item['raw']
        title = str(j.get('title') or '')
        loc = str((j.get('location') or {}).get('name') or 'Multiple Locations')
        dept = ', '.join(str(d.get('name')) for d in (j.get('departments') or []) if d.get('name'))
        first_pub = str(j.get('first_published') or '').strip()
        updated_at = str(j.get('updated_at') or '').strip()
        results.append(
            _normalize_job(
                job_id=f'gh-{item["slug"]}-{j.get("id")}',
                title=title,
                company=item['company'],
                location=loc,
                url=str(j.get('absolute_url') or ''),
                source='Greenhouse ATS',
                posted_at=first_pub or updated_at,
                posted_label='Posted' if first_pub else 'Updated',
                job_type=dept,
                tags=['Direct Company', item['company']],
                raw_desc=f'{title} at {item["company"]} ({loc}). Department: {dept}. Direct official Greenhouse career posting.',
                profile=profile,
            )
        )
    return results


def _fetch_lever_all(query: str, location: str, profile: dict) -> list[dict]:
    tokens = _query_tokens(query)
    results: list[dict] = []

    def one(slug: str, company_name: str):
        r = requests.get(f'https://api.lever.co/v0/postings/{slug}?mode=json', headers=HEADERS, timeout=8)
        if r.status_code != 200 or not isinstance(r.json(), list):
            return []
        matched = []
        for j in r.json():
            title = str(j.get('text') or '')
            cats = j.get('categories') or {}
            loc = str(cats.get('location') or 'India')
            team = str(cats.get('team') or cats.get('department') or '')
            if tokens and not any(t in f'{title} {team}'.lower() for t in tokens):
                continue
            matched.append((_location_match_rank(loc, location), j))
        matched.sort(key=lambda x: x[0], reverse=True)
        out = []
        for _, j in matched[:5]:
            cats = j.get('categories') or {}
            loc = str(cats.get('location') or 'India')
            created = j.get('createdAt')
            posted = datetime.fromtimestamp(created / 1000, tz=timezone.utc).isoformat() if isinstance(created, (int, float)) else ''
            desc = str(j.get('descriptionPlain') or j.get('description') or '')
            out.append(
                _normalize_job(
                    job_id=f'lever-{slug}-{j.get("id")}',
                    title=str(j.get('text') or ''),
                    company=company_name,
                    location=loc,
                    url=str(j.get('hostedUrl') or j.get('applyUrl') or ''),
                    source='Lever ATS (India)',
                    posted_at=posted,
                    job_type=str(cats.get('commitment') or ''),
                    tags=['Direct Company', company_name, str(cats.get('team') or '')],
                    raw_desc=desc,
                    profile=profile,
                )
            )
        return out

    with ThreadPoolExecutor(max_workers=len(LEVER_BOARDS)) as pool:
        for res in pool.map(lambda b: one(b[0], b[1]), LEVER_BOARDS):
            results.extend(res)
    return results[:15]


def _fetch_ashby_all(query: str, location: str, profile: dict) -> list[dict]:
    tokens = _query_tokens(query)
    results: list[dict] = []

    def one(slug: str, company_name: str):
        r = requests.get(f'https://api.ashbyhq.com/posting-api/job-board/{slug}', headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return []
        matched = []
        for j in r.json().get('jobs', []):
            title = str(j.get('title') or '')
            loc = str(j.get('location') or 'Global')
            if tokens and not any(t in title.lower() for t in tokens):
                continue
            matched.append((_location_match_rank(loc, location), j))
        matched.sort(key=lambda x: x[0], reverse=True)
        out = []
        for _, j in matched[:3]:
            out.append(
                _normalize_job(
                    job_id=f'ashby-{slug}-{j.get("id")}',
                    title=str(j.get('title') or ''),
                    company=company_name,
                    location=str(j.get('location') or ('Remote' if j.get('isRemote') else 'Global')),
                    url=str(j.get('jobUrl') or j.get('applyUrl') or ''),
                    source='Ashby ATS',
                    posted_at=str(j.get('publishedAt') or ''),
                    job_type=str(j.get('employmentType') or ''),
                    tags=['Direct Company', company_name, str(j.get('department') or '')],
                    raw_desc=str(j.get('descriptionPlain') or f'{j.get("title")} at {company_name}'),
                    profile=profile,
                )
            )
        return out

    with ThreadPoolExecutor(max_workers=len(ASHBY_BOARDS)) as pool:
        for res in pool.map(lambda b: one(b[0], b[1]), ASHBY_BOARDS):
            results.extend(res)
    return results[:15]


def _fetch_adzuna(query: str, location: str, profile: dict) -> list[dict]:
    resp = requests.get(
        'https://api.adzuna.com/v1/api/jobs/in/search/1',
        params={
            'app_id': settings.ADZUNA_APP_ID,
            'app_key': settings.ADZUNA_APP_KEY,
            'results_per_page': 15,
            'what': query,
            'where': location or 'india',
        },
        headers=HEADERS,
        timeout=9,
    )
    resp.raise_for_status()
    items = resp.json().get('results', [])
    results = []
    for j in items:
        smin, smax = j.get('salary_min'), j.get('salary_max')
        sal = f'₹{int(smin):,}–₹{int(smax):,}' if (smin and smax) else ''
        results.append(
            _normalize_job(
                job_id=f'adzuna-{j.get("id")}',
                title=str(j.get('title') or ''),
                company=str((j.get('company') or {}).get('display_name') or 'Company'),
                location=str((j.get('location') or {}).get('display_name') or 'India'),
                url=str(j.get('redirect_url') or ''),
                source='Adzuna India',
                posted_at=str(j.get('created') or ''),
                salary=sal,
                raw_desc=str(j.get('description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_jsearch(query: str, location: str, fresher: bool, allowed: list[str], profile: dict) -> list[dict]:
    role_q = f'{query} fresher' if fresher and 'fresher' not in query.lower() else query
    full_q = f'{role_q} {location or "India"}'.strip()
    resp = requests.get(
        'https://jsearch.p.rapidapi.com/search',
        params={'query': full_q, 'num_pages': 2, 'date_posted': 'month'},
        headers={
            **HEADERS,
            'X-RapidAPI-Key': settings.RAPIDAPI_JSEARCH_KEY,
            'X-RapidAPI-Host': 'jsearch.p.rapidapi.com',
        },
        timeout=12,
    )
    resp.raise_for_status()
    items = resp.json().get('data', [])[:30]
    results = []
    for j in items:
        apply_url = str(j.get('job_apply_link') or '')
        publisher = str(j.get('job_publisher') or '')
        matched_key = _match_allowed_platform(publisher, apply_url, allowed)
        src_name = PLATFORM_META[matched_key]['name'] if matched_key else (publisher or 'JSearch')
        if not matched_key:
            for opt in (j.get('apply_options') or []):
                opt_url = str(opt.get('apply_link') or '')
                opt_pub = str(opt.get('publisher') or '')
                mk = _match_allowed_platform(opt_pub, opt_url, allowed)
                if mk:
                    matched_key = mk
                    apply_url = opt_url
                    src_name = PLATFORM_META[mk]['name']
                    break
        loc_parts = [j.get('job_city'), j.get('job_country')]
        loc = ', '.join(str(x) for x in loc_parts if x) or ('Remote' if j.get('job_is_remote') else 'India')
        results.append(
            _normalize_job(
                job_id=f'jsearch-{j.get("job_id")}',
                title=str(j.get('job_title') or ''),
                company=str(j.get('employer_name') or ''),
                location=loc,
                url=apply_url,
                source=src_name,
                posted_at=str(j.get('job_posted_at_datetime_utc') or ''),
                job_type=str(j.get('job_employment_type') or ''),
                raw_desc=str(j.get('job_description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_serpapi_google_jobs(query: str, location: str, fresher: bool, allowed: list[str], profile: dict) -> list[dict]:
    role_q = f'{query} fresher' if fresher and 'fresher' not in query.lower() else query
    q_core = role_q if 'job' in role_q.lower() else f'{role_q} jobs'
    resp = requests.get(
        'https://serpapi.com/search.json',
        params={
            'engine': 'google_jobs',
            'q': f'{q_core} in {location or "India"}'.strip(),
            'gl': 'in',
            'hl': 'en',
            'api_key': settings.SERPAPI_API_KEY,
        },
        headers=HEADERS,
        timeout=12,
    )
    resp.raise_for_status()
    items = resp.json().get('jobs_results', [])[:30]
    results = []
    for idx, j in enumerate(items):
        apply_opts = j.get('apply_options') or []
        via = str(j.get('via') or '').replace('via ', '').strip()
        picked_key = ''
        picked_url = ''
        for opt in apply_opts:
            opt_title = str(opt.get('title') or '')
            opt_url = str(opt.get('link') or '')
            mk = _match_allowed_platform(opt_title, opt_url, allowed)
            if mk:
                picked_key = mk
                picked_url = opt_url
                break
        if not picked_url:
            picked_url = str((apply_opts[0] or {}).get('link') or j.get('share_link') or '') if apply_opts else str(j.get('share_link') or '')
            picked_key = _match_allowed_platform(via, picked_url, allowed)
        if not picked_url:
            continue
        src_name = PLATFORM_META[picked_key]['name'] if picked_key else (via or 'Google Jobs')
        exts = j.get('detected_extensions') or {}
        results.append(
            _normalize_job(
                job_id=f'serpapi-{j.get("job_id") or idx}',
                title=str(j.get('title') or ''),
                company=str(j.get('company_name') or ''),
                location=str(j.get('location') or location or 'India'),
                url=picked_url,
                source=src_name,
                posted_at=str(exts.get('posted_at') or ''),
                salary=str(exts.get('salary') or ''),
                job_type=str(exts.get('schedule_type') or ''),
                raw_desc=str(j.get('description') or ''),
                profile=profile,
            )
        )
    return results


def _fetch_jooble(query: str, location: str, profile: dict) -> list[dict]:
    resp = requests.post(
        f'https://jooble.org/api/{settings.JOOBLE_API_KEY}',
        json={'keywords': query, 'location': location or 'India'},
        headers={**HEADERS, 'Content-Type': 'application/json'},
        timeout=10,
    )
    resp.raise_for_status()
    items = resp.json().get('jobs', [])[:18]
    results = []
    for j in items:
        results.append(
            _normalize_job(
                job_id=f'jooble-{j.get("id")}',
                title=str(j.get('title') or ''),
                company=str(j.get('company') or 'Company'),
                location=str(j.get('location') or location or 'India'),
                url=str(j.get('link') or ''),
                source=str(j.get('source') or 'Jooble India'),
                posted_at=str(j.get('updated') or ''),
                salary=str(j.get('salary') or ''),
                job_type=str(j.get('type') or ''),
                raw_desc=str(j.get('snippet') or ''),
                profile=profile,
            )
        )
    return results


def search_all_platforms(
    query: str,
    location: str,
    fresher: bool,
    profile: dict,
    selected_platforms: str | list[str] | None = None,
    include_deep: bool = True,
) -> dict:
    q = (query or '').strip() or 'jobs'
    allowed = parse_selected_platforms(selected_platforms)
    launchers = build_platform_launchers(q, location, fresher)
    fetchers: list[tuple[str, callable]] = [
        ('Remotive', lambda: _fetch_remotive(q, profile)),
        ('Arbeitnow', lambda: _fetch_arbeitnow(q, profile)),
        ('Jobicy', lambda: _fetch_jobicy(q, profile)),
        ('Himalayas', lambda: _fetch_himalayas(q, profile)),
        ('RemoteOK', lambda: _fetch_remoteok(q, profile)),
    ]
    sources: list[dict] = []

    if include_deep:
        fetchers.extend([
            ('Greenhouse ATS', lambda: _fetch_greenhouse_all(q, location, profile)),
            ('Lever ATS (India)', lambda: _fetch_lever_all(q, location, profile)),
            ('Ashby ATS', lambda: _fetch_ashby_all(q, location, profile)),
        ])

        if settings.SERPAPI_API_KEY:
            fetchers.append(('SerpApi Google Jobs', lambda: _fetch_serpapi_google_jobs(q, location, fresher, allowed, profile)))
        else:
            sources.append({'name': 'SerpApi Google Jobs', 'count': 0, 'status': 'optional_unconfigured'})

        if settings.RAPIDAPI_JSEARCH_KEY:
            fetchers.append(('JSearch', lambda: _fetch_jsearch(q, location, fresher, allowed, profile)))
        else:
            sources.append({'name': 'JSearch', 'count': 0, 'status': 'optional_unconfigured'})

        if settings.ADZUNA_APP_ID and settings.ADZUNA_APP_KEY:
            fetchers.append(('Adzuna India', lambda: _fetch_adzuna(q, location, profile)))
        else:
            sources.append({'name': 'Adzuna India', 'count': 0, 'status': 'optional_unconfigured'})

        if settings.JOOBLE_API_KEY:
            fetchers.append(('Jooble India', lambda: _fetch_jooble(q, location, profile)))
        else:
            sources.append({'name': 'Jooble India', 'count': 0, 'status': 'optional_unconfigured'})
    else:
        sources.append({'name': 'Deep Search (Login Required)', 'count': 0, 'status': 'login_required'})

    combined: list[dict] = []
    seen: set[str] = set()

    if fetchers:
        with ThreadPoolExecutor(max_workers=len(fetchers)) as pool:
            future_map = {pool.submit(fn): name for name, fn in fetchers}
            for future in as_completed(future_map):
                name = future_map[future]
                try:
                    rows = future.result()
                    added = 0
                    for job in rows:
                        if not re.match(r'^https?://', job.get('apply_url') or '', re.I):
                            continue
                        if job['dedupe_key'] not in seen:
                            seen.add(job['dedupe_key'])
                            combined.append(job)
                            added += 1
                    sources.insert(0, {'name': name, 'count': added, 'status': 'ok'})
                except Exception as exc:
                    sources.append({'name': name, 'count': 0, 'status': 'error', 'error': str(exc)[:120]})

    combined.sort(key=lambda j: (j['score'], _parse_posted_ts(j.get('posted_at'))), reverse=True)
    return {
        'jobs': combined,
        'sources': sources,
        'launchers': launchers,
        'selectedPlatforms': allowed,
        'deepMode': bool(include_deep),
        'liveKeysConfigured': bool(include_deep and (settings.SERPAPI_API_KEY or settings.RAPIDAPI_JSEARCH_KEY)),
    }
