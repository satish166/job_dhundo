"""Pro tools: PDF resume auto-parser, ATS JD matcher, tailored cover letter, and mock interview helper."""
from __future__ import annotations

import io
import re

from .utils import (
    KNOWN_SKILLS,
    clean_whatsapp_digits,
    extract_emails,
    extract_phones,
    extract_urls,
)

EXTRA_GENERAL_SKILLS = [
    'Tally', 'GST', 'Accounting', 'Bookkeeping', 'Financial Analysis', 'SAP',
    'Sales', 'B2B Sales', 'Cold Calling', 'CRM', 'Salesforce', 'HubSpot', 'Lead Generation',
    'HR', 'Recruitment', 'Payroll', 'Onboarding', 'Employee Relations', 'ATS',
    'Digital Marketing', 'SEO', 'SEM', 'Google Ads', 'Meta Ads', 'Content Writing',
    'Social Media', 'Copywriting', 'Canva', 'Figma', 'Photoshop', 'Illustrator', 'UI/UX',
    'Customer Support', 'Operations', 'Supply Chain', 'Logistics', 'Project Management',
    'Agile', 'Scrum', 'Jira', 'Communication', 'Negotiation', 'Java', 'C++', 'Go', 'PHP',
    'Node', 'Flutter', 'Android', 'iOS', 'Linux', 'HTML', 'CSS', 'Tailwind', 'Bootstrap',
]

ALL_SKILL_VOCAB = list(dict.fromkeys([*KNOWN_SKILLS, *EXTRA_GENERAL_SKILLS]))


def extract_all_skills(text: str) -> list[str]:
    lower = (text or '').lower()
    hits = []
    for skill in ALL_SKILL_VOCAB:
        esc = re.escape(skill.lower())
        if re.search(rf'(?:^|[^a-z0-9]){esc}(?:$|[^a-z0-9])', lower, re.I):
            hits.append(skill)
    return hits


def extract_profile_from_pdf_bytes(pdf_bytes: bytes) -> dict:
    if not pdf_bytes or not pdf_bytes.startswith(b'%PDF-'):
        raise ValueError('Please upload a valid PDF file.')
    if len(pdf_bytes) > 5 * 1024 * 1024:
        raise ValueError('PDF file size must be 5 MB or less.')

    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    if not reader.pages:
        raise ValueError('PDF contains no readable pages.')
    chunks = []
    for page in reader.pages[:8]:
        try:
            chunks.append(page.extract_text() or '')
        except Exception:
            continue
    full_text = '\n'.join(chunks).strip()
    if not full_text:
        raise ValueError('Could not extract text from this PDF (it may be a scanned image).')

    lines = [re.sub(r'\s+', ' ', ln).strip() for ln in full_text.splitlines() if ln.strip()]
    header_skip = re.compile(r'(curriculum\s*vitae|resume|bio\s*data|page\s*\d|@|http|\+?\d{10})', re.I)
    name_guess = ''
    for ln in lines[:8]:
        if header_skip.search(ln):
            continue
        if 2 <= len(ln.split()) <= 4 and re.match(r"^[A-Za-z][A-Za-z.\s'-]{2,48}$", ln):
            name_guess = ln.title() if ln.isupper() else ln
            break

    emails = extract_emails(full_text)
    phones = extract_phones(full_text)
    raw_phone = phones[0] if phones else ''
    if raw_phone:
        digits = clean_whatsapp_digits(raw_phone)
        raw_phone = f'+{digits}' if digits else raw_phone

    urls = extract_urls(full_text)
    linkedin_url = next((u for u in urls if 'linkedin.com' in u.lower()), '')
    portfolio_url = next((u for u in urls if any(k in u.lower() for k in ('github.com', 'gitlab.com', 'behance.net', 'dribbble.com', 'vercel.app', 'netlify.app', 'portfolio'))), '')

    skills = extract_all_skills(full_text)[:20]

    exp_match = re.search(r'\b(\d{1,2}\+?\s*(?:years?|yrs?))\s*(?:of)?\s*(?:experience|exp)\b', full_text, re.I)
    if exp_match:
        experience = exp_match.group(1).strip()
    elif re.search(r'\b(fresher|entry[\s-]?level|intern|recent graduate)\b', full_text, re.I):
        experience = 'Fresher / Entry-level'
    else:
        experience = ''

    # Build a crisp summary from the first meaningful descriptive line/paragraph
    bio_lines = [ln for ln in lines[:20] if len(ln) >= 60 and not re.search(r'(email|phone|linkedin|github)', ln, re.I)]
    bio = bio_lines[0][:340] if bio_lines else ''

    extracted = {}
    if name_guess:
        extracted['fullName'] = name_guess
    if emails:
        extracted['email'] = emails[0]
    if raw_phone:
        extracted['phone'] = raw_phone
    if skills:
        extracted['skills'] = skills
    if experience:
        extracted['experience'] = experience
    if linkedin_url:
        extracted['linkedinUrl'] = linkedin_url
    if portfolio_url:
        extracted['portfolioUrl'] = portfolio_url
    if bio:
        extracted['bio'] = bio
    return {'extracted': extracted, 'textPreview': full_text[:600], 'pages': len(reader.pages)}


def analyze_jd_match(job: dict, profile: dict) -> dict:
    title = str(job.get('title') or '').strip()
    company = str(job.get('company') or 'your team').strip()
    desc = str(job.get('description') or job.get('reason') or '').strip()
    tags_txt = ' '.join(str(t) for t in (job.get('tags') or []))
    jd_text = f'{title} {company} {tags_txt} {desc}'

    user_skills = [s.strip() for s in (profile.get('skills') or []) if str(s).strip()]
    user_skills_lower = {s.lower(): s for s in user_skills}
    jd_skills = extract_all_skills(jd_text)

    matched = []
    missing = []
    for sk in jd_skills:
        if sk.lower() in user_skills_lower or sk.lower() in (profile.get('bio') or '').lower():
            matched.append(sk)
        else:
            missing.append(sk)

    # Also check direct overlap with candidate's skills even if not in vocab
    for sk in user_skills:
        if sk in matched:
            continue
        if re.search(rf'(?:^|[^a-z0-9]){re.escape(sk.lower())}(?:$|[^a-z0-9])', jd_text.lower(), re.I):
            matched.append(sk)

    if jd_skills:
        ats_pct = int(round((len(matched) / max(len(jd_skills), len(matched) + len(missing))) * 100))
        ats_pct = max(22, min(98, ats_pct + (12 if title and any(w in title.lower() for w in (profile.get('targetRole') or '').lower().split() if len(w) >= 3) else 0)))
    else:
        base_score = int(job.get('score') or 5)
        ats_pct = max(40, min(88, base_score * 9))

    tips = []
    if missing:
        tips.append(f'Add proof/projects for: {", ".join(missing[:5])}.')
    if title:
        tips.append(f'Mirror the exact title "{title}" in your resume headline/summary.')
    if not profile.get('resumeUrl'):
        tips.append('Add your live Google Drive / PDF Resume link in Profile so emails auto-include it.')
    if not profile.get('linkedinUrl'):
        tips.append('Add your LinkedIn profile URL for higher recruiter trust.')
    if not tips:
        tips.append('Strong skill alignment! Tailor 2 measurable bullet points before applying.')

    name = (profile.get('fullName') or '').strip() or '[Your Name]'
    top_skills = ', '.join((matched or user_skills)[:4]) or 'relevant skills'
    resume_line = f'Resume: {profile["resumeUrl"]}' if profile.get('resumeUrl') else 'Resume: [Attach PDF / add link in Profile]'
    contact_line = ' | '.join(x for x in (profile.get('email'), profile.get('phone')) if x)
    subject = f'Application for {title or "Open Role"} - {name}'
    cover_letter = '\n'.join(x for x in [
        f'Hi {company} Hiring Team,',
        '',
        f'I am excited to apply for the {title or "open"} position.',
        f'With hands-on experience in {top_skills}, I focus on delivering practical, reliable outcomes from day one.',
        f'Current level: {profile.get("experience") or "Ready to contribute"}{(" | Availability: " + profile["noticePeriod"]) if profile.get("noticePeriod") else ""}.',
        missing and f'I am also actively strengthening my practical work in {", ".join(missing[:2])} to add even faster value to your team.' or '',
        '',
        resume_line,
        f'LinkedIn: {profile["linkedinUrl"]}' if profile.get('linkedinUrl') else '',
        f'Portfolio: {profile["portfolioUrl"]}' if profile.get('portfolioUrl') else '',
        '',
        'Thank you for your time and consideration. I would love to discuss how I can contribute.',
        '',
        'Best regards,',
        name,
        contact_line,
    ] if x is not None).strip()

    return {
        'atsScore': ats_pct,
        'matchedSkills': matched[:12],
        'missingSkills': missing[:10],
        'tips': tips[:5],
        'subject': subject,
        'coverLetter': cover_letter,
        'mode': 'local_ats',
    }


def build_local_interview_reply(job: dict, user_msg: str, turn_index: int = 0) -> str:
    role = str(job.get('title') or 'this role').strip()
    company = str(job.get('company') or 'the company').strip()
    skills = extract_all_skills(f'{role} {job.get("description") or ""} {job.get("reason") or ""}')
    sk1 = skills[0] if skills else 'core skills'
    sk2 = skills[1] if len(skills) > 1 else 'problem solving'
    questions = [
        f'Shabash! Next question ({company} — {role}): Is role mein {sk1} ka use kaafi hota hai. Apna ek real project ya example batao jahan aapne {sk1} apply kiya ho.',
        f'Good answer! Ab situational question: Agar {company} mein aapko tight deadline par {sk2} se related blocker aaye, to aap step-by-step kaise solve karoge?',
        f'Nice clarity! Final question: Aapko {company} ke {role} position mein sabse zyada kya excite karta hai aur hum aapko hi kyun select karein?',
        f'Bahut badhiya mock interview! Quick feedback: Answer clear aur structured rakho (Situation → Action → Result), aur {sk1} ke measurable results zaroor mention karo. Estimated readiness: 7.5/10. Aur practice karni ho to bolo!',
    ]
    if turn_index < len(questions):
        return questions[turn_index]
    return questions[-1]
