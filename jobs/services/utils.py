"""Pure helper utilities for job normalization, Indian WhatsApp links, scam checks, and JD parsing."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta
from urllib.parse import quote
from zoneinfo import ZoneInfo

IST = ZoneInfo('Asia/Kolkata')

KNOWN_SKILLS = [
    'Python', 'SQL', 'Machine Learning', 'Deep Learning', 'Data Science', 'Data Analysis',
    'Pandas', 'NumPy', 'Scikit-learn', 'TensorFlow', 'PyTorch', 'NLP', 'LLM', 'RAG',
    'LangChain', 'OpenAI', 'GenAI', 'Computer Vision', 'FastAPI', 'Flask', 'Django',
    'React', 'Next.js', 'TypeScript', 'JavaScript', 'Node.js', 'PostgreSQL', 'MongoDB',
    'Power BI', 'Tableau', 'Excel', 'AWS', 'Azure', 'GCP', 'Docker', 'Kubernetes',
    'Git', 'Spark', 'Airflow', 'Statistics', 'MLOps', 'n8n', 'REST API',
]

SCAM_RULES = [
    (re.compile(r'\b(registration|security|processing|training|joining|placement)\s*(fee|fees|deposit|charge|charges)\b', re.I), 'Asks for fees/deposit'),
    (re.compile(r'\b(pay|send|transfer)\s*(rs\.?|inr|₹|\$|money|amount)\s*\d+', re.I), 'Requests money transfer'),
    (re.compile(r'\b(otp|one[- ]time password|cvv|pin\s*number|atm\s*pin)\b', re.I), 'Requests OTP/PIN/CVV'),
    (re.compile(r'\b(bank\s*account\s*details|upi\s*pin|aadhaar\s*otp|pan\s*card\s*copy)\b', re.I), 'Requests sensitive bank/ID details'),
    (re.compile(r'\b(earn\s*₹?\s*\d{4,}\s*(daily|per\s*day)|guaranteed\s*(job|placement|income)|no\s*interview\s*required)\b', re.I), 'Suspicious guaranteed-income claim'),
]


def today_ist() -> str:
    return datetime.now(IST).strftime('%Y-%m-%d')


def add_days_ist(base_date: str | None = None, days: int = 7) -> str:
    try:
        dt = datetime.strptime(base_date, '%Y-%m-%d').replace(tzinfo=IST) if base_date else datetime.now(IST)
    except ValueError:
        dt = datetime.now(IST)
    return (dt + timedelta(days=days)).strftime('%Y-%m-%d')


def make_dedupe_key(company: str, title: str) -> str:
    def slug(s: str) -> str:
        s = re.sub(r'[^a-z0-9]+', '-', (s or '').lower()).strip('-')
        return s[:60]
    return f'{slug(company) or "unknown"}|{slug(title) or "role"}'


def normalize_status(raw: str | None) -> str:
    s = (raw or 'saved').lower().strip()
    return s if s in {'saved', 'applied', 'interview', 'rejected', 'offer'} else 'saved'


def strip_html(raw: str | None) -> str:
    if not raw:
        return ''
    text = str(raw)
    # Unescape first so double-encoded HTML (&lt;p&gt;...&lt;/p&gt;) is stripped cleanly
    for _ in range(2):
        text = html.unescape(text)
        text = re.sub(r'<style[\s\S]*?</style>', ' ', text, flags=re.I)
        text = re.sub(r'<script[\s\S]*?</script>', ' ', text, flags=re.I)
        text = re.sub(r'<[^>]+>', ' ', text)
    text = html.unescape(text).replace('\xa0', ' ')
    text = re.sub(r'[\u200b-\u200f\u202a-\u202e\ufeff]+', '', text)
    return re.sub(r'\s+', ' ', text).strip()


def clean_whatsapp_digits(raw: str | None) -> str:
    """Clean phone number into digits for wa.me; auto-prefixes 91 for 10-digit Indian mobiles."""
    if not raw:
        return ''
    digits = re.sub(r'\D', '', str(raw))
    if not digits:
        return ''
    if digits.startswith('00'):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith('0') and digits[1] in '6789':
        digits = '91' + digits[1:]
    if len(digits) == 10 and digits[0] in '6789':
        digits = '91' + digits
    if len(digits) < 10 or len(digits) > 15:
        return ''
    return digits


def format_phone_display(raw: str | None) -> str:
    digits = clean_whatsapp_digits(raw)
    if not digits:
        return ''
    if len(digits) == 12 and digits.startswith('91'):
        return f'+91 {digits[2:7]} {digits[7:]}'
    return f'+{digits}'


def build_whatsapp_url(raw_phone: str | None, message: str) -> str:
    digits = clean_whatsapp_digits(raw_phone)
    if not digits:
        return ''
    return f'https://wa.me/{digits}?text={quote(message, safe="")}'


def build_mailto_url(to: str, subject: str, body: str) -> str:
    return f'mailto:{quote(to.strip(), safe="@.")}?subject={quote(subject, safe="")}&body={quote(body, safe="")}'


def detect_scam_flags(text: str | None) -> list[str]:
    if not text:
        return []
    flags = [label for pattern, label in SCAM_RULES if pattern.search(text)]
    return list(dict.fromkeys(flags))


def sanitize_apply_email(raw_email: str | None, exclude_emails: set[str] | None = None) -> str:
    e = str(raw_email or '').strip()
    e = re.sub(r'(?:website|apply|email|phone)+$', '', e, flags=re.I).lower()
    if not e or not re.match(r'^[^\s@]+@[^\s@]+\.[a-z]{2,12}$', e):
        return ''
    blocked = {x.strip().lower() for x in (exclude_emails or set()) if str(x or '').strip()}
    if e in blocked:
        return ''
    local_part, domain_part = e.split('@', 1)
    if re.search(r'\.(?:svg|png|jpe?g|gif|webp|ico|avif|woff2?|ttf|eot|css|js|map|json|xml|pdf|zip|gz|tar|mp[34]|mov|avi|apk|exe|dmg)$', domain_part, re.I):
        return ''
    if re.match(r'^(?:1x|2x|3x|4x)(?:[-.]|$)', domain_part, re.I):
        return ''
    if re.search(
        r'(no[-_.]?reply|donot[-_.]?reply|do[-_.]?not[-_.]?reply|noreply|mailer[-_.]?daemon|postmaster'
        r'|bounce|unsubscribe|opt[-_.]?out|auto[-_.]?reply|automated|notifications?'
        r'|invitations?|messages[-_.]?noreply|connections?'
        r'|customer[-_.]?support|customer[-_.]?care|helpdesk|servicedesk|^support$|^sales$|^billing$|^legal$|^compliance$|^dpo$'
        r'|job[-_.]?alerts?|alerts?(?:[-_.]|$)|digest|newsletter|bulletin|daemon|grievance'
        r'|privacy|abuse|security|feedback|webmaster|hostmaster)',
        local_part,
        re.I,
    ):
        return ''
    if re.search(r'(?:^|\.)(?:alerts?|notify|notifications?|updates?|bounce|mailer|newsletter|digest)\.', domain_part, re.I):
        return ''
    if re.search(
        r'(?:^|\.)(?:linkedin|indeed|naukri|glassdoor|internshala|wellfound|angel|cutshort|instahyre'
        r'|foundit|monsterindia|monster|shine|hirist|jooble|apna|timesjobs|ziprecruiter|workindia'
        r'|simplyhired|dice|careerbuilder|remotive|remoteok|jobicy|arbeitnow|himalayas|weworkremotely)\.(?:com|in|co|io|org|net|de|ai|tech|jobs)$'
        r'|(?:^|\.)(?:sendgrid\.net|amazonses\.com|mailgun\.org|mandrillapp\.com|postmarkapp\.com|sparkpostmail\.com'
        r'|hubspotemail\.net|mktomail\.com|greenhouse-mail\.io|smartrecruiters\.com|myworkdayjobs\.com'
        r'|icims\.com|taleo\.net|workablemail\.com|bamboohr\.com|applytojob\.com|jobvite\.com'
        r'|duckduckgo\.com|bing\.com|google\.com|yahoo\.com|cloudflare\.com'
        r'|example\.com|example\.org|example\.net|sentry\.io|wixpress\.com|schema\.org)$',
        domain_part,
        re.I,
    ):
        return ''
    return e


def extract_mailto_emails(html_text: str, exclude_emails: set[str] | None = None) -> list[str]:
    if not html_text:
        return []
    found = re.findall(r'href=["\']mailto:([^"\'\s<>?]+)', html_text, flags=re.I)
    cleaned = [sanitize_apply_email(e, exclude_emails=exclude_emails) for e in found]
    return list(dict.fromkeys(e for e in cleaned if e))


def extract_emails(text: str, exclude_emails: set[str] | None = None) -> list[str]:
    found = re.findall(r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,12}', text or '')
    cleaned = [sanitize_apply_email(e, exclude_emails=exclude_emails) for e in found]
    return list(dict.fromkeys(e for e in cleaned if e))


def extract_phones(text: str) -> list[str]:
    candidates = re.findall(r'(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}', text or '')
    valid: list[str] = []
    for c in candidates:
        raw_digits = re.sub(r'\D', '', c)
        if len(raw_digits) < 10 or len(raw_digits) > 13:
            continue
        if len(raw_digits) == 10 and re.match(r'^(19|20)\d{2}', raw_digits):
            continue
        cleaned = clean_whatsapp_digits(c)
        if not cleaned:
            continue
        if cleaned.startswith('91') and len(cleaned) == 12 and cleaned[2] in '6789':
            valid.append(f'+{cleaned}')
        elif c.strip().startswith('+') and len(cleaned) >= 11:
            valid.append(f'+{cleaned}')
    return list(dict.fromkeys(valid))


def extract_urls(text: str) -> list[str]:
    found = re.findall(r'https?://[^\s"\'<>)\]]+', text or '', flags=re.I)
    return list(dict.fromkeys(found))


def extract_skills(text: str) -> list[str]:
    lower = (text or '').lower()
    matched = []
    for skill in KNOWN_SKILLS:
        esc = re.escape(skill.lower())
        if re.search(rf'(?:^|[^a-z0-9]){esc}(?:$|[^a-z0-9])', lower, re.I):
            matched.append(skill)
    return matched


def compute_match_score(job_text: str, title: str, profile: dict) -> tuple[int, list[str]]:
    combined = f'{title} {job_text}'.lower()
    user_skills = [s.strip() for s in profile.get('skills', []) if s.strip()]
    matched = []
    for skill in user_skills:
        esc = re.escape(skill.lower())
        if re.search(rf'(?:^|[^a-z0-9]){esc}(?:$|[^a-z0-9])', combined, re.I):
            matched.append(skill)

    score = 3
    if user_skills:
        ratio = len(matched) / min(len(user_skills), 6)
        score += min(5, round(ratio * 5))

    target_role = (profile.get('targetRole') or '').lower()
    role_words = [w for w in re.split(r'[^a-z0-9]+', target_role) if len(w) >= 2 and w not in {'and', 'the', 'for'}]
    title_lower = (title or '').lower()
    hits = sum(1 for w in role_words if w in title_lower)
    if hits >= 2:
        score += 2
    elif hits == 1:
        score += 1

    if re.search(r'remote|india|anywhere|worldwide|bengaluru|bangalore|chandigarh|mohali|gurgaon|gurugram|noida|hyderabad|pune', job_text or '', re.I):
        score = min(10, score + 1)

    return max(1, min(10, score)), matched


def build_application_draft(job: dict, profile: dict) -> dict:
    name = (profile.get('fullName') or '').strip() or '[Your Name]'
    role = (job.get('title') or '').strip() or 'the open role'
    company = (job.get('company') or '').strip() or 'your team'
    matched_skills = job.get('matchedSkills') or []
    skills = ', '.join((matched_skills or profile.get('skills', []))[:3])
    resume_url = (profile.get('resumeUrl') or '').strip()
    resume_line = f'Resume: {resume_url}' if resume_url else 'Resume: [Add shareable Google Doc/Drive link in Profile]'
    exp = (profile.get('experience') or '').strip()
    notice = (profile.get('noticePeriod') or '').strip()
    portfolio = (profile.get('portfolioUrl') or '').strip()
    linkedin = (profile.get('linkedinUrl') or '').strip()
    contact = ' | '.join(p for p in [(profile.get('email') or '').strip(), (profile.get('phone') or '').strip()] if p)
    source = (job.get('source') or '').strip()

    subject = f'Application for {role} - {name}'

    email_lines = [
        f'Hi {company} Hiring Team,',
        '',
        f'I am excited to apply for the {role} position' + (f' (found via {source}).' if source else '.'),
    ]
    if skills:
        email_lines.append(f'My hands-on skills include {skills}, and I focus on building practical, reliable solutions.')
    elif profile.get('bio'):
        email_lines.append(profile['bio'])
    if exp:
        avail = f' | Availability: {notice}' if notice else ''
        email_lines.append(f'Experience level: {exp}{avail}.')
    email_lines.extend(['', resume_line])
    if portfolio:
        email_lines.append(f'Portfolio / GitHub: {portfolio}')
    if linkedin:
        email_lines.append(f'LinkedIn: {linkedin}')
    email_lines.extend([
        '',
        f'I would love to connect and discuss how I can contribute to {company}.',
        '',
        'Best regards,',
        name,
    ])
    if contact:
        email_lines.append(contact)

    wa_lines = [
        f'Hi! Main {name} hoon. Maine {company} mein *{role}* opening dekhi aur apply karna chahta/chahti hoon.',
    ]
    if skills:
        wa_lines.append(f'Key skills: {skills}.')
    if exp:
        wa_lines.append(f'Profile: {exp}.')
    wa_lines.append(resume_line)
    wa_lines.append('Thank you! Looking forward to hearing from you.')

    return {
        'subject': subject,
        'emailBody': '\n'.join(email_lines),
        'whatsappBody': '\n'.join(wa_lines),
    }


def parse_job_post_text(raw_text: str, profile: dict) -> dict:
    text = (raw_text or '').strip()
    emails = extract_emails(text)
    phones = extract_phones(text)
    urls = extract_urls(text)
    scam_flags = detect_scam_flags(text)
    skills = extract_skills(text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    title = ''
    company = ''
    location = ''
    for line in lines[:12]:
        if not title and re.match(r'^(role|position|job\s*title|hiring\s*for)\s*[:\-–]', line, re.I):
            title = re.sub(r'^(role|position|job\s*title|hiring\s*for)\s*[:\-–]\s*', '', line, flags=re.I).strip()
        elif not company and re.match(r'^(company|org|organization)\s*[:\-–]', line, re.I):
            company = re.sub(r'^(company|org|organization)\s*[:\-–]\s*', '', line, flags=re.I).strip()
        elif not location and re.match(r'^(location|city|work\s*mode)\s*[:\-–]', line, re.I):
            location = re.sub(r'^(location|city|work\s*mode)\s*[:\-–]\s*', '', line, flags=re.I).strip()

    if not title and lines:
        first = lines[0]
        m = re.match(r'^(.+?)\s+(?:at|@)\s+(.+)$', first, re.I)
        if m:
            title = re.sub(r'^hiring\s*[:\-–]?\s*', '', m.group(1), flags=re.I).strip()[:90]
            company = company or m.group(2).strip()[:70]
        else:
            title = first[:90]
    if not company and len(lines) > 1:
        company = re.sub(r'^(company|at)\s*[:\-–]?\s*', '', lines[1], flags=re.I).strip()[:70]
    if not location:
        m_loc = re.search(
            r'\b(remote(?:\s*,?\s*india)?|hybrid|work\s*from\s*home|bengaluru|bangalore|chandigarh|mohali|panchkula|noida|gurgaon|gurugram|delhi|ncr|mumbai|pune|hyderabad|chennai|kolkata|ahmedabad|jaipur|coimbatore)\b',
            text,
            re.I,
        )
        location = m_loc.group(0) if m_loc else 'India / Remote'

    lower = text.lower()
    if 'linkedin.com' in lower:
        source = 'LinkedIn'
    elif 'naukri.com' in lower:
        source = 'Naukri'
    elif 'internshala.com' in lower:
        source = 'Internshala'
    elif 'indeed.com' in lower:
        source = 'Indeed'
    elif 'whatsapp' in lower or 'wa.me' in lower:
        source = 'WhatsApp Group'
    else:
        source = 'User Paste'

    score, matched_skills = compute_match_score(text, title, profile)

    return {
        'title': title or 'Untitled Role',
        'company': company or 'Unknown Company',
        'job_location': location,
        'apply_email': emails[0] if emails else '',
        'all_emails': emails,
        'apply_phone': phones[0] if phones else '',
        'all_phones': phones,
        'apply_url': urls[0] if urls else '',
        'skills': skills,
        'matchedSkills': matched_skills,
        'score': score,
        'scamFlags': scam_flags,
        'source': source,
    }
