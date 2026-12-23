/* global lucide */
(() => {
  const CORE_PLATFORMS = ['linkedin', 'indeed', 'naukri', 'glassdoor'];

  function loadSavedPlatformSelection() {
    try {
      const parsed = JSON.parse(localStorage.getItem('jd_selected_platforms') || 'null');
      if (Array.isArray(parsed)) {
        return parsed.filter((k) => CORE_PLATFORMS.includes(k));
      }
    } catch (_) {}
    return [...CORE_PLATFORMS];
  }

  const state = {
    activeTab: 'discover',
    status: {},
    profile: {},
    discovered: [],
    lastRenderedJobs: [],
    lastQuery: '',
    liveKeysConfigured: false,
    selectedPlatforms: loadSavedPlatformSelection(),
    launchers: [],
    sources: [],
    tracked: [],
    counts: {},
    today: '',
    waQueue: { ready: [], skipped: [] },
    messages: [],
    sessionId: 'jd-web-' + (localStorage.getItem('jd_session_id') || (() => {
      const id = Math.random().toString(36).slice(2, 10);
      localStorage.setItem('jd_session_id', id);
      return id;
    })()),
    ttsEnabled: false,
    currentApplyJob: null,
  };

  const TAB_META = {
    discover: ['Discover Jobs', 'Fetch live openings across platforms & apply in 1 click'],
    tracker: ['Job Tracker', 'Synced job_hunt_log with follow-ups, emails & phone numbers'],
    whatsapp: ['WhatsApp Queue', 'Batch 1-click wa.me messages for every job with a phone number'],
    assistant: ['AI Career Assistant', 'Search, draft & apply on your behalf (linked to n8n)'],
    profile: ['Profile & Setup', 'Candidate profile, resume URL & n8n connection status'],
  };

  // --- Utilities ---
  function getCsrfToken() {
    const m = document.cookie.match(/(?:^|; )csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : '';
  }

  function esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeUrl(url) {
    const s = String(url || '').trim();
    if (!s) return '';
    if (/^(https?:\/\/|mailto:)/i.test(s)) return s;
    return '';
  }

  function cleanWaDigits(raw) {
    let d = String(raw || '').replace(/\D/g, '');
    if (!d) return '';
    if (d.startsWith('00')) d = d.slice(2);
    if (d.length === 11 && d.startsWith('0') && /^[6-9]/.test(d[1])) d = '91' + d.slice(1);
    if (d.length === 10 && /^[6-9]/.test(d)) d = '91' + d;
    if (d.length < 10 || d.length > 15) return '';
    return d;
  }

  function buildDraft(job) {
    const p = state.profile || {};
    const name = (p.fullName || '').trim() || '[Your Name]';
    const role = (job.title || '').trim() || 'the open role';
    const company = (job.company || '').trim() || 'your team';
    const skills = (job.matchedSkills && job.matchedSkills.length ? job.matchedSkills : (p.skills || [])).slice(0, 3).join(', ');
    const resume = (p.resumeUrl || '').trim() ? `Resume: ${p.resumeUrl.trim()}` : 'Resume: [Add link in Profile]';
    const contact = [p.email, p.phone].filter(Boolean).join(' | ');
    const subject = `Application for ${role} - ${name}`;
    const emailBody = [
      `Hi ${company} Hiring Team,`,
      '',
      `I am excited to apply for the ${role} position${job.source ? ` (found via ${job.source})` : ''}.`,
      skills ? `My hands-on skills include ${skills}, and I focus on building practical, reliable solutions.` : (p.bio || ''),
      p.experience ? `Experience level: ${p.experience}${p.noticePeriod ? ` | Availability: ${p.noticePeriod}` : ''}.` : '',
      '',
      resume,
      p.portfolioUrl ? `Portfolio / GitHub: ${p.portfolioUrl}` : '',
      p.linkedinUrl ? `LinkedIn: ${p.linkedinUrl}` : '',
      '',
      `I would love to connect and discuss how I can contribute to ${company}.`,
      '',
      'Best regards,',
      name,
      contact,
    ].filter((l, i, arr) => !(l === '' && arr[i - 1] === '')).join('\n');

    const waBody = [
      `Hi! Main ${name} hoon. Maine ${company} mein *${role}* opening dekhi aur apply karna chahta/chahti hoon.`,
      skills ? `Key skills: ${skills}.` : '',
      p.experience ? `Profile: ${p.experience}.` : '',
      resume,
      'Thank you! Looking forward to hearing from you.',
    ].filter(Boolean).join('\n');
    return { subject, emailBody, waBody };
  }

  function buildWaUrl(phone, text) {
    const d = cleanWaDigits(phone);
    if (!d) return '';
    return `https://wa.me/${d}?text=${encodeURIComponent(text)}`;
  }

  function renderSimpleMd(text) {
    let out = esc(text || '');
    out = out.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+|mailto:[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    out = out.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    out = out.replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
    out = out.replace(/`([^`]+)`/g, '<code>$1</code>');
    out = out.replace(/(^|\s)((?:https?:\/\/|mailto:)[^\s<]+?)([.,;:!?)]*)(?=\s|$|<)/g, '$1<a href="$2" target="_blank" rel="noopener noreferrer">$2</a>$3');
    const lines = out.split('\n');
    let html = '';
    let inUl = false;
    for (const line of lines) {
      if (/^\s*[-•]\s+/.test(line)) {
        if (!inUl) { html += '<ul>'; inUl = true; }
        html += `<li>${line.replace(/^\s*[-•]\s+/, '')}</li>`;
      } else {
        if (inUl) { html += '</ul>'; inUl = false; }
        if (line.trim()) html += `<p>${line}</p>`;
      }
    }
    if (inUl) html += '</ul>';
    return html;
  }

  function scoreClass(score) {
    if (score >= 8) return 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300';
    if (score >= 5) return 'bg-indigo-100 text-indigo-700 dark:bg-indigo-950/70 dark:text-indigo-300';
    return 'bg-slate-100 text-slate-600 dark:bg-slate-800 dark:text-slate-300';
  }

  function statusClass(status) {
    const map = {
      saved: 'bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200',
      applied: 'bg-indigo-100 text-indigo-700 dark:bg-indigo-950/70 dark:text-indigo-300',
      interview: 'bg-amber-100 text-amber-700 dark:bg-amber-950/70 dark:text-amber-300',
      offer: 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300',
      rejected: 'bg-rose-100 text-rose-700 dark:bg-rose-950/70 dark:text-rose-300',
    };
    return map[status] || map.saved;
  }

  function toast(msg, type = 'info') {
    const stack = document.getElementById('toast-stack');
    const el = document.createElement('div');
    const colors = {
      success: 'bg-emerald-600 text-white',
      error: 'bg-rose-600 text-white',
      warn: 'bg-amber-500 text-white',
      info: 'bg-slate-900 dark:bg-slate-100 text-white dark:text-slate-900',
    };
    el.className = `pointer-events-auto jd-fade-in px-4 py-3 rounded-xl shadow-lg text-xs font-semibold flex items-center gap-2 ${colors[type] || colors.info}`;
    el.textContent = msg;
    stack.appendChild(el);
    setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 220); }, 3600);
  }

  async function api(url, opts = {}) {
    const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) };
    if (opts.method && opts.method !== 'GET') {
      headers['X-CSRFToken'] = getCsrfToken();
    }
    const res = await fetch(url, { ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || data.message || `HTTP ${res.status}`);
    return data;
  }

  function refreshIcons() {
    if (window.lucide) lucide.createIcons();
  }

  // --- Theme ---
  function initTheme() {
    const saved = localStorage.getItem('jd_theme');
    if (saved === 'dark') document.documentElement.classList.add('dark');
    const toggle = () => {
      const dark = document.documentElement.classList.toggle('dark');
      localStorage.setItem('jd_theme', dark ? 'dark' : 'light');
      refreshIcons();
    };
    document.getElementById('btn-theme-toggle')?.addEventListener('click', toggle);
    document.getElementById('btn-theme-toggle-mobile')?.addEventListener('click', toggle);
  }

  // --- Navigation ---
  function switchTab(tab) {
    state.activeTab = tab;
    ['discover', 'tracker', 'whatsapp', 'assistant', 'profile'].forEach((t) => {
      document.getElementById(`tab-${t}`)?.classList.toggle('hidden', t !== tab);
    });
    document.querySelectorAll('[data-tab]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.tab === tab);
    });
    const [title, subtitle] = TAB_META[tab] || TAB_META.discover;
    document.getElementById('topbar-title').textContent = title;
    document.getElementById('topbar-subtitle').textContent = subtitle;
    if (tab === 'whatsapp') loadWhatsAppQueue();
    if (tab === 'tracker') loadTracker(false);
    if (tab === 'assistant') renderMessages();
    closeDrawer();
    refreshIcons();
  }

  // --- Status & Profile ---
  async function loadStatus() {
    const data = await api('/api/status/');
    state.status = data;
    const badge = document.getElementById('assistant-mode-badge');
    if (badge) {
      badge.textContent = data.n8nConfigured
        ? 'Live AI Career Assistant (GPT + Web Search + job_hunt_log)'
        : 'AI Career Assistant Ready · Search, Apply & WhatsApp';
    }
    renderIntegrations();
  }

  function renderIntegrations() {
    const s = state.status;
    const isPg = s.dbEngine === 'postgresql';
    const items = [
      ['Primary Database', true, isPg ? 'PostgreSQL Active' : 'SQLite (set DATABASE_URL for PG)'],
      ['n8n API Bridge (job-dhundo-api)', s.n8nConfigured, s.n8nConfigured ? 'Connected' : 'Add API Key'],
      ['AI Career Assistant (GPT + Web)', s.n8nConfigured, s.n8nConfigured ? 'Live' : 'Smart Local Fallback'],
      ['1-Click Gmail Send (n8n)', s.n8nConfigured, s.n8nConfigured ? 'Active' : 'mailto: Fallback'],
      ['WhatsApp Links (wa.me)', true, 'Free 1-Click Active'],
      ['WhatsApp Cloud API (Auto-send)', false, 'Not Connected'],
      ['ATS Boards (Greenhouse/Lever/Ashby)', true, 'Live · 0 Key'],
      ['Adzuna India Feed', s.adzunaConfigured, s.adzunaConfigured ? 'Active' : 'Optional Key'],
      ['JSearch (LinkedIn/Indeed/Glassdoor)', s.jsearchConfigured, s.jsearchConfigured ? 'Active' : 'Optional Key'],
      ['SerpApi Google Jobs (All Boards)', s.serpapiConfigured, s.serpapiConfigured ? 'Active' : 'Optional Key'],
      ['Jooble India API', s.joobleConfigured, s.joobleConfigured ? 'Active' : 'Optional Key'],
    ];
    document.getElementById('integration-list').innerHTML = items.map(([name, ok, tag]) => `
      <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl jd-surface-2 border" style="border-color: var(--jd-border)">
        <span class="font-medium">${esc(name)}</span>
        <span class="jd-pill ${ok ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300' : 'bg-slate-200/70 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}">${esc(tag)}</span>
      </div>
    `).join('');
  }

  async function loadProfile() {
    const data = await api('/api/profile/');
    state.profile = data.profile || {};
    const p = state.profile;
    document.getElementById('prof-name').value = p.fullName || '';
    document.getElementById('prof-email').value = p.email || '';
    document.getElementById('prof-phone').value = p.phone || '';
    document.getElementById('prof-role').value = p.targetRole || '';
    document.getElementById('prof-exp').value = p.experience || '';
    document.getElementById('prof-loc').value = p.location || '';
    document.getElementById('prof-notice').value = p.noticePeriod || '';
    document.getElementById('prof-ctc').value = p.expectedCtc || '';
    document.getElementById('prof-skills').value = (p.skills || []).join(', ');
    document.getElementById('prof-resume').value = p.resumeUrl || '';
    document.getElementById('prof-portfolio').value = p.portfolioUrl || '';
    document.getElementById('prof-linkedin').value = p.linkedinUrl || '';
    document.getElementById('prof-bio').value = p.bio || '';
  }

  async function saveProfile(e) {
    e.preventDefault();
    const payload = {
      fullName: document.getElementById('prof-name').value,
      email: document.getElementById('prof-email').value,
      phone: document.getElementById('prof-phone').value,
      targetRole: document.getElementById('prof-role').value,
      experience: document.getElementById('prof-exp').value,
      location: document.getElementById('prof-loc').value,
      noticePeriod: document.getElementById('prof-notice').value,
      expectedCtc: document.getElementById('prof-ctc').value,
      skills: document.getElementById('prof-skills').value,
      resumeUrl: document.getElementById('prof-resume').value,
      portfolioUrl: document.getElementById('prof-portfolio').value,
      linkedinUrl: document.getElementById('prof-linkedin').value,
      bio: document.getElementById('prof-bio').value,
    };
    const data = await api('/api/profile/', { method: 'PUT', body: JSON.stringify(payload) });
    state.profile = data.profile;
    toast('Profile saved! Drafts & match scores updated.', 'success');
  }

  // --- Discover ---
  async function searchJobs(e) {
    if (e) e.preventDefault();
    const q = (document.getElementById('search-query')?.value || '').trim();
    const location = (document.getElementById('search-location')?.value || '').trim() || 'India';
    const fresher = document.getElementById('search-fresher')?.checked ? '1' : '0';
    state.lastQuery = q;
    const btn = document.getElementById('btn-search-submit');
    btn.disabled = true;
    btn.innerHTML = '<i data-lucide="loader-2" class="w-4 h-4 animate-spin"></i><span>Searching...</span>';
    refreshIcons();

    const grid = document.getElementById('discover-grid');
    grid.innerHTML = Array.from({ length: 4 }).map(() => `
      <div class="jd-card p-5 space-y-3 animate-pulse">
        <div class="h-4 w-2/3 bg-slate-200 dark:bg-slate-700 rounded"></div>
        <div class="h-3 w-1/2 bg-slate-200 dark:bg-slate-700 rounded"></div>
        <div class="h-12 w-full bg-slate-100 dark:bg-slate-800 rounded"></div>
      </div>
    `).join('');

    try {
      const pList = (state.selectedPlatforms.length ? state.selectedPlatforms : CORE_PLATFORMS).join(',');
      const data = await api(`/api/jobs/search/?q=${encodeURIComponent(q)}&location=${encodeURIComponent(location)}&fresher=${fresher}&platforms=${encodeURIComponent(pList)}`);
      state.discovered = data.jobs || [];
      state.launchers = data.launchers || [];
      state.sources = data.sources || [];
      state.liveKeysConfigured = Boolean(data.liveKeysConfigured);
      renderLaunchers();
      renderSourceFilters();
      renderDiscovered();
      const shownCount = state.lastRenderedJobs.length;
      if (state.liveKeysConfigured) {
        toast(`Showing ${shownCount} jobs from selected platforms!`, 'success');
      } else {
        toast(`${shownCount} saved matching jobs dikh rahi hain (live auto-fetch ke liye SerpApi / JSearch key lagao).`, 'info');
      }
    } catch (err) {
      grid.innerHTML = `<div class="col-span-full jd-card p-8 text-center text-sm text-rose-500">${esc(err.message)}</div>`;
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<i data-lucide="search" class="w-4 h-4"></i><span>Search Jobs</span>';
      refreshIcons();
    }
  }

  function platformKeyFromName(name) {
    const lower = String(name || '').toLowerCase();
    for (const key of CORE_PLATFORMS) {
      if (lower.includes(key)) return key;
    }
    return '';
  }

  function jobPlatformKey(job) {
    const src = String(job?.source || '').toLowerCase();
    const url = String(job?.apply_url || '').toLowerCase();
    if (src.includes('linkedin') || url.includes('linkedin.com')) return 'linkedin';
    if (src.includes('indeed') || url.includes('indeed.')) return 'indeed';
    if (src.includes('naukri') || url.includes('naukri.com')) return 'naukri';
    if (src.includes('glassdoor') || url.includes('glassdoor.')) return 'glassdoor';
    return '';
  }

  function normalizeTrackedAsJob(t) {
    return {
      ...t,
      job_location: t.job_location || 'India',
      posted_at: t.posted_at || t.updated_at || t.created_at || '',
      posted_label: t.posted_at ? (t.posted_label || 'Posted') : 'Saved',
      score: Number(t.score || 0),
      description: t.description || t.reason || 'Saved in your Job Dhundo tracker.',
      tags: Array.isArray(t.tags) ? t.tags : [],
      matchedSkills: Array.isArray(t.matchedSkills) ? t.matchedSkills : [],
      scamFlags: Array.isArray(t.scamFlags) ? t.scamFlags : [],
      _fromTracker: true,
    };
  }

  function matchesQueryText(job, rawQuery) {
    const q = String(rawQuery || '').trim().toLowerCase();
    if (!q || q === 'jobs' || q === 'all') return true;
    const tokens = q.split(/[^a-z0-9]+/).filter((t) => t.length >= 2);
    if (!tokens.length) return true;
    const hay = `${job.title || ''} ${job.company || ''} ${job.job_location || ''} ${job.description || ''} ${job.reason || ''} ${(job.tags || []).join(' ')}`.toLowerCase();
    return tokens.some((t) => hay.includes(t));
  }

  function getCombinedJobPool() {
    const byKey = new Map();
    for (const j of state.discovered) {
      if (!j?.dedupe_key) continue;
      if (!jobPlatformKey(j)) continue;
      byKey.set(j.dedupe_key.toLowerCase(), j);
    }
    for (const t of state.tracked) {
      if (!t?.dedupe_key) continue;
      if (!jobPlatformKey(t)) continue;
      const k = t.dedupe_key.toLowerCase();
      if (!byKey.has(k) && matchesQueryText(t, state.lastQuery)) {
        byKey.set(k, normalizeTrackedAsJob(t));
      }
    }
    return Array.from(byKey.values());
  }

  function getPlatformCount(key) {
    if (!key) return 0;
    return getCombinedJobPool().filter((j) => jobPlatformKey(j) === key).length;
  }

  function saveSelectedPlatforms(list) {
    state.selectedPlatforms = list.filter((k) => CORE_PLATFORMS.includes(k));
    try {
      localStorage.setItem('jd_selected_platforms', JSON.stringify(state.selectedPlatforms));
    } catch (_) {}
  }

  function togglePlatformSelection(key) {
    if (!CORE_PLATFORMS.includes(key)) return;
    const next = state.selectedPlatforms.includes(key)
      ? state.selectedPlatforms.filter((k) => k !== key)
      : [...state.selectedPlatforms, key];
    saveSelectedPlatforms(next);
    renderLaunchers();
    renderDiscovered();
  }

  function setSelectedPlatforms(list, opts = {}) {
    saveSelectedPlatforms(list);
    renderLaunchers();
    renderDiscovered();
    if (opts.scroll) {
      const anchor = document.getElementById('platform-filter-banner') || document.getElementById('discover-grid');
      anchor?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  function renderLaunchers() {
    const container = document.getElementById('platform-launchers');
    if (!container) return;
    const fallbackLaunchers = [
      { key: 'linkedin', name: 'LinkedIn', color: '#0A66C2' },
      { key: 'indeed', name: 'Indeed', color: '#2164F3' },
      { key: 'naukri', name: 'Naukri', color: '#275DF5' },
      { key: 'glassdoor', name: 'Glassdoor', color: '#0CAA41' },
    ];
    const items = CORE_PLATFORMS.map((k) => {
      const match = state.launchers.find((l) => (l.key || platformKeyFromName(l.name)) === k);
      const fb = fallbackLaunchers.find((f) => f.key === k);
      return match ? { ...match, key: k } : fb;
    });

    container.innerHTML = items.map((l) => {
      const isSelected = state.selectedPlatforms.includes(l.key);
      const cnt = getPlatformCount(l.key);
      return `
        <button type="button" data-platform-key="${esc(l.key)}" aria-pressed="${isSelected ? 'true' : 'false'}"
          class="jd-card text-left p-3.5 flex flex-col justify-between gap-2 transition ${isSelected ? 'ring-2 ring-indigo-500 border-indigo-500 bg-indigo-50/75 dark:bg-indigo-950/50' : 'opacity-65 hover:opacity-100 hover:border-indigo-400'}">
          <div class="flex items-center justify-between gap-1.5 w-full">
            <span class="inline-flex items-center gap-1.5">
              <span class="w-4 h-4 rounded-md border flex items-center justify-center text-[10px] font-bold ${isSelected ? 'bg-indigo-600 border-indigo-600 text-white' : 'border-slate-300 dark:border-slate-600 text-transparent'}">✓</span>
              <span class="w-2.5 h-2.5 rounded-full shrink-0" style="background:${esc(l.color)}"></span>
            </span>
            <span class="text-[10px] font-bold px-1.5 py-0.5 rounded-full ${cnt > 0 ? 'bg-indigo-100 dark:bg-indigo-900/60 text-indigo-700 dark:text-indigo-300' : 'jd-surface-2 jd-muted'}">${cnt} jobs</span>
          </div>
          <div>
            <div class="font-bold text-sm leading-tight">${esc(l.name)}</div>
            <div class="text-[10px] jd-muted mt-0.5">${isSelected ? 'Showing in results' : 'Hidden (click to show)'}</div>
          </div>
        </button>
      `;
    }).join('');

    container.querySelectorAll('[data-platform-key]').forEach((btn) => {
      btn.addEventListener('click', () => togglePlatformSelection(btn.dataset.platformKey));
    });

    const allBtn = document.getElementById('btn-select-all-platforms');
    if (allBtn) {
      const allOn = state.selectedPlatforms.length === CORE_PLATFORMS.length;
      allBtn.textContent = allOn ? 'All 4 Selected ✓' : 'Select All 4';
    }

    const noticeEl = document.getElementById('live-key-notice');
    if (noticeEl) {
      if (!state.liveKeysConfigured) {
        noticeEl.className = 'jd-card px-3.5 py-2.5 border-amber-300/70 dark:border-amber-700/60 bg-amber-50/70 dark:bg-amber-950/35 text-[11px] flex flex-wrap items-center justify-between gap-2';
        noticeEl.innerHTML = `
          <span>
            <strong>Live Auto-Fetch Setup Pending:</strong> Abhi sirf aapki saved LinkedIn/Indeed jobs dikh rahi hain. <strong>Kisi bhi job</strong> (Python, Sales, HR, Accountant, Design...) ki LIVE LinkedIn, Indeed, Naukri &amp; Glassdoor jobs ke liye Vercel Env Vars mein free <code class="font-mono">SERPAPI_API_KEY</code> (ya <code class="font-mono">RAPIDAPI_JSEARCH_KEY</code>) add karni hogi — hum directly scrape nahi karte.
          </span>
          <button type="button" id="btn-notice-paste" class="shrink-0 text-[11px] font-bold px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white transition">Paste Job Post</button>
        `;
        document.getElementById('btn-notice-paste')?.addEventListener('click', () => openAddModal({ source: 'LinkedIn' }));
      } else {
        noticeEl.className = 'hidden';
        noticeEl.innerHTML = '';
      }
    }
    refreshIcons();
  }

  function renderSourceFilters() {
    const badges = document.getElementById('source-badges');
    if (!badges) return;
    badges.innerHTML = state.sources.map((s) => {
      if (s.status === 'ok') {
        return `<span class="jd-pill bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800/50">${esc(s.name)}: ${s.count}</span>`;
      }
      if (s.status === 'optional_unconfigured') {
        return `<span class="jd-pill jd-surface-2 border jd-muted" style="border-color: var(--jd-border)">${esc(s.name)}: Key needed</span>`;
      }
      return `<span class="jd-pill bg-rose-50 dark:bg-rose-950/60 text-rose-600 dark:text-rose-300">${esc(s.name)} offline</span>`;
    }).join('');
  }

  function parsePostedMs(raw) {
    const s = String(raw || '').trim();
    if (!s) return 0;
    const rel = s.toLowerCase().match(/^(\d+)\+?\s*(min(?:ute)?|hour|hr|day|week|wk|month|mo)s?\s*ago$/);
    if (rel) {
      const n = Number(rel[1]);
      const unit = rel[2];
      const mult = unit.startsWith('min') ? 60e3
        : (unit.startsWith('hour') || unit === 'hr') ? 3600e3
        : unit.startsWith('day') ? 86400e3
        : (unit.startsWith('week') || unit === 'wk') ? 7 * 86400e3
        : 30 * 86400e3;
      return Date.now() - n * mult;
    }
    const hasTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(s);
    const normalized = /^\d{4}-\d{2}-\d{2}T/.test(s) && !hasTz ? `${s}Z` : s;
    const ms = Date.parse(normalized);
    return Number.isFinite(ms) ? ms : 0;
  }

  function formatPostedIst(raw, label = 'Posted') {
    const s = String(raw || '').trim();
    if (/^\d+\+?\s*(min(?:ute)?|hour|hr|day|week|wk|month|mo)s?\s*ago$/i.test(s)) {
      return `${label} ${s}`;
    }
    const ms = parsePostedMs(s);
    if (!ms) {
      return s ? `${label} ${s}` : 'Upload time not provided';
    }
    const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
    let ago = '';
    if (diffSec < 60) ago = 'just now';
    else if (diffSec < 3600) ago = `${Math.floor(diffSec / 60)}m ago`;
    else if (diffSec < 86400) ago = `${Math.floor(diffSec / 3600)}h ago`;
    else if (diffSec < 86400 * 30) ago = `${Math.floor(diffSec / 86400)}d ago`;
    else ago = `${Math.floor(diffSec / (86400 * 30))}mo ago`;
    const dt = new Date(ms);
    const fmt = new Intl.DateTimeFormat('en-IN', {
      timeZone: 'Asia/Kolkata',
      day: '2-digit',
      month: 'short',
      year: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      hour12: true,
    }).format(dt);
    return `${label} ${ago} · ${fmt} IST`;
  }

  function renderDiscovered() {
    const contactFilter = document.getElementById('filter-contact')?.value || 'all';
    const sortBy = document.getElementById('sort-jobs').value;
    const trackedMap = new Map(state.tracked.map((t) => [t.dedupe_key.toLowerCase(), t]));
    const selected = state.selectedPlatforms;
    const niceName = { linkedin: 'LinkedIn', indeed: 'Indeed', naukri: 'Naukri', glassdoor: 'Glassdoor' };

    let list = selected.length
      ? getCombinedJobPool().filter((j) => selected.includes(jobPlatformKey(j)))
      : [];
    if (contactFilter === 'phone') list = list.filter((j) => Boolean(j.apply_phone));
    else if (contactFilter === 'email') list = list.filter((j) => Boolean(j.apply_email));
    else if (contactFilter === 'any') list = list.filter((j) => Boolean(j.apply_email || j.apply_phone));
    if (sortBy === 'newest') {
      list.sort((a, b) => parsePostedMs(b.posted_at) - parsePostedMs(a.posted_at));
    } else {
      list.sort((a, b) => (b.score - a.score) || (parsePostedMs(b.posted_at) - parsePostedMs(a.posted_at)));
    }
    state.lastRenderedJobs = list;

    const banner = document.getElementById('platform-filter-banner');
    if (banner) {
      const selLabels = selected.map((k) => niceName[k]).join(', ');
      banner.className = 'jd-card px-4 py-2.5 flex flex-wrap items-center justify-between gap-2 border-indigo-400/50 bg-indigo-50/60 dark:bg-indigo-950/35';
      banner.innerHTML = `
        <div class="text-xs font-semibold min-w-0">
          ${selected.length
            ? `Showing <strong>${list.length}</strong> job(s) from <strong>${esc(selLabels)}</strong>${state.lastQuery ? ` for “${esc(state.lastQuery)}”` : ''}`
            : 'Koi platform selected nahi hai — upar se LinkedIn, Indeed, Naukri ya Glassdoor select karo.'}
        </div>
        <div class="flex items-center gap-2 shrink-0">
          ${state.lastQuery ? `<button type="button" id="btn-clear-search-q" class="text-[11px] font-semibold px-2.5 py-1 rounded-lg border jd-surface hover:border-indigo-400 transition" style="border-color: var(--jd-border)">Clear search</button>` : ''}
          ${selected.length < CORE_PLATFORMS.length ? `<button type="button" id="btn-banner-all4" class="text-[11px] font-bold px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white transition">Show All 4</button>` : ''}
        </div>
      `;
      document.getElementById('btn-banner-all4')?.addEventListener('click', () => setSelectedPlatforms([...CORE_PLATFORMS]));
      document.getElementById('btn-clear-search-q')?.addEventListener('click', () => {
        const inp = document.getElementById('search-query');
        if (inp) inp.value = '';
        searchJobs();
      });
    }

    const grid = document.getElementById('discover-grid');
    if (!list.length) {
      const title = !selected.length
        ? 'Koi platform select nahi hai'
        : state.lastQuery
          ? `“${state.lastQuery}” ke liye selected platforms par koi job nahi mili`
          : 'Selected platforms par abhi koi job nahi hai';
      const detail = !selected.length
        ? 'Upar se kam se kam ek platform (LinkedIn, Indeed, Naukri, Glassdoor) select karo.'
        : !state.liveKeysConfigured
          ? 'Live auto-fetch ke liye free SERPAPI_API_KEY (LinkedIn + Indeed + Naukri + Glassdoor) ya RAPIDAPI_JSEARCH_KEY Vercel Env Vars mein add karo — ya koi bhi job post Paste JD se add kar lo.'
          : 'Alag keyword try karo, location broad rakho (India / Remote), ya baaki platforms select karo.';
      grid.innerHTML = `<div class="col-span-full jd-card p-10 text-center space-y-3">
        <div class="font-bold">${esc(title)}</div>
        <p class="text-xs jd-muted max-w-xl mx-auto">${esc(detail)}</p>
        <div class="flex flex-wrap justify-center gap-2 pt-1">
          ${!selected.length ? `<button type="button" id="btn-empty-select-all" class="jd-btn-primary text-xs px-3.5 py-2 rounded-xl">Select All 4 Platforms</button>` : `<button type="button" id="btn-empty-paste-jd" class="jd-btn-primary text-xs px-3.5 py-2 rounded-xl">Paste Job Post</button>`}
          ${state.lastQuery ? `<button type="button" id="btn-empty-clear-q" class="text-xs font-semibold px-3.5 py-2 rounded-xl border hover:border-indigo-400 transition" style="border-color: var(--jd-border)">Show all saved jobs</button>` : ''}
        </div>
      </div>`;
      document.getElementById('btn-empty-select-all')?.addEventListener('click', () => setSelectedPlatforms([...CORE_PLATFORMS]));
      document.getElementById('btn-empty-paste-jd')?.addEventListener('click', () => openAddModal({ source: niceName[selected[0]] || 'LinkedIn' }));
      document.getElementById('btn-empty-clear-q')?.addEventListener('click', () => {
        const inp = document.getElementById('search-query');
        if (inp) inp.value = '';
        searchJobs();
      });
      refreshIcons();
      return;
    }

    grid.innerHTML = list.map((j, idx) => {
      const saved = trackedMap.get(j.dedupe_key.toLowerCase());
      const draft = buildDraft(j);
      const waUrl = j.apply_phone ? buildWaUrl(j.apply_phone, draft.waBody) : '';
      const hasScam = j.scamFlags && j.scamFlags.length > 0;
      const postedText = formatPostedIst(j.posted_at, j.posted_label || 'Posted');
      return `
        <article class="jd-card p-5 flex flex-col justify-between gap-3.5" data-job-idx="${idx}">
          <div class="space-y-2.5">
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-1.5 mb-1.5">
                  <span class="jd-pill bg-indigo-50 dark:bg-indigo-950/60 text-indigo-600 dark:text-indigo-300">${esc(j.source)}</span>
                  <span class="jd-pill ${scoreClass(j.score)}">${j.score}/10 Match</span>
                  ${saved ? `<span class="jd-pill ${statusClass(saved.status)}">${esc(saved.status)}</span>` : ''}
                </div>
                <h3 class="font-bold text-sm sm:text-base leading-snug line-clamp-2">${esc(j.title)}</h3>
                <p class="text-xs font-semibold jd-muted mt-0.5 truncate">${esc(j.company)} · ${esc(j.job_location)}</p>
                <p class="text-[11px] jd-muted mt-1 inline-flex items-center gap-1">
                  <i data-lucide="clock" class="w-3 h-3 shrink-0"></i>
                  <span>${esc(postedText)}</span>
                </p>
              </div>
            </div>

            ${j.salary || j.job_type ? `
              <div class="flex flex-wrap gap-1.5 text-[11px] font-medium jd-muted">
                ${j.salary ? `<span class="px-2 py-0.5 rounded-md jd-surface-2 border" style="border-color: var(--jd-border)">${esc(j.salary)}</span>` : ''}
                ${j.job_type ? `<span class="px-2 py-0.5 rounded-md jd-surface-2 border" style="border-color: var(--jd-border)">${esc(j.job_type)}</span>` : ''}
              </div>
            ` : ''}

            ${hasScam ? `
              <div class="p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-900 text-[11px] text-rose-700 dark:text-rose-300 font-semibold">
                ⚠️ Scam Warning: ${esc(j.scamFlags.join(', '))}
              </div>
            ` : ''}

            <p class="text-xs jd-muted leading-relaxed line-clamp-3">${esc(j.description || 'Open listing to review full details.')}</p>

            ${j.tags && j.tags.length ? `
              <div class="flex flex-wrap gap-1.5">
                ${j.tags.slice(0, 5).map((t) => {
                  const hit = (j.matchedSkills || []).includes(t);
                  return `<span class="text-[10px] font-semibold px-2 py-0.5 rounded-md ${hit ? 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300' : 'jd-surface-2 jd-muted'}">${esc(t)}</span>`;
                }).join('')}
              </div>
            ` : ''}

            ${j.apply_email || j.apply_phone ? `
              <div class="flex flex-wrap gap-2 pt-1 text-[11px]">
                ${j.apply_email ? `<span class="text-indigo-600 dark:text-indigo-400 font-medium truncate">✉️ ${esc(j.apply_email)}</span>` : ''}
                ${j.apply_phone ? `<span class="text-emerald-600 dark:text-emerald-400 font-medium">📱 ${esc(j.apply_phone)}</span>` : ''}
              </div>
            ` : ''}
          </div>

          <div class="flex flex-wrap items-center gap-1.5 pt-3 border-t" style="border-color: var(--jd-border)">
            <a href="${esc(safeUrl(j.apply_url))}" target="_blank" rel="noopener noreferrer" class="jd-btn-primary text-xs px-3 py-1.5 rounded-lg inline-flex items-center gap-1">
              <i data-lucide="external-link" class="w-3 h-3"></i> Apply
            </a>
            <button data-action="mail" data-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-indigo-400 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="mail" class="w-3 h-3"></i> Mail
            </button>
            ${waUrl && !hasScam ? `
              <a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" data-action="wa-click" data-key="${esc(j.dedupe_key)}" class="jd-btn-wa text-xs px-2.5 py-1.5 rounded-lg inline-flex items-center gap-1">
                <i data-lucide="message-circle" class="w-3 h-3"></i> WA
              </a>
            ` : ''}
            <button data-action="save" data-key="${esc(j.dedupe_key)}" class="ml-auto text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-emerald-500 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="${saved ? 'check' : 'bookmark'}" class="w-3 h-3 ${saved ? 'text-emerald-500' : ''}"></i>
              ${saved ? 'Saved' : 'Save'}
            </button>
          </div>
        </article>
      `;
    }).join('');

    grid.querySelectorAll('[data-action="mail"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (job) openApplyModal(job);
      });
    });
    grid.querySelectorAll('[data-action="save"]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (!job) return;
        await saveJob(job, 'saved');
      });
    });
    grid.querySelectorAll('[data-action="wa-click"]').forEach((link) => {
      link.addEventListener('click', async () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === link.dataset.key);
        if (job) await saveJob(job, 'saved');
      });
    });
    refreshIcons();
  }

  // --- Tracker ---
  async function loadTracker(syncRemote = false) {
    try {
      const data = await api(`/api/jobs/log/${syncRemote ? '?sync=1' : ''}`);
      state.tracked = data.jobs || [];
      state.counts = data.counts || {};
      state.today = data.today || '';
      document.getElementById('nav-tracker-count').textContent = state.counts.total || 0;
      document.getElementById('nav-wa-count').textContent = state.counts.withPhone || 0;
      renderTracker();
      renderLaunchers();
      renderDiscovered();
      if (syncRemote) {
        if (data.synced) toast('Synced live with n8n job_hunt_log!', 'success');
        else if (data.syncError) toast(`n8n sync error: ${data.syncError}`, 'warn');
        else toast('Loaded saved jobs from database.', 'info');
      }
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function saveJob(job, status = 'saved') {
    try {
      const res = await api('/api/jobs/log/', {
        method: 'POST',
        body: JSON.stringify({
          dedupe_key: job.dedupe_key,
          title: job.title,
          company: job.company,
          job_location: job.job_location || '',
          apply_url: job.apply_url || '',
          apply_email: job.apply_email || '',
          apply_phone: job.apply_phone || '',
          source: job.source || 'Job Dhundo Web',
          score: job.score || 0,
          status,
          reason: job.reason || (job.matchedSkills?.length ? `Matched: ${job.matchedSkills.join(', ')}` : ''),
        }),
      });
      toast(`${job.company} saved${res.n8nSynced ? ' & synced to n8n!' : ' to tracker!'}`, 'success');
      await loadTracker(false);
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderTracker() {
    const c = state.counts;
    document.getElementById('tracker-stats').innerHTML = [
      ['Total Jobs', c.total || 0, 'text-slate-900 dark:text-white'],
      ['Applied', c.applied || 0, 'text-indigo-600 dark:text-indigo-400'],
      ['With Phone', c.withPhone || 0, 'text-emerald-600 dark:text-emerald-400'],
      ['With Email', c.withEmail || 0, 'text-violet-600 dark:text-violet-400'],
      ['Interviews', c.interview || 0, 'text-amber-600 dark:text-amber-400'],
      ['Follow-ups Due', c.followupsDue || 0, 'text-rose-600 dark:text-rose-400'],
    ].map(([label, val, cls]) => `
      <div class="jd-card p-3.5">
        <div class="text-[11px] font-semibold jd-muted">${esc(label)}</div>
        <div class="text-2xl font-extrabold mt-0.5 ${cls}">${val}</div>
      </div>
    `).join('');

    const q = document.getElementById('tracker-search').value.toLowerCase().trim();
    const filt = document.getElementById('tracker-status-filter').value;
    let rows = [...state.tracked];
    if (q) {
      rows = rows.filter((j) =>
        `${j.title} ${j.company} ${j.apply_email} ${j.apply_phone} ${j.job_location} ${j.source}`.toLowerCase().includes(q)
      );
    }
    if (filt === 'with_phone') rows = rows.filter((j) => cleanWaDigits(j.apply_phone));
    else if (filt === 'followup_due') rows = rows.filter((j) => j.followup_due && j.followup_due <= state.today && !['rejected', 'offer'].includes(j.status));
    else if (filt !== 'all') rows = rows.filter((j) => j.status === filt);

    const container = document.getElementById('tracker-list');
    if (!rows.length) {
      container.innerHTML = `<div class="jd-card p-10 text-center text-sm jd-muted">No jobs match your filter yet. Add one via "Paste JD / Add Job" or save from Discover!</div>`;
      return;
    }

    container.innerHTML = rows.map((j) => {
      const draft = buildDraft(j);
      const waUrl = j.apply_phone ? buildWaUrl(j.apply_phone, draft.waBody) : '';
      const overdue = j.followup_due && j.followup_due <= state.today && !['rejected', 'offer'].includes(j.status);
      return `
        <div class="jd-card p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div class="space-y-1.5 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="font-bold text-sm sm:text-base">${esc(j.title)}</h3>
              <span class="jd-pill ${statusClass(j.status)}">${esc(j.status)}</span>
              <span class="jd-pill ${scoreClass(j.score)}">${j.score}/10</span>
              <span class="jd-pill jd-surface-2 border jd-muted" style="border-color: var(--jd-border)">${esc(j.source)}</span>
              ${overdue ? `<span class="jd-pill bg-rose-100 text-rose-700 dark:bg-rose-950/70 dark:text-rose-300">Follow-up due: ${esc(j.followup_due)}</span>` : ''}
            </div>
            <div class="text-xs jd-muted flex flex-wrap items-center gap-x-3 gap-y-1">
              <span class="font-semibold text-slate-700 dark:text-slate-200">${esc(j.company)}</span>
              <span>${esc(j.job_location || '—')}</span>
              ${j.apply_email ? `<span class="text-indigo-600 dark:text-indigo-400">✉️ ${esc(j.apply_email)}</span>` : ''}
              ${j.apply_phone ? `<span class="text-emerald-600 dark:text-emerald-400 font-semibold">📱 ${esc(j.apply_phone)}</span>` : '<span class="text-amber-600 dark:text-amber-400">No phone yet</span>'}
              ${j.followup_due ? `<span>Follow-up: ${esc(j.followup_due)}</span>` : ''}
            </div>
            ${j.reason ? `<p class="text-xs jd-muted">${esc(j.reason)}</p>` : ''}
          </div>
          <div class="flex flex-wrap items-center gap-2 shrink-0">
            <select data-status-key="${esc(j.dedupe_key)}" class="jd-input rounded-lg px-2.5 py-1.5 text-xs font-semibold">
              ${['saved', 'applied', 'interview', 'offer', 'rejected'].map((s) => `<option value="${s}" ${j.status === s ? 'selected' : ''}>${s[0].toUpperCase() + s.slice(1)}</option>`).join('')}
            </select>
            ${waUrl ? `<a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" class="jd-btn-wa text-xs px-2.5 py-1.5 rounded-lg inline-flex items-center gap-1"><i data-lucide="message-circle" class="w-3.5 h-3.5"></i> WA</a>` : ''}
            ${cleanWaDigits(j.apply_phone) ? `<a href="tel:+${cleanWaDigits(j.apply_phone)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-emerald-500 inline-flex items-center gap-1" style="border-color: var(--jd-border)"><i data-lucide="phone" class="w-3 h-3"></i> Call</a>` : ''}
            <button data-edit-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-indigo-400" style="border-color: var(--jd-border)">Edit / #</button>
            <button data-mail-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-indigo-400" style="border-color: var(--jd-border)">Mail</button>
            ${safeUrl(j.apply_url) ? `<a href="${esc(safeUrl(j.apply_url))}" target="_blank" rel="noopener noreferrer" class="p-1.5 rounded-lg border jd-muted hover:text-indigo-500" style="border-color: var(--jd-border)"><i data-lucide="external-link" class="w-3.5 h-3.5"></i></a>` : ''}
            <button data-del-key="${esc(j.dedupe_key)}" title="Delete" class="p-1.5 rounded-lg border jd-muted hover:text-rose-500" style="border-color: var(--jd-border)"><i data-lucide="trash-2" class="w-3.5 h-3.5"></i></button>
          </div>
        </div>
      `;
    }).join('');

    container.querySelectorAll('[data-status-key]').forEach((sel) => {
      sel.addEventListener('change', async () => {
        const job = state.tracked.find((x) => x.dedupe_key === sel.dataset.statusKey);
        if (job) await saveJob(job, sel.value);
      });
    });
    container.querySelectorAll('[data-edit-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.editKey);
        if (job) openAddModal(job);
      });
    });
    container.querySelectorAll('[data-mail-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.mailKey);
        if (job) openApplyModal(job);
      });
    });
    container.querySelectorAll('[data-del-key]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        try {
          await api(`/api/jobs/log/${encodeURIComponent(btn.dataset.delKey)}/`, { method: 'DELETE' });
          toast('Job removed from local tracker.', 'info');
          await loadTracker(false);
        } catch (err) {
          toast(err.message, 'error');
        }
      });
    });
    refreshIcons();
  }

  // --- WhatsApp Queue ---
  async function loadWhatsAppQueue() {
    const data = await api('/api/whatsapp/queue/');
    state.waQueue = data;
    document.getElementById('nav-wa-count').textContent = data.readyCount || 0;
    const sentCount = (data.ready || []).filter((x) => x.whatsappSent).length;
    const pendingSafe = (data.ready || []).filter((x) => !x.whatsappSent && x.waUrl && !(x.scamFlags?.length)).length;
    const launchBtn = document.getElementById('btn-wa-launch-next');
    if (launchBtn) {
      launchBtn.disabled = pendingSafe === 0;
      launchBtn.classList.toggle('opacity-50', pendingSafe === 0);
      launchBtn.classList.toggle('cursor-not-allowed', pendingSafe === 0);
    }

    document.getElementById('wa-stats').innerHTML = [
      ['Ready w/ Number', data.readyCount || 0, 'text-emerald-600 dark:text-emerald-400'],
      ['Already Messaged', sentCount, 'text-indigo-600 dark:text-indigo-400'],
      ['Skipped (No #)', data.skippedCount || 0, 'text-amber-600 dark:text-amber-400'],
    ].map(([l, v, cls]) => `
      <div class="jd-card p-4">
        <div class="text-xs font-semibold jd-muted">${esc(l)}</div>
        <div class="text-2xl font-extrabold mt-0.5 ${cls}">${v}</div>
      </div>
    `).join('');

    const readyEl = document.getElementById('wa-ready-list');
    if (!data.ready || !data.ready.length) {
      readyEl.innerHTML = `
        <div class="jd-card p-8 text-center space-y-2.5">
          <div class="w-12 h-12 rounded-2xl bg-emerald-50 dark:bg-emerald-950/60 text-emerald-600 dark:text-emerald-400 flex items-center justify-center mx-auto">
            <i data-lucide="message-circle-plus" class="w-6 h-6"></i>
          </div>
          <h3 class="font-bold">Abhi kisi saved job mein phone/WhatsApp number nahi hai</h3>
          <p class="text-xs jd-muted max-w-md mx-auto">
            Neeche "Skipped" jobs mein <b>Add Number</b> click karo ya <b>Add Job w/ Number</b> se koi bhi job post paste karo jisme recruiter ka WhatsApp number ho — instant 1-click links yahin ready ho jayenge!
          </p>
        </div>
      `;
    } else {
      readyEl.innerHTML = data.ready.map((item, idx) => `
        <div class="jd-card p-4 sm:p-5 space-y-3" data-wa-idx="${idx}">
          <div class="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <div class="flex flex-wrap items-center gap-2">
                <span class="font-bold text-sm sm:text-base">${esc(item.title)}</span>
                <span class="jd-pill ${statusClass(item.status)}">${esc(item.status)}</span>
                ${item.whatsappSent ? '<span class="jd-pill bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300">✓ Sent</span>' : '<span class="jd-pill bg-amber-100 text-amber-700 dark:bg-amber-950/70 dark:text-amber-300">Pending</span>'}
              </div>
              <div class="text-xs jd-muted mt-0.5">
                <span class="font-semibold text-slate-700 dark:text-slate-200">${esc(item.company)}</span>
                · 📱 <span class="font-mono font-semibold text-emerald-600 dark:text-emerald-400">${esc(item.displayPhone)}</span>
                · ${esc(item.source)}
              </div>
            </div>
            ${item.scamFlags?.length ? `<span class="jd-pill bg-rose-100 text-rose-700">⚠️ Scam: ${esc(item.scamFlags.join(', '))}</span>` : ''}
          </div>
          <textarea data-wa-msg="${idx}" rows="4" class="jd-input w-full rounded-xl px-3 py-2 text-xs leading-relaxed">${esc(item.message)}</textarea>
          <div class="flex flex-wrap items-center gap-2">
            ${item.scamFlags?.length ? '' : `
              <button data-wa-open="${idx}" class="jd-btn-wa text-xs px-4 py-2 rounded-xl inline-flex items-center gap-1.5">
                <i data-lucide="message-circle" class="w-4 h-4"></i>
                1-Click Open WhatsApp
              </button>
              <a href="tel:+${esc(item.cleanPhone)}" class="text-xs font-semibold px-3 py-2 rounded-xl border hover:border-emerald-500 inline-flex items-center gap-1.5" style="border-color: var(--jd-border)">
                <i data-lucide="phone" class="w-3.5 h-3.5"></i> Call
              </a>
            `}
            <button data-wa-copy="${idx}" class="text-xs font-semibold px-3 py-2 rounded-xl border inline-flex items-center gap-1.5" style="border-color: var(--jd-border)">
              <i data-lucide="copy" class="w-3.5 h-3.5"></i> Copy Msg
            </button>
            <button data-wa-mark="${idx}" class="ml-auto text-xs font-semibold px-3 py-2 rounded-xl border border-emerald-400 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/40 transition">
              Mark Sent &amp; Applied
            </button>
          </div>
        </div>
      `).join('');

      readyEl.querySelectorAll('[data-wa-open]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const idx = Number(btn.dataset.waOpen);
          const item = state.waQueue.ready[idx];
          const text = readyEl.querySelector(`[data-wa-msg="${idx}"]`).value;
          const url = buildWaUrl(item.rawPhone, text);
          if (url) window.open(url, '_blank', 'noopener,noreferrer');
        });
      });
      readyEl.querySelectorAll('[data-wa-copy]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const idx = Number(btn.dataset.waCopy);
          const text = readyEl.querySelector(`[data-wa-msg="${idx}"]`).value;
          await navigator.clipboard.writeText(text);
          toast('WhatsApp message copied!', 'success');
        });
      });
      readyEl.querySelectorAll('[data-wa-mark]').forEach((btn) => {
        btn.addEventListener('click', async () => {
          const item = state.waQueue.ready[Number(btn.dataset.waMark)];
          await api('/api/apply/whatsapp-sent/', {
            method: 'POST',
            body: JSON.stringify({ dedupe_key: item.dedupe_key }),
          });
          toast(`${item.company} marked sent & applied (+7d follow-up)!`, 'success');
          await Promise.all([loadWhatsAppQueue(), loadTracker(false)]);
        });
      });
    }

    const skipEl = document.getElementById('wa-skipped-list');
    skipEl.innerHTML = (data.skipped || []).map((s) => `
      <div class="jd-card p-3.5 flex items-center justify-between gap-2">
        <div class="min-w-0">
          <div class="font-bold text-xs truncate">${esc(s.title)} · ${esc(s.company)}</div>
          <div class="text-[11px] jd-muted">${esc(s.reason)}</div>
        </div>
        <button data-add-num-key="${esc(s.dedupe_key)}" class="shrink-0 text-[11px] font-semibold px-2.5 py-1.5 rounded-lg border border-emerald-400 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-50 dark:hover:bg-emerald-950/40">
          + Add Number
        </button>
      </div>
    `).join('') || '<p class="text-xs jd-muted">All tracked jobs have phone numbers!</p>';

    skipEl.querySelectorAll('[data-add-num-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.addNumKey);
        if (job) openAddModal(job);
      });
    });
    refreshIcons();
  }

  // --- Assistant ---
  async function loadChatHistory() {
    const data = await api(`/api/assistant/chat/?sessionId=${encodeURIComponent(state.sessionId)}`);
    state.messages = data.messages || [];
    if (!state.messages.length) {
      state.messages = [{
        id: 'welcome',
        role: 'assistant',
        source: state.status.n8nConfigured ? 'n8n' : 'local',
        content: 'Hi! Main tumhara **Job Dhundo AI Career Assistant** hoon.\n\nMujhe bolo:\n- *"Remote Python Data Science jobs dhundo"*\n- *"Best job apply karo mere behalf pe"*\n- *"Job list me jiska number available hai unko WhatsApp msg bhejo"*\n- *"Mere saved jobs aur follow-ups dikhao"*',
        cards: [],
      }];
    }
    renderMessages();
  }

  function renderCardsHtml(cards, prefix) {
    if (!cards || !cards.length) return '';
    return cards.map((card, cIdx) => {
      if (card.type === 'whatsapp_batch') {
        const ready = card.ready || [];
        return `
          <div class="mt-2.5 p-3 rounded-xl border border-emerald-300/70 dark:border-emerald-800 bg-emerald-50/70 dark:bg-emerald-950/30 space-y-2">
            <div class="text-xs font-bold text-emerald-700 dark:text-emerald-300">WhatsApp Batch Scan: ${card.readyCount || 0} Ready · ${card.skippedCount || 0} Skipped</div>
            ${ready.map((it) => `
              <div class="p-2.5 rounded-lg jd-surface border flex items-center justify-between gap-2 text-xs" style="border-color: var(--jd-border)">
                <div class="min-w-0">
                  <div class="font-bold truncate">${esc(it.title)} — ${esc(it.company)}</div>
                  <div class="font-mono text-[11px] text-emerald-600 dark:text-emerald-400">${esc(it.displayPhone || it.rawPhone)}</div>
                </div>
                ${it.waUrl ? `<a href="${esc(it.waUrl)}" target="_blank" rel="noopener noreferrer" class="jd-btn-wa px-2.5 py-1.5 rounded-lg text-[11px] shrink-0">Open WA</a>` : '<span class="text-rose-600 text-[10px] font-bold">Blocked (Scam)</span>'}
              </div>
            `).join('') || '<p class="text-[11px] jd-muted">No jobs have apply_phone yet. Use "Add / Paste Job" to add recruiter numbers.</p>'}
          </div>
        `;
      }
      if (card.type === 'job_picks' && Array.isArray(card.jobs)) {
        const key = `${prefix}-${cIdx}`;
        return `
          <div class="mt-2.5 space-y-2">
            ${card.jobs.slice(0, 4).map((j, jIdx) => `
              <div class="p-3 rounded-xl jd-surface border flex items-center justify-between gap-2 text-xs" style="border-color: var(--jd-border)">
                <div class="min-w-0">
                  <div class="font-bold truncate">${esc(j.title)}</div>
                  <div class="jd-muted truncate">${esc(j.company)} · ${esc(j.source)} · <b>${j.score}/10</b></div>
                </div>
                <div class="flex items-center gap-1 shrink-0">
                  ${safeUrl(j.apply_url) ? `<a href="${esc(safeUrl(j.apply_url))}" target="_blank" rel="noopener noreferrer" class="jd-btn-primary px-2.5 py-1 rounded-lg text-[11px]">Apply</a>` : ''}
                  <button data-card-save="${key}-${jIdx}" class="px-2 py-1 rounded-lg border text-[11px] font-semibold" style="border-color: var(--jd-border)">Save</button>
                </div>
              </div>
            `).join('')}
          </div>
        `;
      }
      if (card.type === 'email_draft') {
        const key = `${prefix}-${cIdx}`;
        return `
          <div class="mt-2.5 p-3 rounded-xl border border-indigo-300/70 dark:border-indigo-800 bg-indigo-50/70 dark:bg-indigo-950/30 space-y-2 text-xs">
            <div class="font-bold text-indigo-700 dark:text-indigo-300">Ready Apply Draft: ${esc(card.job?.title)} @ ${esc(card.job?.company)}</div>
            ${card.alreadyApplied ? '<div class="text-amber-700 dark:text-amber-300 font-semibold">⚠️ Already logged as applied in tracker!</div>' : ''}
            <div class="text-[11px] jd-muted"><b>To:</b> ${esc(card.to || '(not listed — add manually)')}</div>
            <div class="text-[11px] jd-muted"><b>Subject:</b> ${esc(card.subject)}</div>
            <div class="flex flex-wrap gap-1.5 pt-1">
              <button data-card-apply="${key}" class="jd-btn-primary px-3 py-1.5 rounded-lg text-[11px]">Review &amp; 1-Click Send</button>
              ${card.whatsappUrl ? `<a href="${esc(card.whatsappUrl)}" target="_blank" rel="noopener noreferrer" class="jd-btn-wa px-3 py-1.5 rounded-lg text-[11px]">Open WhatsApp</a>` : ''}
            </div>
          </div>
        `;
      }
      return '';
    }).join('');
  }

  function renderMessagesInto(el, prefix) {
    if (!el) return;
    el.innerHTML = state.messages.map((m, idx) => `
      <div class="flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}">
        <div class="max-w-[90%] sm:max-w-[82%] rounded-2xl px-4 py-3 text-xs sm:text-sm ${
          m.role === 'user'
            ? 'bg-gradient-to-br from-indigo-600 to-violet-600 text-white rounded-br-sm'
            : 'jd-surface-2 border rounded-bl-sm'
        }" style="${m.role === 'user' ? '' : 'border-color: var(--jd-border)'}">
          <div class="jd-chat-md leading-relaxed">${m.role === 'user' ? esc(m.content) : renderSimpleMd(m.content)}</div>
          ${m.role === 'assistant' ? renderCardsHtml(m.cards, `${prefix}-${idx}`) : ''}
          ${m.role === 'assistant' ? `<div class="text-[10px] jd-muted mt-1.5 font-medium">${m.source === 'n8n' ? '⚡ n8n AI Career Assistant' : '✨ Smart Local Assistant'}</div>` : ''}
        </div>
      </div>
    `).join('');
    el.scrollTop = el.scrollHeight;

    el.querySelectorAll('[data-card-save]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const parts = btn.dataset.cardSave.split('-');
        const mIdx = Number(parts[1]);
        const cIdx = Number(parts[2]);
        const jIdx = Number(parts[3]);
        const j = state.messages[mIdx]?.cards?.[cIdx]?.jobs?.[jIdx];
        if (j) await saveJob(j, 'saved');
      });
    });
    el.querySelectorAll('[data-card-apply]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const parts = btn.dataset.cardApply.split('-');
        const mIdx = Number(parts[1]);
        const cIdx = Number(parts[2]);
        const card = state.messages[mIdx]?.cards?.[cIdx];
        if (card) openApplyModal({ ...card.job, apply_email: card.to || card.job?.apply_email }, card.subject, card.body);
      });
    });
  }

  function renderMessages() {
    renderMessagesInto(document.getElementById('assistant-messages'), 'full');
    renderMessagesInto(document.getElementById('drawer-messages'), 'drawer');
    refreshIcons();
  }

  async function sendAssistantMessage(rawText, opts = {}) {
    const message = String(rawText || '').trim();
    if (!message) return '';
    state.messages.push({ id: 'tmp-u-' + Date.now(), role: 'user', content: message });
    state.messages.push({ id: 'tmp-a', role: 'assistant', content: 'Soch raha hoon...', source: state.status.n8nConfigured ? 'n8n' : 'local' });
    renderMessages();

    try {
      const data = await api('/api/assistant/chat/', {
        method: 'POST',
        body: JSON.stringify({
          message,
          sessionId: state.sessionId,
          contextJobs: state.discovered.slice(0, 12),
        }),
      });
      state.messages = state.messages.filter((m) => m.id !== 'tmp-a');
      state.messages.push(data.assistantMessage);
      renderMessages();
      const replyText = data.assistantMessage?.content || '';
      if (!opts.skipTts && state.ttsEnabled && 'speechSynthesis' in window) {
        speakText(replyText);
      }
      if (data.n8nError) toast(`Fallback to local mode: ${data.n8nError}`, 'warn');
      return replyText;
    } catch (err) {
      state.messages = state.messages.filter((m) => m.id !== 'tmp-a');
      toast(err.message, 'error');
      renderMessages();
      return `Error: ${err.message}`;
    }
  }

  function updateFabVisibility(drawerOpen = false) {
    const cluster = document.getElementById('jd-fab-cluster');
    const fab = document.getElementById('btn-fab-assistant');
    if (fab) fab.classList.toggle('hidden', drawerOpen || state.activeTab === 'assistant');
    if (cluster) cluster.classList.toggle('hidden', drawerOpen || voice.active);
  }

  function openDrawer() {
    document.getElementById('assistant-drawer-backdrop').classList.remove('hidden');
    document.getElementById('assistant-drawer').classList.remove('translate-x-full');
    updateFabVisibility(true);
    renderMessages();
  }

  function closeDrawer() {
    document.getElementById('assistant-drawer-backdrop').classList.add('hidden');
    document.getElementById('assistant-drawer').classList.add('translate-x-full');
    updateFabVisibility(false);
  }

  // --- Live Talking Voice Assistant (Hands-Free 2-Way Voice + Command Execution) ---
  const voice = {
    active: false,
    minimized: false,
    muted: false,
    busy: false,
    mode: 'idle', // idle | listening | thinking | speaking
    lang: 'hi-IN',
    rec: null,
    restartTimer: null,
    speakGuardTimer: null,
  };

  function getVoiceActiveEl() {
    return document.getElementById(voice.minimized ? 'voice-mini-pill' : 'voice-live-modal');
  }

  function applyVoicePos(el, pos) {
    if (!el || !pos || !Number.isFinite(pos.left) || !Number.isFinite(pos.top)) return;
    const rect = el.getBoundingClientRect();
    const w = rect.width || (voice.minimized ? 190 : 320);
    const h = rect.height || (voice.minimized ? 52 : 340);
    const pad = 8;
    const left = Math.max(pad, Math.min(window.innerWidth - w - pad, Math.round(pos.left)));
    const top = Math.max(pad, Math.min(window.innerHeight - h - pad, Math.round(pos.top)));
    el.style.left = `${left}px`;
    el.style.top = `${top}px`;
    el.style.right = 'auto';
    el.style.bottom = 'auto';
  }

  function restoreVoicePos(el) {
    try {
      const saved = JSON.parse(localStorage.getItem('jd_voice_pos') || 'null');
      if (saved && Number.isFinite(saved.left) && Number.isFinite(saved.top)) {
        applyVoicePos(el, saved);
      }
    } catch (_) {}
  }

  function saveVoicePos(el) {
    if (!el) return;
    const rect = el.getBoundingClientRect();
    try {
      localStorage.setItem('jd_voice_pos', JSON.stringify({ left: Math.round(rect.left), top: Math.round(rect.top) }));
    } catch (_) {}
  }

  function toggleVoiceMinimize(min) {
    const card = document.getElementById('voice-live-modal');
    const pill = document.getElementById('voice-mini-pill');
    if (!card || !pill) return;
    const prevEl = voice.minimized ? pill : card;
    const prevRect = prevEl.getBoundingClientRect();
    voice.minimized = Boolean(min);
    card.classList.toggle('hidden', voice.minimized || !voice.active);
    pill.classList.toggle('hidden', !voice.minimized || !voice.active);
    const nextEl = voice.minimized ? pill : card;
    if (voice.active) {
      if (prevRect.width > 0 && prevEl.style.left) {
        applyVoicePos(nextEl, { left: prevRect.left, top: prevRect.top });
      } else {
        restoreVoicePos(nextEl);
      }
    }
    refreshIcons();
  }

  function bindVoiceDrag(container, handle) {
    if (!container || !handle) return;
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let originLeft = 0;
    let originTop = 0;
    let moved = false;

    handle.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      if (e.target.closest('button, a, input, select')) return;
      const rect = container.getBoundingClientRect();
      dragging = true;
      moved = false;
      startX = e.clientX;
      startY = e.clientY;
      originLeft = rect.left;
      originTop = rect.top;
      container.classList.add('jd-voice-dragging');
      try { handle.setPointerCapture(e.pointerId); } catch (_) {}
    });

    handle.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 4) return;
      moved = true;
      applyVoicePos(container, { left: originLeft + dx, top: originTop + dy });
    });

    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      container.classList.remove('jd-voice-dragging');
      try { handle.releasePointerCapture(e.pointerId); } catch (_) {}
      if (moved) saveVoicePos(container);
    };
    handle.addEventListener('pointerup', endDrag);
    handle.addEventListener('pointercancel', endDrag);
  }

  function getSpeechRecCtor() {
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function pickPreferredVoice(lang) {
    if (!('speechSynthesis' in window)) return null;
    const voices = window.speechSynthesis.getVoices() || [];
    return (
      voices.find((v) => v.lang?.toLowerCase() === lang.toLowerCase())
      || voices.find((v) => v.lang?.toLowerCase().startsWith('hi'))
      || voices.find((v) => v.lang?.toLowerCase() === 'en-in')
      || voices.find((v) => v.lang?.toLowerCase().startsWith('en'))
      || null
    );
  }

  function cleanTextForSpeech(text) {
    return String(text || '')
      .replace(/https?:\/\/\S+/gi, 'link screen par hai')
      .replace(/mailto:\S+/gi, 'email link screen par hai')
      .replace(/[*_`#|>[\]()]/g, ' ')
      .replace(/[\u{1F300}-\u{1FAFF}]/gu, '')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 380);
  }

  function stopSpeaking() {
    if (voice.speakGuardTimer) {
      clearTimeout(voice.speakGuardTimer);
      voice.speakGuardTimer = null;
    }
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
  }

  function speakText(rawText, onDone) {
    if (!('speechSynthesis' in window)) {
      if (onDone) onDone();
      return;
    }
    stopSpeaking();
    const spoken = cleanTextForSpeech(rawText);
    if (!spoken) {
      if (onDone) onDone();
      return;
    }
    const utter = new SpeechSynthesisUtterance(spoken);
    utter.lang = voice.lang;
    utter.rate = 1.03;
    utter.pitch = 1.0;
    const v = pickPreferredVoice(voice.lang);
    if (v) utter.voice = v;
    let finished = false;
    const done = () => {
      if (finished) return;
      finished = true;
      if (voice.speakGuardTimer) {
        clearTimeout(voice.speakGuardTimer);
        voice.speakGuardTimer = null;
      }
      if (onDone) onDone();
    };
    utter.onend = done;
    utter.onerror = done;
    // Safety guard in case a mobile browser swallows onend
    voice.speakGuardTimer = setTimeout(done, Math.min(28000, Math.max(4500, spoken.length * 100)));
    window.speechSynthesis.speak(utter);
  }

  function setVoiceUi(mode, label, hint) {
    voice.mode = mode;
    const orb = document.getElementById('voice-orb');
    const icon = document.getElementById('voice-orb-icon');
    const labelEl = document.getElementById('voice-state-label');
    const hintEl = document.getElementById('voice-state-hint');
    const miniOrb = document.getElementById('voice-mini-orb');
    const miniIcon = document.getElementById('voice-mini-icon');
    const miniLabel = document.getElementById('voice-mini-label');
    const iconName = mode === 'listening' ? 'mic' : mode === 'thinking' ? 'loader-2' : mode === 'speaking' ? 'volume-2' : 'mic-off';
    const textLabel = label || (mode === 'listening' ? 'Sun raha hoon...' : mode === 'thinking' ? 'Kaam kar raha hoon...' : mode === 'speaking' ? 'Bol raha hoon...' : 'Paused');
    if (orb) orb.className = `jd-voice-orb jd-orb-${mode} w-20 h-20 rounded-full flex items-center justify-center text-white shadow-xl transition active:scale-95 focus:outline-none shrink-0`;
    if (icon) {
      icon.setAttribute('data-lucide', iconName);
      icon.classList.toggle('animate-spin', mode === 'thinking');
    }
    if (miniOrb) miniOrb.className = `jd-voice-orb jd-orb-${mode} w-9 h-9 rounded-full flex items-center justify-center text-white shrink-0 focus:outline-none`;
    if (miniIcon) {
      miniIcon.setAttribute('data-lucide', iconName);
      miniIcon.classList.toggle('animate-spin', mode === 'thinking');
    }
    if (miniLabel) miniLabel.textContent = textLabel;
    if (labelEl) labelEl.textContent = textLabel;
    if (hintEl) hintEl.textContent = hint || (mode === 'speaking' ? 'Rokne ke liye orb tap karo' : mode === 'listening' ? 'Hindi ya English mein command bolo' : 'Tap orb to resume');
    refreshIcons();
  }

  function stopRecognition() {
    if (voice.restartTimer) {
      clearTimeout(voice.restartTimer);
      voice.restartTimer = null;
    }
    if (voice.rec) {
      try {
        voice.rec.onend = null;
        voice.rec.onerror = null;
        voice.rec.onresult = null;
        voice.rec.stop();
      } catch (_) {}
      voice.rec = null;
    }
  }

  function scheduleListen(delayMs = 350) {
    if (!voice.active || voice.muted || voice.busy || voice.mode === 'speaking') return;
    if (voice.restartTimer) clearTimeout(voice.restartTimer);
    voice.restartTimer = setTimeout(() => startVoiceListening(), delayMs);
  }

  function speakAndContinue(text) {
    const aiCap = document.getElementById('voice-ai-caption');
    if (aiCap) aiCap.textContent = text;
    if (!voice.active) return;
    setVoiceUi('speaking', 'Bol raha hoon...', 'Stop karne ke liye orb tap karo');
    speakText(text, () => {
      voice.busy = false;
      if (voice.active && !voice.muted) {
        scheduleListen(320);
      } else if (voice.active) {
        setVoiceUi('idle', 'Mic Paused', 'Tap orb or Resume Mic');
      }
    });
  }

  function startVoiceListening() {
    if (!voice.active || voice.muted || voice.busy) return;
    const SR = getSpeechRecCtor();
    if (!SR) {
      setVoiceUi('idle', 'Voice Not Supported', 'Use Chrome/Edge browser on desktop or Android');
      toast('Is browser mein Speech Recognition available nahi hai (Chrome/Edge use karo).', 'warn');
      return;
    }
    stopRecognition();
    const rec = new SR();
    voice.rec = rec;
    rec.lang = voice.lang;
    rec.interimResults = true;
    rec.maxAlternatives = 1;
    rec.continuous = false;

    let finalText = '';
    setVoiceUi('listening', 'Sun raha hoon...', 'Bolo e.g. "Python jobs dhundo" ya "Tracker kholo"');

    rec.onresult = (ev) => {
      let interim = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) {
        const piece = ev.results[i][0]?.transcript || '';
        if (ev.results[i].isFinal) finalText += ' ' + piece;
        else interim += piece;
      }
      const display = (finalText + ' ' + interim).trim();
      const cap = document.getElementById('voice-user-caption');
      if (cap && display) {
        cap.textContent = display;
        cap.classList.remove('jd-muted');
      }
    };

    rec.onerror = (ev) => {
      const err = ev?.error || '';
      if (err === 'not-allowed' || err === 'service-not-allowed') {
        voice.muted = true;
        setVoiceUi('idle', 'Mic Blocked', 'Browser lock icon se Microphone Allow karo');
        toast('Mic permission blocked hai — address bar se Allow karo.', 'error');
        return;
      }
      if (err === 'no-speech' || err === 'aborted') {
        scheduleListen(500);
        return;
      }
      scheduleListen(700);
    };

    rec.onend = () => {
      if (voice.rec === rec) voice.rec = null;
      const spoken = finalText.trim();
      if (spoken && voice.active && !voice.busy) {
        handleVoiceCommand(spoken);
      } else if (voice.active && !voice.muted && !voice.busy && voice.mode !== 'speaking') {
        scheduleListen(450);
      }
    };

    try {
      rec.start();
    } catch (_) {
      scheduleListen(700);
    }
  }

  function extractVoiceSearchQuery(lower) {
    const cleaned = lower
      .replace(/\b(search|find|dhundo|dhund|dhundh|dikhao|batao|jobs?|openings?|vacancy|vacancies|fetch|karo|ke|liye|mere|mujhe|please|pls|chahiye|koi|acchi|nayi|latest|new|live|on|for|in|me|mein|par|pe)\b/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    return cleaned || (document.getElementById('search-query')?.value || 'python data science');
  }

  async function handleVoiceCommand(rawText) {
    const text = String(rawText || '').trim();
    if (!text) return;
    const lower = text.toLowerCase();
    voice.busy = true;
    stopRecognition();
    stopSpeaking();

    const userCap = document.getElementById('voice-user-caption');
    if (userCap) {
      userCap.textContent = text;
      userCap.classList.remove('jd-muted');
    }
    setVoiceUi('thinking', 'Command chala raha hoon...', text.slice(0, 60));

    // 1. Stop / close voice mode
    if (/^(stop|exit|bye|band karo|band kar|call kaato|chup|close voice|voice band|stop listening)\b|\b(band karo|call kaato|goodbye)\b/.test(lower)) {
      const byeMsg = 'Theek hai, live voice mode band kar raha hoon. Jab zaroorat ho mic button daba dena!';
      const aiCap = document.getElementById('voice-ai-caption');
      if (aiCap) aiCap.textContent = byeMsg;
      setVoiceUi('speaking', 'Bye!', '');
      speakText(byeMsg, () => stopLiveVoice());
      return;
    }

    // 2. Theme commands
    if (/\b(dark mode|night mode|dark theme|black mode)\b/.test(lower)) {
      document.documentElement.classList.add('dark');
      localStorage.setItem('jd_theme', 'dark');
      refreshIcons();
      speakAndContinue('Dark mode on kar diya hai.');
      return;
    }
    if (/\b(light mode|day mode|white mode|light theme)\b/.test(lower)) {
      document.documentElement.classList.remove('dark');
      localStorage.setItem('jd_theme', 'light');
      refreshIcons();
      speakAndContinue('Light mode on kar diya hai.');
      return;
    }

    // 3. Export CSV / Sync / Add Job modal
    if (/\b(export csv|download csv|csv download)\b/.test(lower)) {
      window.location.href = '/api/jobs/export/';
      speakAndContinue('Job tracker ki CSV file download ho rahi hai.');
      return;
    }
    if (/\b(sync n8n|sync karo|n8n sync|tracker sync)\b/.test(lower)) {
      await loadTracker(true);
      speakAndContinue(`Tracker sync ho gaya! Total ${state.counts.total || 0} jobs hain.`);
      return;
    }
    if (/\b(paste jd|add job|naya job|job add)\b/.test(lower)) {
      openAddModal();
      speakAndContinue('Add Job window khol di hai. Post paste kar do!');
      return;
    }

    // 4. Filter / Sort Discover Jobs
    if (/\b(only phone|phone wale|whatsapp wale|number wale jobs)\b/.test(lower)) {
      switchTab('discover');
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'phone';
      renderDiscovered();
      const cnt = state.discovered.filter((j) => Boolean(j.apply_phone)).length;
      speakAndContinue(cnt ? `Phone number wali ${cnt} jobs filter kar di hain.` : 'Is search mein phone number wali job nahi mili. Niche LinkedIn plus 91 launcher se posts khol sakte ho.');
      return;
    }
    if (/\b(only email|email wale|mail wale jobs)\b/.test(lower)) {
      switchTab('discover');
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'email';
      renderDiscovered();
      const cnt = state.discovered.filter((j) => Boolean(j.apply_email)).length;
      speakAndContinue(`Email wali ${cnt} jobs filter kar di hain.`);
      return;
    }
    if (/\b(all contacts|filter hatao|saari jobs dikhao|reset filter|all 4|saare platforms|saari platforms)\b/.test(lower)) {
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'all';
      setSelectedPlatforms([...CORE_PLATFORMS]);
      speakAndContinue(`Chaar main platforms — LinkedIn, Indeed, Naukri aur Glassdoor — sab select kar diye hain (${state.lastRenderedJobs.length} jobs).`);
      return;
    }
    const voicePlatformMatch = lower.match(/\b(linkedin|indeed|naukri|glassdoor)\b/);
    if (voicePlatformMatch && !/\b(post|whatsapp|paste)\b/.test(lower)) {
      const pKey = voicePlatformMatch[1];
      switchTab('discover');
      setSelectedPlatforms([pKey], { scroll: true });
      const cnt = getPlatformCount(pKey);
      const label = pKey[0].toUpperCase() + pKey.slice(1);
      speakAndContinue(cnt
        ? `Sirf ${label} select kar diya hai. ${cnt} jobs dikh rahi hain.`
        : `Abhi ${label} par koi saved ya live job nahi mili. Live auto-fetch ke liye SerpApi ya JSearch key add karo.`);
      return;
    }
    if (/\b(newest|latest jobs|nayi jobs|new jobs)\b/.test(lower) && !/\b(dhundo|search|find)\b/.test(lower)) {
      switchTab('discover');
      const s = document.getElementById('sort-jobs');
      if (s) s.value = 'newest';
      renderDiscovered();
      speakAndContinue('Jobs ko sabse nayi date ke hisaab se sort kar diya hai.');
      return;
    }

    // 5. Navigation commands (unless explicitly asking assistant to draft/message)
    if (/\b(whatsapp queue|whatsapp tab|whatsapp dikhao|whatsapp page|whatsapp kholo)\b/.test(lower)) {
      switchTab('whatsapp');
      await loadWhatsAppQueue();
      const ready = state.waQueue.ready?.length || 0;
      const skipped = state.waQueue.skipped?.length || 0;
      speakAndContinue(`WhatsApp Queue khol di hai. ${ready} ready hain aur ${skipped} skipped kyunki number nahi tha.`);
      return;
    }
    if (/\b(tracker|saved jobs|applied jobs|follow ?up|tracker kholo|list dikhao)\b/.test(lower) && !/\b(whatsapp|apply karo|email)\b/.test(lower)) {
      switchTab('tracker');
      await loadTracker(false);
      speakAndContinue(`Job Tracker khol diya hai. Total ${state.counts.total || 0} jobs hain, ${state.counts.applied || 0} applied aur ${state.counts.withPhone || 0} mein phone number hai.`);
      return;
    }
    if (/\b(profile kholo|profile page|settings kholo|profile dikhao)\b/.test(lower)) {
      switchTab('profile');
      speakAndContinue('Profile aur Integrations page khol diya hai.');
      return;
    }
    if (/\b(discover kholo|home page|jobs page|discover page)\b/.test(lower)) {
      switchTab('discover');
      speakAndContinue('Discover Jobs page khol diya hai.');
      return;
    }
    if (/\b(chat kholo|assistant page|full chat)\b/.test(lower)) {
      switchTab('assistant');
      speakAndContinue('Full AI Assistant chat khol diya hai.');
      return;
    }

    // 6. Live multi-platform job search command
    if (/\b(dhundo|dhundh|search|find|fetch)\b/.test(lower) && /\b(job|jobs|opening|openings|python|data|ml|ai|react|django|developer|analyst|engineer|intern|fresher|remote)\b/.test(lower)) {
      const q = extractVoiceSearchQuery(lower);
      switchTab('discover');
      const inp = document.getElementById('search-query');
      if (inp) inp.value = q;
      const fresher = document.getElementById('search-fresher');
      if (fresher && /\b(fresher|intern|entry)\b/.test(lower)) fresher.checked = true;
      await searchJobs();
      const top = state.discovered[0];
      const msg = top
        ? `${q} ke liye ${state.discovered.length} live jobs mil gayi! Top match hai ${top.title} at ${top.company}.`
        : `${q} ke liye koi live API job nahi mili. Niche platform launchers se try karo.`;
      speakAndContinue(msg);
      return;
    }

    // 7. Everything else goes straight to the live connected n8n ai Career assistant!
    const reply = await sendAssistantMessage(text, { skipTts: true });
    speakAndContinue(reply || 'Done! Screen par reply dekh lo.');
  }

  function startLiveVoice() {
    voice.active = true;
    voice.minimized = false;
    voice.muted = false;
    voice.busy = false;
    const muteBtn = document.getElementById('btn-voice-mute');
    if (muteBtn) muteBtn.innerHTML = '<i data-lucide="mic-off" class="w-3.5 h-3.5"></i><span>Pause Mic</span>';
    const card = document.getElementById('voice-live-modal');
    const pill = document.getElementById('voice-mini-pill');
    pill?.classList.add('hidden');
    card?.classList.remove('hidden');
    if (card) restoreVoicePos(card);
    updateFabVisibility(false);
    refreshIcons();
    startVoiceListening();
  }

  function stopLiveVoice() {
    voice.active = false;
    voice.minimized = false;
    voice.busy = false;
    stopRecognition();
    stopSpeaking();
    document.getElementById('voice-live-modal')?.classList.add('hidden');
    document.getElementById('voice-mini-pill')?.classList.add('hidden');
    setVoiceUi('idle', 'Ready', '');
    updateFabVisibility(!document.getElementById('assistant-drawer').classList.contains('translate-x-full'));
  }

  function initVoiceMic() {
    const SR = getSpeechRecCtor();
    const bindSingleShot = (btnId, targetInputId) => {
      const btn = document.getElementById(btnId);
      if (!btn) return;
      btn.addEventListener('click', () => {
        if (!SR) return toast('Browser voice recognition not supported (use Chrome/Edge).', 'warn');
        const rec = new SR();
        rec.lang = voice.lang;
        rec.interimResults = false;
        btn.classList.add('border-rose-500', 'text-rose-500');
        toast('Listening... speak in Hindi or English', 'info');
        rec.onresult = (ev) => {
          const text = ev.results?.[0]?.[0]?.transcript || '';
          const inp = document.getElementById(targetInputId);
          if (inp) inp.value = text;
          if (text) sendAssistantMessage(text);
        };
        rec.onerror = () => toast('Could not capture audio.', 'warn');
        rec.onend = () => btn.classList.remove('border-rose-500', 'text-rose-500');
        rec.start();
      });
    };
    bindSingleShot('btn-voice-mic', 'assistant-input');
    bindSingleShot('btn-drawer-mic', 'drawer-input');

    // Draggable Corner Widget & Minimized Orb Pill
    bindVoiceDrag(document.getElementById('voice-live-modal'), document.getElementById('voice-drag-handle'));
    bindVoiceDrag(document.getElementById('voice-mini-pill'), document.getElementById('voice-mini-pill'));
    window.addEventListener('resize', () => {
      if (!voice.active) return;
      const activeEl = getVoiceActiveEl();
      if (activeEl && activeEl.style.left) {
        const r = activeEl.getBoundingClientRect();
        applyVoicePos(activeEl, { left: r.left, top: r.top });
      }
    });

    // Live Talking Mode launchers & controls
    ['btn-fab-voice', 'btn-live-talk-tab', 'btn-live-talk-drawer'].forEach((id) => {
      document.getElementById(id)?.addEventListener('click', () => startLiveVoice());
    });
    document.getElementById('btn-voice-stop')?.addEventListener('click', stopLiveVoice);
    document.getElementById('btn-voice-close')?.addEventListener('click', stopLiveVoice);
    document.getElementById('btn-voice-mini-close')?.addEventListener('click', stopLiveVoice);
    document.getElementById('btn-voice-min')?.addEventListener('click', () => toggleVoiceMinimize(true));
    document.getElementById('btn-voice-expand')?.addEventListener('click', () => toggleVoiceMinimize(false));
    document.getElementById('voice-mini-orb')?.addEventListener('click', () => toggleVoiceMinimize(false));
    document.getElementById('btn-voice-lang')?.addEventListener('click', (e) => {
      voice.lang = voice.lang === 'hi-IN' ? 'en-IN' : 'hi-IN';
      e.currentTarget.textContent = voice.lang === 'hi-IN' ? 'HI / EN' : 'EN (IN)';
      toast(`Voice language: ${voice.lang}`, 'info');
      if (voice.active && voice.mode === 'listening') startVoiceListening();
    });
    document.getElementById('btn-voice-mute')?.addEventListener('click', (e) => {
      voice.muted = !voice.muted;
      if (voice.muted) {
        stopRecognition();
        stopSpeaking();
        e.currentTarget.innerHTML = '<i data-lucide="mic" class="w-3.5 h-3.5"></i><span>Resume Mic</span>';
        setVoiceUi('idle', 'Mic Paused', 'Tap Resume Mic or orb to talk');
      } else {
        e.currentTarget.innerHTML = '<i data-lucide="mic-off" class="w-3.5 h-3.5"></i><span>Pause Mic</span>';
        voice.busy = false;
        startVoiceListening();
      }
      refreshIcons();
    });
    document.getElementById('voice-orb')?.addEventListener('click', () => {
      if (voice.mode === 'speaking') {
        stopSpeaking();
        voice.busy = false;
        voice.muted = false;
        startVoiceListening();
      } else if (voice.mode === 'listening') {
        stopRecognition();
        voice.muted = true;
        setVoiceUi('idle', 'Mic Paused', 'Tap orb to speak again');
      } else if (!voice.busy) {
        voice.muted = false;
        startVoiceListening();
      }
    });
    document.querySelectorAll('.voice-cmd-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        if (!voice.active) startLiveVoice();
        handleVoiceCommand(chip.dataset.voiceCmd || chip.textContent);
      });
    });
  }

  // --- Apply Modal ---
  function openApplyModal(job, customSubject, customBody) {
    state.currentApplyJob = job;
    const draft = buildDraft(job);
    const to = job.apply_email || '';
    const subject = customSubject || draft.subject;
    const body = customBody || draft.emailBody;
    document.getElementById('apply-modal-title').textContent = `${job.title} — ${job.company}`;
    document.getElementById('apply-modal-meta').textContent = `${job.job_location || ''} · ${job.source || ''}`;
    document.getElementById('apply-to').value = to;
    document.getElementById('apply-subject').value = subject;
    document.getElementById('apply-body').value = body;

    const existing = state.tracked.find((x) => x.dedupe_key === job.dedupe_key);
    const warns = [];
    if (existing?.status === 'applied') warns.push('<div class="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800 text-xs font-semibold text-amber-800 dark:text-amber-300">⚠️ Duplicate Warning: You already applied to this job in your tracker.</div>');
    if (job.scamFlags?.length) warns.push(`<div class="p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-xs font-semibold text-rose-700 dark:text-rose-300">🚨 Scam Warning: ${esc(job.scamFlags.join(', '))} — Do NOT pay fees or share OTP!</div>`);
    document.getElementById('apply-modal-warnings').innerHTML = warns.join('');

    const refreshLinks = () => {
      const t = document.getElementById('apply-to').value.trim();
      const s = document.getElementById('apply-subject').value;
      const b = document.getElementById('apply-body').value;
      const mailto = `mailto:${encodeURIComponent(t)}?subject=${encodeURIComponent(s)}&body=${encodeURIComponent(b)}`;
      document.getElementById('btn-open-mailto').href = mailto;
    };
    refreshLinks();
    document.getElementById('apply-to').oninput = refreshLinks;
    document.getElementById('apply-subject').oninput = refreshLinks;
    document.getElementById('apply-body').oninput = refreshLinks;

    const waBtn = document.getElementById('btn-apply-wa');
    if (job.apply_phone && !job.scamFlags?.length) {
      waBtn.href = buildWaUrl(job.apply_phone, draft.waBody);
      waBtn.classList.remove('hidden');
    } else {
      waBtn.classList.add('hidden');
    }
    const offBtn = document.getElementById('btn-apply-official');
    if (safeUrl(job.apply_url)) {
      offBtn.href = safeUrl(job.apply_url);
      offBtn.classList.remove('hidden');
    } else {
      offBtn.classList.add('hidden');
    }
    document.getElementById('apply-modal').classList.remove('hidden');
    refreshIcons();
  }

  async function sendGmailConfirmed() {
    const to = document.getElementById('apply-to').value.trim();
    const subject = document.getElementById('apply-subject').value.trim();
    const body = document.getElementById('apply-body').value.trim();
    if (!to || !to.includes('@')) return toast('Please enter a valid recruiter email address.', 'warn');
    try {
      const res = await api('/api/apply/email/', {
        method: 'POST',
        body: JSON.stringify({ to, subject, body, confirmed: true, job: state.currentApplyJob || {} }),
      });
      if (res.sent) {
        toast(res.message, 'success');
        document.getElementById('apply-modal').classList.add('hidden');
        await loadTracker(false);
      } else if (res.pendingApproval) {
        toast(res.message, 'success');
        document.getElementById('apply-modal').classList.add('hidden');
      } else if (res.cancelled) {
        toast(res.message, 'info');
      } else {
        toast(res.message, 'warn');
        window.open(res.mailtoUrl, '_blank');
      }
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  // --- Add / Parse JD Modal ---
  function openAddModal(prefill = null) {
    document.getElementById('parse-alerts').innerHTML = '';
    document.getElementById('paste-jd-text').value = '';
    document.getElementById('add-dedupe').value = prefill?.dedupe_key || '';
    document.getElementById('add-title').value = prefill?.title || '';
    document.getElementById('add-company').value = prefill?.company || '';
    document.getElementById('add-location').value = prefill?.job_location || '';
    document.getElementById('add-source').value = prefill?.source || 'User Paste';
    document.getElementById('add-phone').value = prefill?.apply_phone || '';
    document.getElementById('add-email').value = prefill?.apply_email || '';
    document.getElementById('add-url').value = prefill?.apply_url || '';
    document.getElementById('add-status').value = prefill?.status || 'saved';
    document.getElementById('add-score').value = prefill?.score ?? 7;
    document.getElementById('add-reason').value = prefill?.reason || '';
    document.getElementById('add-modal').classList.remove('hidden');
    refreshIcons();
  }

  async function parseJdText() {
    const text = document.getElementById('paste-jd-text').value.trim();
    if (!text) return toast('Paste a job post first!', 'warn');
    try {
      const data = await api('/api/jobs/parse/', { method: 'POST', body: JSON.stringify({ text }) });
      const p = data.parsed;
      document.getElementById('add-dedupe').value = p.dedupe_key || '';
      document.getElementById('add-title').value = p.title || '';
      document.getElementById('add-company').value = p.company || '';
      document.getElementById('add-location').value = p.job_location || '';
      document.getElementById('add-source').value = p.source || 'User Paste';
      document.getElementById('add-phone').value = p.apply_phone || '';
      document.getElementById('add-email').value = p.apply_email || '';
      document.getElementById('add-url').value = p.apply_url || '';
      document.getElementById('add-score').value = p.score ?? 7;
      document.getElementById('add-reason').value = p.matchedSkills?.length ? `Matched: ${p.matchedSkills.join(', ')}` : '';
      const alertEl = document.getElementById('parse-alerts');
      if (p.scamFlags?.length) {
        alertEl.innerHTML = `<span class="text-rose-600 font-bold">⚠️ Scam warning: ${esc(p.scamFlags.join(', '))}</span>`;
      } else {
        const extras = [];
        if (p.apply_phone) extras.push(`📱 ${p.apply_phone}`);
        if (p.apply_email) extras.push(`✉️ ${p.apply_email}`);
        alertEl.innerHTML = `<span class="text-emerald-600 font-semibold">Extracted! ${esc(extras.join(' · ') || 'Review fields below')}</span>`;
      }
      toast('Job post parsed!', 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  async function submitAddJob(e) {
    e.preventDefault();
    const job = {
      dedupe_key: document.getElementById('add-dedupe').value || undefined,
      title: document.getElementById('add-title').value.trim(),
      company: document.getElementById('add-company').value.trim(),
      job_location: document.getElementById('add-location').value.trim(),
      source: document.getElementById('add-source').value.trim(),
      apply_phone: document.getElementById('add-phone').value.trim(),
      apply_email: document.getElementById('add-email').value.trim(),
      apply_url: document.getElementById('add-url').value.trim(),
      status: document.getElementById('add-status').value,
      score: Number(document.getElementById('add-score').value || 0),
      reason: document.getElementById('add-reason').value.trim(),
    };
    await saveJob(job, job.status);
    document.getElementById('add-modal').classList.add('hidden');
    if (state.activeTab === 'whatsapp') await loadWhatsAppQueue();
  }

  // --- Wire Events ---
  function bindEvents() {
    document.querySelectorAll('[data-tab]').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    document.getElementById('search-form').addEventListener('submit', searchJobs);
    document.querySelectorAll('.preset-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.getElementById('search-query').value = btn.dataset.preset;
        searchJobs();
      });
    });
    document.getElementById('btn-select-all-platforms')?.addEventListener('click', () => {
      setSelectedPlatforms([...CORE_PLATFORMS]);
    });
    document.getElementById('filter-contact').addEventListener('change', renderDiscovered);
    document.getElementById('filter-source')?.addEventListener('change', renderDiscovered);
    document.getElementById('sort-jobs').addEventListener('change', renderDiscovered);
    document.getElementById('btn-ask-best-job').addEventListener('click', () => {
      openDrawer();
      sendAssistantMessage('Best job apply karo mere behalf pe');
    });

    document.getElementById('tracker-search').addEventListener('input', renderTracker);
    document.getElementById('tracker-status-filter').addEventListener('change', renderTracker);
    document.getElementById('btn-sync-n8n').addEventListener('click', () => loadTracker(true));

    document.getElementById('btn-wa-add-job').addEventListener('click', () => openAddModal());
    document.getElementById('btn-wa-launch-next').addEventListener('click', () => {
      const next = (state.waQueue.ready || []).find((x) => !x.whatsappSent && x.waUrl && !(x.scamFlags?.length));
      if (!next) return toast('No pending safe WhatsApp jobs with a phone number!', 'warn');
      window.open(next.waUrl, '_blank', 'noopener,noreferrer');
      toast(`Opened WhatsApp for ${next.company} (${next.displayPhone})`, 'success');
    });

    document.getElementById('profile-form').addEventListener('submit', saveProfile);

    document.getElementById('btn-open-add-sidebar').addEventListener('click', () => openAddModal());
    document.getElementById('btn-open-add-top').addEventListener('click', () => openAddModal());
    document.getElementById('btn-open-add-tracker').addEventListener('click', () => openAddModal());
    document.getElementById('btn-close-add').addEventListener('click', () => document.getElementById('add-modal').classList.add('hidden'));
    document.getElementById('btn-cancel-add').addEventListener('click', () => document.getElementById('add-modal').classList.add('hidden'));
    document.getElementById('btn-parse-jd').addEventListener('click', parseJdText);
    document.getElementById('add-job-form').addEventListener('submit', submitAddJob);

    document.getElementById('btn-close-apply').addEventListener('click', () => document.getElementById('apply-modal').classList.add('hidden'));
    document.getElementById('btn-send-gmail').addEventListener('click', sendGmailConfirmed);
    document.getElementById('btn-copy-draft').addEventListener('click', async () => {
      const txt = `To: ${document.getElementById('apply-to').value}\nSubject: ${document.getElementById('apply-subject').value}\n\n${document.getElementById('apply-body').value}`;
      await navigator.clipboard.writeText(txt);
      toast('Email draft copied!', 'success');
    });

    document.getElementById('btn-toggle-drawer').addEventListener('click', openDrawer);
    document.getElementById('btn-fab-assistant')?.addEventListener('click', openDrawer);
    document.getElementById('btn-close-drawer').addEventListener('click', closeDrawer);
    document.getElementById('assistant-drawer-backdrop').addEventListener('click', closeDrawer);
    document.getElementById('btn-expand-assistant').addEventListener('click', () => switchTab('assistant'));

    document.getElementById('assistant-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const inp = document.getElementById('assistant-input');
      const val = inp.value.trim();
      if (!val) return;
      inp.value = '';
      sendAssistantMessage(val);
    });
    document.getElementById('drawer-form').addEventListener('submit', (e) => {
      e.preventDefault();
      const inp = document.getElementById('drawer-input');
      const val = inp.value.trim();
      if (!val) return;
      inp.value = '';
      sendAssistantMessage(val);
    });
    document.querySelectorAll('.quick-prompt').forEach((btn) => {
      btn.addEventListener('click', () => sendAssistantMessage(btn.dataset.prompt));
    });
    document.getElementById('btn-clear-chat').addEventListener('click', async () => {
      await api(`/api/assistant/chat/?sessionId=${encodeURIComponent(state.sessionId)}`, { method: 'DELETE' });
      state.messages = [];
      await loadChatHistory();
      toast('Chat cleared.', 'info');
    });
    document.getElementById('btn-tts-toggle').addEventListener('click', (e) => {
      state.ttsEnabled = !state.ttsEnabled;
      e.currentTarget.innerHTML = `<i data-lucide="${state.ttsEnabled ? 'volume-2' : 'volume-x'}" class="w-3.5 h-3.5"></i><span class="hidden sm:inline">${state.ttsEnabled ? 'TTS On' : 'TTS Off'}</span>`;
      refreshIcons();
    });
    initVoiceMic();
  }

  // --- Boot ---
  async function boot() {
    initTheme();
    bindEvents();
    refreshIcons();
    await Promise.all([loadStatus(), loadProfile(), loadTracker(false)]);
    await Promise.all([loadChatHistory(), loadWhatsAppQueue(), searchJobs()]);
  }

  boot();
})();
