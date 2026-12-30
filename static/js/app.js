/* global lucide */
(() => {
  const CORE_PLATFORMS = [
    'linkedin', 'indeed', 'naukri', 'glassdoor',
    'internshala', 'wellfound', 'cutshort', 'instahyre',
    'foundit', 'gmail', 'remotive', 'remoteok', 'jobicy',
    'arbeitnow', 'himalayas', 'greenhouse', 'lever', 'ashby',
  ];
  const TOP4_PLATFORMS = ['linkedin', 'indeed', 'naukri', 'glassdoor'];

  function loadSavedPlatformSelection() {
    try {
      const parsed = JSON.parse(localStorage.getItem('jd_selected_platforms_v2') || 'null');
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
    lastAssistantJobs: [],
    pendingEmailDraft: null,
    lastQuery: '',
    liveKeysConfigured: false,
    cached: false,
    cachedAgeMinutes: 0,
    trackerView: 'list',
    auth: { authenticated: false, isOwner: false, username: '', email: '', googleOAuthConfigured: false },
    emailAccount: { connected: false, provider: '', email: '', canReadJobs: false, canSendEmail: false, lastSyncedAt: null, lastSyncCount: 0, lastError: '' },
    deepMode: false,
    pendingAuthAction: null,
    currentMatchJob: null,
    currentMatchSubject: '',
    selectedPlatforms: loadSavedPlatformSelection(),
    launchers: [],
    sources: [],
    tracked: [],
    counts: {},
    today: '',
    waQueue: { ready: [], skipped: [] },
    messages: [],
    sessionId: 'guest-init-' + Math.random().toString(36).slice(2, 10),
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
    if (!res.ok) {
      const err = new Error(data.error || data.message || `HTTP ${res.status}`);
      err.authRequired = Boolean(data.authRequired || res.status === 401);
      err.extra = data;
      throw err;
    }
    return data;
  }

  let authMode = 'login';
  let startAuthMode = 'login';

  function setFormError(boxId, message, actionBtn = null) {
    const box = document.getElementById(boxId);
    if (!box) return;
    if (!message) {
      box.classList.add('hidden');
      box.innerHTML = '';
      return;
    }
    box.innerHTML = `<div>${esc(message)}</div>`;
    if (actionBtn) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'underline font-bold text-indigo-300 hover:text-white transition text-[11px]';
      btn.textContent = actionBtn.label;
      btn.addEventListener('click', actionBtn.onClick);
      box.appendChild(btn);
    }
    box.classList.remove('hidden');
  }

  async function runEmailExistsCheck(email, msgId, onSwitchToLogin) {
    const msgEl = document.getElementById(msgId);
    if (!msgEl) return false;
    const val = (email || '').trim().toLowerCase();
    if (!val || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(val)) {
      msgEl.classList.add('hidden');
      msgEl.innerHTML = '';
      return false;
    }
    try {
      const res = await api(`/api/auth/check-exists/?email=${encodeURIComponent(val)}`);
      if (res.emailExists || res.exists) {
        msgEl.className = 'text-[11px] font-semibold mt-1 text-amber-400 flex flex-wrap items-center gap-2';
        msgEl.innerHTML = '<span>⚠️ Yeh email pehle se registered hai!</span>';
        const swBtn = document.createElement('button');
        swBtn.type = 'button';
        swBtn.className = 'underline text-indigo-300 hover:text-white font-bold';
        swBtn.textContent = 'Sign In karein ->';
        swBtn.addEventListener('click', () => onSwitchToLogin(val));
        msgEl.appendChild(swBtn);
        return true;
      }
      msgEl.className = 'text-[11px] font-semibold mt-1 text-emerald-400';
      msgEl.textContent = '✓ Naya email — ready to register!';
      return false;
    } catch (_) {
      return false;
    }
  }

  function setAuthModalMode(mode) {
    authMode = mode === 'signup' ? 'signup' : 'login';
    const isSignup = authMode === 'signup';
    const lBtn = document.getElementById('auth-mode-login');
    const sBtn = document.getElementById('auth-mode-signup');
    if (lBtn) lBtn.classList.toggle('active', !isSignup);
    if (sBtn) sBtn.classList.toggle('active', isSignup);
    document.getElementById('auth-email-wrap')?.classList.toggle('hidden', !isSignup);
    document.getElementById('auth-signup-extra')?.classList.toggle('hidden', !isSignup);
    document.getElementById('auth-username-wrap')?.classList.toggle('hidden', isSignup);
    ['auth-fullname', 'auth-email', 'auth-role', 'auth-location', 'auth-skills'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.required = isSignup;
    });
    const unameEl = document.getElementById('auth-username');
    if (unameEl) unameEl.required = !isSignup;
    setFormError('auth-modal-error', '');
    const subBtn = document.getElementById('btn-auth-submit');
    if (subBtn) subBtn.textContent = isSignup ? 'Create Account & Continue' : 'Sign In';
  }

  function setStartAuthMode(mode) {
    startAuthMode = mode === 'signup' ? 'signup' : 'login';
    const isSignup = startAuthMode === 'signup';
    const lBtn = document.getElementById('start-mode-login');
    const sBtn = document.getElementById('start-mode-signup');
    if (lBtn) lBtn.classList.toggle('active', !isSignup);
    if (sBtn) sBtn.classList.toggle('active', isSignup);
    document.getElementById('start-signup-fields')?.classList.toggle('hidden', !isSignup);
    document.getElementById('start-username-wrap')?.classList.toggle('hidden', isSignup);
    ['start-fullname', 'start-email', 'start-role', 'start-location', 'start-skills'].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.required = isSignup;
    });
    const unameEl = document.getElementById('start-username');
    if (unameEl) unameEl.required = !isSignup;
    setFormError('start-auth-error', '');
    const hd = document.getElementById('start-heading');
    const subHd = document.getElementById('start-subheading');
    if (hd) hd.textContent = isSignup ? 'Create Free Account ✨' : 'Welcome Back 👋';
    if (subHd) {
      subHd.textContent = isSignup
        ? 'Sabhi * required fields bharo — personalized Deep Search & Gmail sync turant ready.'
        : 'Apne private account mein Sign In karo ya Free Register se start karo.';
    }
    const sub = document.getElementById('btn-start-submit');
    if (sub) {
      sub.innerHTML = isSignup
        ? '<i data-lucide="user-plus" class="w-4 h-4"></i> <span>Create Private Account &amp; Start</span>'
        : '<i data-lucide="log-in" class="w-4 h-4"></i> <span>Sign In &amp; Unlock Deep Search</span>';
    }
    refreshIcons();
  }

  function openStartAuthScreen(mode = 'login') {
    setStartAuthMode(mode);
    document.getElementById('start-google-wrap')?.classList.toggle('hidden', !state.auth.googleOAuthConfigured);
    document.getElementById('start-auth-screen')?.classList.remove('hidden');
    refreshIcons();
  }

  function closeStartAuthScreen() {
    document.getElementById('start-auth-screen')?.classList.add('hidden');
  }

  function openAuthModal(mode = 'login', reason = '') {
    setAuthModalMode(mode);
    const banner = document.getElementById('auth-reason-banner');
    if (banner) {
      banner.textContent = reason || '';
      banner.classList.toggle('hidden', !reason);
    }
    document.getElementById('auth-google-modal-wrap')?.classList.toggle('hidden', state.auth.authenticated || !state.auth.googleOAuthConfigured);
    document.getElementById('auth-modal')?.classList.remove('hidden');
    refreshIcons();
  }

  function requireAuth(reason, actionFn = null) {
    if (state.auth.authenticated) return true;
    state.pendingAuthAction = typeof actionFn === 'function' ? actionFn : null;
    openAuthModal('login', reason || 'Is feature ke liye pehle Login ya Free Register karein.');
    return false;
  }

  function ensureUserChatSession(forceNew = false) {
    if (!state.auth.authenticated || !state.auth.username) {
      if (forceNew || !String(state.sessionId || '').startsWith('guest-')) {
        state.sessionId = 'guest-' + Math.random().toString(36).slice(2, 10);
      }
      return state.sessionId;
    }
    const key = `jd_chat_session_${state.auth.username.toLowerCase()}`;
    let sid = forceNew ? '' : (localStorage.getItem(key) || '');
    if (!sid) {
      const slug = state.auth.username.toLowerCase().replace(/[^a-z0-9]+/g, '').slice(0, 14) || 'user';
      sid = `jd-${slug}-${Date.now().toString(36).slice(-4)}${Math.random().toString(36).slice(2, 6)}`;
      localStorage.setItem(key, sid);
    }
    state.sessionId = sid;
    return sid;
  }

  async function startNewChat() {
    ensureUserChatSession(true);
    state.messages = [];
    await loadChatHistory();
    toast('Nayi AI chat start ho gayi!', 'info');
  }

  async function onAuthSuccess(toastMsg, isNewAccount = false) {
    document.getElementById('start-auth-screen')?.classList.add('hidden');
    document.getElementById('auth-modal')?.classList.add('hidden');
    toast(toastMsg, 'success');
    await Promise.all([loadStatus(), refreshAuthStatus(), loadProfile(), loadTracker(false), loadWhatsAppQueue()]);
    ensureUserChatSession(Boolean(isNewAccount));
    await loadChatHistory();
    const qEl = document.getElementById('search-query');
    if (qEl && !qEl.value.trim() && state.profile?.targetRole) {
      qEl.value = state.profile.targetRole;
    }
    const fn = state.pendingAuthAction;
    state.pendingAuthAction = null;
    if (fn) {
      try { await fn(); } catch (_) {}
    } else {
      await searchJobs(null, false, { deep: true });
    }
  }

  function refreshIcons() {
    if (window.lucide) lucide.createIcons();
  }

  // --- Theme & Curated Palettes ---
  function applyPalette(palette) {
    const allowed = ['indigo', 'ocean', 'rose', 'gold'];
    const picked = allowed.includes(palette) ? palette : 'indigo';
    document.documentElement.setAttribute('data-palette', picked);
    localStorage.setItem('jd_palette', picked);
    document.querySelectorAll('[data-set-palette]').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.setPalette === picked);
    });
  }

  function initTheme() {
    const saved = localStorage.getItem('jd_theme');
    if (saved !== 'light') document.documentElement.classList.add('dark');
    applyPalette(localStorage.getItem('jd_palette') || 'indigo');
    const toggle = () => {
      const dark = document.documentElement.classList.toggle('dark');
      localStorage.setItem('jd_theme', dark ? 'dark' : 'light');
      refreshIcons();
    };
    document.getElementById('btn-theme-toggle')?.addEventListener('click', toggle);
    document.getElementById('btn-theme-toggle-mobile')?.addEventListener('click', toggle);
    document.getElementById('btn-start-theme-toggle')?.addEventListener('click', toggle);
    document.querySelectorAll('[data-set-palette]').forEach((btn) => {
      btn.addEventListener('click', () => applyPalette(btn.dataset.setPalette));
    });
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
    state.auth.isOwner = Boolean(data.isOwner);
    state.auth.googleOAuthConfigured = Boolean(data.googleOAuthConfigured);
    if (data.emailAccount) state.emailAccount = data.emailAccount;
    const badge = document.getElementById('assistant-mode-badge');
    if (badge) {
      badge.textContent = data.n8nConfigured
        ? 'Live AI Career Assistant (GPT + Web Search + job_hunt_log)'
        : 'AI Career Assistant Ready · Search, Apply & WhatsApp';
    }
    renderIntegrations();
    renderUserGmailPanel();
  }

  function renderUserGmailPanel() {
    const el = document.getElementById('user-gmail-panel');
    if (!el) return;
    if (!state.auth.authenticated) {
      el.innerHTML = `
        <div class="p-3 rounded-xl jd-surface-2 border space-y-2.5" style="border-color: var(--jd-border)">
          <p class="jd-muted">Login ya Free Register karne ke baad aap apna personal Gmail connect kar sakte hain — aapke LinkedIn/Naukri/Indeed alerts automatically yahan aayenge aur 1-click mail aapki Gmail se jayegi.</p>
          <button type="button" id="btn-gmail-panel-login" class="jd-btn-primary px-3 py-2 rounded-lg text-xs inline-flex items-center gap-1.5">
            <i data-lucide="log-in" class="w-3.5 h-3.5"></i> Login / Free Register
          </button>
        </div>
      `;
      document.getElementById('btn-gmail-panel-login')?.addEventListener('click', () => openAuthModal('login', 'Gmail connect karne ke liye Login ya Register karein.'));
      refreshIcons();
      return;
    }

    const acct = state.emailAccount || {};
    if (acct.connected) {
      const provLabel = acct.provider === 'google_oauth' ? 'Google OAuth' : 'Gmail App Password (IMAP/SMTP)';
      el.innerHTML = `
        <div class="p-3.5 rounded-xl bg-emerald-50/70 dark:bg-emerald-950/30 border border-emerald-300 dark:border-emerald-800 space-y-2.5">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <div class="font-bold text-emerald-700 dark:text-emerald-300 flex items-center gap-1.5">
                <i data-lucide="check-circle-2" class="w-4 h-4"></i>
                <span>Connected: ${esc(acct.email)}</span>
              </div>
              <div class="text-[11px] jd-muted mt-0.5">${esc(provLabel)} · Last synced jobs: ${Number(acct.lastSyncCount || 0)}</div>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <button type="button" id="btn-gmail-panel-sync" class="jd-btn-primary px-3 py-1.5 rounded-lg text-xs inline-flex items-center gap-1">
                <i data-lucide="refresh-cw" class="w-3.5 h-3.5"></i> Sync My Gmail Now
              </button>
              <button type="button" id="btn-gmail-panel-disconnect" class="px-2.5 py-1.5 rounded-lg border border-rose-300 text-rose-600 dark:text-rose-400 text-xs font-semibold hover:bg-rose-50 dark:hover:bg-rose-950/40 transition">
                Disconnect
              </button>
            </div>
          </div>
          ${acct.lastError ? `<div class="text-[11px] text-rose-600 font-semibold">⚠️ ${esc(acct.lastError)}</div>` : ''}
        </div>
      `;
      document.getElementById('btn-gmail-panel-sync')?.addEventListener('click', async () => {
        const b = document.getElementById('btn-gmail-panel-sync');
        if (b) { b.disabled = true; b.textContent = 'Syncing Gmail...'; }
        try {
          const res = await api('/api/email/sync/', { method: 'POST', body: '{}' });
          state.emailAccount = res.emailAccount || state.emailAccount;
          toast(`Synced ${res.syncedCount || 0} job(s) from ${res.email}!`, 'success');
          renderUserGmailPanel();
          await Promise.all([loadTracker(false), searchJobs(null, false, { deep: true })]);
        } catch (err) {
          toast(err.message, 'error');
        } finally {
          if (b) { b.disabled = false; b.textContent = 'Sync My Gmail Now'; }
        }
      });
      document.getElementById('btn-gmail-panel-disconnect')?.addEventListener('click', async () => {
        await api('/api/email/disconnect/', { method: 'POST', body: '{}' });
        state.emailAccount = { connected: false, provider: '', email: '' };
        toast('Gmail disconnected.', 'info');
        renderUserGmailPanel();
        renderIntegrations();
      });
      refreshIcons();
      return;
    }

    const defaultEmail = state.profile?.email || state.auth?.email || '';
    el.innerHTML = `
      <div class="space-y-3">
        ${state.auth.googleOAuthConfigured ? `
          <a href="/api/auth/google/start/?intent=connect" class="w-full py-2.5 px-3 rounded-xl border font-bold text-xs flex items-center justify-center gap-2 hover:border-indigo-500 transition jd-surface-2" style="border-color: var(--jd-border)">
            <svg class="w-4 h-4 shrink-0" viewBox="0 0 24 24" aria-hidden="true"><path fill="#EA4335" d="M12 10.2v3.9h5.5c-.2 1.3-1.5 3.9-5.5 3.9-3.3 0-6-2.7-6-6s2.7-6 6-6c1.9 0 3.1.8 3.9 1.5l2.7-2.6C16.9 3.3 14.7 2.4 12 2.4 6.7 2.4 2.4 6.7 2.4 12s4.3 9.6 9.6 9.6c5.5 0 9.2-3.9 9.2-9.4 0-.6-.1-1.1-.2-2H12z"/></svg>
            <span>1-Click Connect via Google OAuth</span>
          </a>
        ` : ''}
        <form id="gmail-apppw-form" class="p-3 rounded-xl jd-surface-2 border space-y-2" style="border-color: var(--jd-border)">
          <div class="font-bold text-xs">Gmail App Password Connect (Instant — Har User Ke Liye Works)</div>
          <p class="text-[11px] jd-muted">Google Account → Security → 2-Step Verification → <strong>App Passwords</strong> se 16-letter code bana kar niche daalo. Encrypted sirf aapke account mein save hoga.</p>
          <input id="gmail-connect-email" type="email" required value="${esc(defaultEmail)}" class="jd-input w-full rounded-lg px-2.5 py-2 text-xs" placeholder="yourname@gmail.com" />
          <input id="gmail-connect-pw" type="password" required minlength="8" class="jd-input w-full rounded-lg px-2.5 py-2 text-xs" placeholder="16-char Google App Password" />
          <button type="submit" id="btn-connect-gmail-pw" class="w-full jd-btn-primary rounded-lg py-2 text-xs font-bold">Verify, Connect &amp; Sync Gmail Alerts</button>
        </form>
      </div>
    `;
    document.getElementById('gmail-apppw-form')?.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const email = document.getElementById('gmail-connect-email')?.value.trim() || '';
      const appPassword = document.getElementById('gmail-connect-pw')?.value || '';
      const btn = document.getElementById('btn-connect-gmail-pw');
      if (btn) { btn.disabled = true; btn.textContent = 'Verifying IMAP login...'; }
      try {
        const res = await api('/api/email/connect-app-password/', {
          method: 'POST',
          body: JSON.stringify({ email, appPassword }),
        });
        state.emailAccount = res.emailAccount || { connected: true, email };
        toast(`Gmail connected! ${res.syncedCount || 0} job alert(s) synced.`, 'success');
        if (res.syncError) toast(res.syncError, 'warn');
        renderUserGmailPanel();
        renderIntegrations();
        await Promise.all([loadTracker(false), searchJobs(null, false, { deep: true })]);
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        if (btn) { btn.disabled = false; btn.textContent = 'Verify, Connect & Sync Gmail Alerts'; }
      }
    });
    refreshIcons();
  }

  function renderIntegrations() {
    const card = document.getElementById('integrations-card');
    const listEl = document.getElementById('integration-list');
    const isAdmin = Boolean(state.auth.authenticated && state.auth.isOwner);
    if (card) card.classList.toggle('hidden', !isAdmin);
    if (!isAdmin) {
      if (listEl) listEl.innerHTML = '';
      return;
    }
    const s = state.status;
    const isPg = s.dbEngine === 'postgresql';
    const gmailConnected = Boolean(state.emailAccount?.connected);
    const items = [
      ['Primary Database', true, isPg ? 'PostgreSQL Active' : 'SQLite (set DATABASE_URL for PG)'],
      ['n8n API Bridge (job-dhundo-api)', s.n8nConfigured, s.n8nConfigured ? 'Connected' : 'Add API Key'],
      ['AI Career Assistant (GPT + Web)', s.n8nConfigured, s.n8nConfigured ? 'Live' : 'Smart Local Fallback'],
      ['1-Click Gmail Send (Owner)', gmailConnected || s.n8nConfigured, gmailConnected ? 'My Gmail Connected' : (s.n8nConfigured ? 'Active' : 'Connect Gmail')],
      ['WhatsApp Links (wa.me)', true, 'Free 1-Click Active'],
      ['ATS Boards (Greenhouse/Lever/Ashby)', true, 'Live · 0 Key'],
      ['Adzuna India Feed', s.adzunaConfigured, s.adzunaConfigured ? 'Active' : 'Optional Key'],
      ['JSearch (LinkedIn/Indeed/Glassdoor)', s.jsearchConfigured, s.jsearchConfigured ? 'Active' : 'Optional Key'],
      ['SerpApi Google Jobs (All Boards)', s.serpapiConfigured, s.serpapiConfigured ? 'Active' : 'Optional Key'],
      ['Jooble India API', s.joobleConfigured, s.joobleConfigured ? 'Active' : 'Optional Key'],
    ];
    if (listEl) {
      listEl.innerHTML = items.map(([name, ok, tag]) => `
        <div class="flex items-center justify-between gap-2 p-2.5 rounded-xl jd-surface-2 border" style="border-color: var(--jd-border)">
          <span class="font-medium truncate">${esc(name)}</span>
          <span class="jd-pill shrink-0 ${ok ? 'bg-emerald-100 text-emerald-700 dark:bg-emerald-950/70 dark:text-emerald-300' : 'bg-slate-200/70 text-slate-600 dark:bg-slate-800 dark:text-slate-300'}">${esc(tag)}</span>
        </div>
      `).join('');
    }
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
    if (e && e.preventDefault) e.preventDefault();
    if (!requireAuth('Apni profile save karne ke liye pehle Login ya Register karein.', () => saveProfile())) return;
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
  async function searchJobs(e, forceRefresh = false, opts = {}) {
    if (e && e.preventDefault) e.preventDefault();
    const wantDeep = Boolean(opts.deep || forceRefresh);
    if (!state.auth.authenticated && wantDeep) {
      return requireAuth('Deep Search (All 18+ Boards, Personalized Match & Gmail Alerts) unlock karne ke liye Login ya Register karein.', () => searchJobs(null, forceRefresh, { deep: true }));
    }
    const q = (document.getElementById('search-query')?.value || '').trim();
    const location = (document.getElementById('search-location')?.value || '').trim() || 'India';
    const fresher = document.getElementById('search-fresher')?.checked ? '1' : '0';
    state.lastQuery = q;
    const btn = document.getElementById('btn-search-submit');
    btn.disabled = true;
    btn.innerHTML = '<i data-lucide="loader-2" class="w-4 h-4 animate-spin"></i><span>...</span>';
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
      const refreshParam = forceRefresh ? '&refresh=1' : '';
      const deepParam = state.auth.authenticated ? '&deep=1' : '&deep=0';
      const data = await api(`/api/jobs/search/?q=${encodeURIComponent(q)}&location=${encodeURIComponent(location)}&fresher=${fresher}&platforms=${encodeURIComponent(pList)}${deepParam}${refreshParam}`);
      state.discovered = data.jobs || [];
      state.launchers = data.launchers || [];
      state.sources = data.sources || [];
      state.deepMode = Boolean(data.deepMode);
      state.liveKeysConfigured = Boolean(data.liveKeysConfigured);
      state.cached = Boolean(data.cached);
      state.cachedAgeMinutes = Number(data.cachedAgeMinutes || 0);
      renderLaunchers();
      renderSourceFilters();
      renderDiscovered();
      const shownCount = state.lastRenderedJobs.length;
      if (!state.auth.authenticated) {
        toast(`Showing ${shownCount} default public jobs (Deep Search aur Apply ke liye Login karein).`, 'info');
      } else if (state.liveKeysConfigured) {
        toast(`Deep Search: ${shownCount} jobs${state.cached ? ` (cached ${state.cachedAgeMinutes}m ago)` : ''}!`, 'success');
      } else {
        toast(`Deep Search: ${shownCount} personalized & ATS jobs ready!`, 'success');
      }
    } catch (err) {
      if (err.authRequired) {
        requireAuth(err.message, () => searchJobs(null, forceRefresh, { deep: true }));
      }
      grid.innerHTML = `<div class="col-span-full jd-card p-8 text-center text-sm text-rose-500">${esc(err.message)}</div>`;
      toast(err.message, 'error');
    } finally {
      btn.disabled = false;
      btn.innerHTML = '<i data-lucide="search" class="w-4 h-4 shrink-0"></i><span>Search</span>';
      refreshIcons();
    }
  }

  function platformKeyFromName(name) {
    const lower = String(name || '').toLowerCase();
    if (!lower || lower.includes('+91') || lower.includes('direct hr phone')) return '';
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
    if (src.includes('internshala') || url.includes('internshala.com')) return 'internshala';
    if (src.includes('wellfound') || url.includes('wellfound.com') || url.includes('angel.co')) return 'wellfound';
    if (src.includes('cutshort') || url.includes('cutshort.io')) return 'cutshort';
    if (src.includes('instahyre') || url.includes('instahyre.com')) return 'instahyre';
    if (src.includes('foundit') || src.includes('monster') || url.includes('foundit.in') || url.includes('monsterindia.com')) return 'foundit';
    if (src.includes('remotive') || url.includes('remotive.com')) return 'remotive';
    if (src.includes('remoteok') || url.includes('remoteok.com')) return 'remoteok';
    if (src.includes('jobicy') || url.includes('jobicy.com')) return 'jobicy';
    if (src.includes('arbeitnow') || url.includes('arbeitnow.com')) return 'arbeitnow';
    if (src.includes('himalayas') || url.includes('himalayas.app')) return 'himalayas';
    if (src.includes('greenhouse') || url.includes('greenhouse.io')) return 'greenhouse';
    if (src.includes('lever') || url.includes('lever.co')) return 'lever';
    if (src.includes('ashby') || url.includes('ashbyhq.com')) return 'ashby';
    return 'gmail';
  }

  function isFromGmailJob(job) {
    if (!job) return false;
    if (job.fromGmail || job.syncedFromGmail) return true;
    const hay = `${job.source || ''} ${job.reason || ''} ${job.description || ''} ${job.posted_label || ''}`.toLowerCase();
    return hay.includes('gmail') || hay.includes('auto-imported') || /(?:^|\s)from:\s*[^\s@]+@/.test(hay);
  }

  function extractSenderEmail(job) {
    if (!job) return '';
    if (job.sender_email) return safeApplyEmail(job.sender_email);
    const hay = `${job.reason || ''} ${job.description || ''}`;
    const m = hay.match(/(?:^|[\s·])from:\s*([^\s@·]+@[^\s@·]+\.[^\s·,;]+)/i);
    return m ? safeApplyEmail(m[1]) : '';
  }

  function formatDisplayReason(job) {
    let raw = String(job?.description || job?.reason || '').trim();
    if (!raw) return 'Open listing to review full details.';
    raw = raw.replace(/^(?:From:\s*([^\s@\u00b7]+@[^\s@\u00b7,;]+)\s*[\u00b7]?\s*)+/i, (_, em) => (
      safeApplyEmail(em) ? `From: ${safeApplyEmail(em)} · ` : ''
    )).trim();
    if (!raw || /^auto-imported from(?: official)? gmail job alert$/i.test(raw)) {
      const se = extractSenderEmail(job);
      return se ? `From: ${se}` : `${job?.source || 'Gmail'} job alert`;
    }
    return raw;
  }

  function normalizeTrackedAsJob(t) {
    const fromGmail = isFromGmailJob(t);
    const senderEmail = extractSenderEmail(t);
    return {
      ...t,
      job_location: t.job_location || 'India',
      posted_at: t.posted_at || t.updated_at || t.created_at || (t.run_date ? `${t.run_date}T09:00:00+05:30` : ''),
      posted_label: t.posted_label || (fromGmail ? 'Gmail Alert' : 'Saved'),
      score: Number(t.score || 0),
      sender_email: senderEmail,
      description: formatDisplayReason(t),
      tags: Array.isArray(t.tags) ? t.tags : [],
      matchedSkills: Array.isArray(t.matchedSkills) ? t.matchedSkills : [],
      scamFlags: Array.isArray(t.scamFlags) ? t.scamFlags : [],
      fromGmail,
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

  function saveSelectedPlatforms(list = state.selectedPlatforms) {
    const safeList = Array.isArray(list) ? list : [...CORE_PLATFORMS];
    state.selectedPlatforms = safeList.filter((k) => CORE_PLATFORMS.includes(k));
    try {
      localStorage.setItem('jd_selected_platforms_v2', JSON.stringify(state.selectedPlatforms));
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
    if (opts.scroll && state.activeTab === 'discover') {
      const anchor = document.getElementById('platform-filter-banner') || document.getElementById('discover-grid');
      anchor?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }

  const STARTUP_PLATFORMS = ['internshala', 'wellfound', 'cutshort', 'instahyre', 'gmail'];
  const REMOTE_ATS_PLATFORMS = ['remotive', 'remoteok', 'jobicy', 'arbeitnow', 'himalayas', 'greenhouse', 'lever', 'ashby'];

  function samePlatformSet(a, b) {
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    const setB = new Set(b);
    return a.every((k) => setB.has(k));
  }

  function getLauncherItems() {
    const fallbackLaunchers = [
      { key: 'linkedin', name: 'LinkedIn', color: '#0A66C2' },
      { key: 'indeed', name: 'Indeed', color: '#2164F3' },
      { key: 'naukri', name: 'Naukri', color: '#275DF5' },
      { key: 'glassdoor', name: 'Glassdoor', color: '#0CAA41' },
      { key: 'internshala', name: 'Internshala', color: '#008BDC' },
      { key: 'wellfound', name: 'Wellfound', color: '#18181B' },
      { key: 'cutshort', name: 'Cutshort', color: '#4F46E5' },
      { key: 'instahyre', name: 'Instahyre', color: '#0D9488' },
      { key: 'foundit', name: 'Foundit', color: '#6D28D9' },
      { key: 'gmail', name: 'Gmail / Other', color: '#D97706' },
      { key: 'remotive', name: 'Remotive', color: '#0284C7' },
      { key: 'remoteok', name: 'RemoteOK', color: '#EF4444' },
      { key: 'jobicy', name: 'Jobicy', color: '#7C3AED' },
      { key: 'arbeitnow', name: 'Arbeitnow', color: '#EA580C' },
      { key: 'himalayas', name: 'Himalayas', color: '#2563EB' },
      { key: 'greenhouse', name: 'Greenhouse', color: '#16A34A' },
      { key: 'lever', name: 'Lever', color: '#0F766E' },
      { key: 'ashby', name: 'Ashby', color: '#4338CA' },
    ];
    return CORE_PLATFORMS.map((k) => {
      const match = state.launchers.find((l) => (l.key || platformKeyFromName(l.name)) === k);
      const fb = fallbackLaunchers.find((f) => f.key === k);
      return match ? { ...match, key: k } : fb;
    });
  }

  function renderQuickChips(items) {
    const strip = document.getElementById('platform-quick-strip');
    if (!strip) return;
    const itemMap = new Map(items.map((l) => [l.key, l]));
    strip.innerHTML = TOP4_PLATFORMS.map((k) => {
      const l = itemMap.get(k);
      if (!l) return '';
      const isSelected = state.selectedPlatforms.includes(l.key);
      const cnt = getPlatformCount(l.key);
      return `
        <button type="button" data-quick-platform="${esc(l.key)}" aria-pressed="${isSelected ? 'true' : 'false'}"
          class="jd-chip-btn ${isSelected ? 'active' : ''}">
          <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:${esc(l.color)}"></span>
          <span>${esc(l.name)}</span>
          <span class="jd-chip-count ${cnt > 0 ? 'has-hits' : ''}">${cnt}</span>
        </button>
      `;
    }).join('');
    strip.querySelectorAll('[data-quick-platform]').forEach((btn) => {
      btn.addEventListener('click', () => togglePlatformSelection(btn.dataset.quickPlatform));
    });
  }

  function updatePopoverButtons(items) {
    const labelEl = document.getElementById('platforms-btn-label');
    if (labelEl) {
      const count = state.selectedPlatforms.length;
      if (count === CORE_PLATFORMS.length) {
        labelEl.textContent = `All Platforms (${CORE_PLATFORMS.length})`;
      } else if (count === 0) {
        labelEl.textContent = '0 Platforms';
      } else if (count <= 2) {
        const names = items.filter((l) => state.selectedPlatforms.includes(l.key)).map((l) => l.name);
        labelEl.textContent = names.join(', ') || `${count} Selected`;
      } else {
        labelEl.textContent = `${count} Selected`;
      }
    }

    const toggleActive = (id, active) => {
      const el = document.getElementById(id);
      if (!el) return;
      el.classList.toggle('active', Boolean(active));
      el.setAttribute('aria-pressed', active ? 'true' : 'false');
    };
    toggleActive('btn-select-all-platforms', state.selectedPlatforms.length === CORE_PLATFORMS.length);
    toggleActive('btn-select-top4-platforms', samePlatformSet(state.selectedPlatforms, TOP4_PLATFORMS));
    toggleActive('btn-select-startups-platforms', samePlatformSet(state.selectedPlatforms, STARTUP_PLATFORMS));
    toggleActive('btn-select-remote-platforms', samePlatformSet(state.selectedPlatforms, REMOTE_ATS_PLATFORMS));
    toggleActive('btn-clear-all-platforms', state.selectedPlatforms.length === 0);
  }

  function renderLaunchers() {
    const items = getLauncherItems();
    const itemMap = new Map(items.map((l) => [l.key, l]));
    renderQuickChips(items);
    updatePopoverButtons(items);

    const container = document.getElementById('platform-launchers');
    if (container) {
      const groups = [
        { title: 'Job Portals', keys: ['linkedin', 'indeed', 'naukri', 'glassdoor', 'foundit'] },
        { title: 'Startups & Mail', keys: STARTUP_PLATFORMS },
        { title: 'Live Remote & ATS', keys: REMOTE_ATS_PLATFORMS },
      ];
      container.innerHTML = groups.map((grp) => {
        const rowsHtml = grp.keys.map((k) => {
          const l = itemMap.get(k);
          if (!l) return '';
          const isSelected = state.selectedPlatforms.includes(l.key);
          const cnt = getPlatformCount(l.key);
          return `
            <button type="button" data-platform-key="${esc(l.key)}" aria-pressed="${isSelected ? 'true' : 'false'}"
              class="jd-pop-row ${isSelected ? 'active' : ''}">
              <span class="flex items-center gap-2 min-w-0">
                <span class="w-4 h-4 rounded border flex items-center justify-center text-[10px] font-bold shrink-0 transition ${isSelected ? 'bg-indigo-600 border-indigo-600 text-white' : 'border-slate-300 dark:border-slate-600 text-transparent'}">✓</span>
                <span class="w-2 h-2 rounded-full shrink-0" style="background:${esc(l.color)}"></span>
                <span class="truncate font-semibold">${esc(l.name)}</span>
              </span>
              <span class="text-[10px] font-bold px-1.5 py-0.5 rounded-full shrink-0 ${cnt > 0 ? 'bg-indigo-100 dark:bg-indigo-900/60 text-indigo-700 dark:text-indigo-300' : 'jd-surface-2 jd-muted'}">${cnt}</span>
            </button>
          `;
        }).join('');
        return `
          <div class="space-y-1">
            <div class="text-[10px] font-bold uppercase tracking-wider jd-muted px-1 pb-1">${esc(grp.title)}</div>
            <div class="space-y-1">${rowsHtml}</div>
          </div>
        `;
      }).join('');

      container.querySelectorAll('[data-platform-key]').forEach((btn) => {
        btn.addEventListener('click', () => togglePlatformSelection(btn.dataset.platformKey));
      });
    }

    const externalItems = state.launchers.filter((l) => !l.key && !platformKeyFromName(l.name));
    const phoneLinksEl = document.getElementById('platform-phone-links');
    if (phoneLinksEl) {
      phoneLinksEl.innerHTML = externalItems.map((l) => `
        <a href="${esc(safeUrl(l.url))}" target="_blank" rel="noopener noreferrer"
          class="inline-flex items-center gap-1.5 text-[11px] font-semibold px-2.5 py-1 rounded-full border border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300 hover:border-emerald-500 transition">
          <span class="w-1.5 h-1.5 rounded-full shrink-0" style="background:${esc(l.color || '#10B981')}"></span>
          <span>${esc(l.name)}</span>
          <i data-lucide="arrow-up-right" class="w-3 h-3"></i>
        </a>
      `).join('');
      phoneLinksEl.classList.toggle('hidden', externalItems.length === 0);
    }

    const noticeEl = document.getElementById('live-key-notice');
    if (noticeEl) {
      noticeEl.className = 'hidden';
      noticeEl.innerHTML = '';
    }
    refreshIcons();
  }

  function renderSourceFilters() {
    const okSources = state.sources.filter((s) => s.status === 'ok');
    const totalJobsFromFeeds = okSources.reduce((sum, s) => sum + (Number(s.count) || 0), 0);
    const feedSummaryEl = document.getElementById('feed-summary-text');
    if (feedSummaryEl) {
      feedSummaryEl.textContent = `${okSources.length} Live Feeds · ${totalJobsFromFeeds}`;
    }

    const badges = document.getElementById('source-badges');
    if (badges) {
      badges.innerHTML = state.sources.map((s) => {
        if (s.status === 'ok') {
          return `<span class="jd-pill bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800/50">${esc(s.name)}: ${s.count}</span>`;
        }
        if (s.status === 'optional_unconfigured') {
          return `<span class="jd-pill jd-surface-2 border jd-muted" style="border-color: var(--jd-border)">${esc(s.name)} (Optional)</span>`;
        }
        return `<span class="jd-pill bg-rose-50 dark:bg-rose-950/60 text-rose-600 dark:text-rose-300">${esc(s.name)} offline</span>`;
      }).join('');
    }
    const sel = document.getElementById('filter-source');
    if (sel) {
      const prev = sel.value;
      const pool = getCombinedJobPool();
      const gmailCount = pool.filter((j) => isFromGmailJob(j)).length;
      const unique = Array.from(new Set(pool.map((j) => j.source).filter(Boolean))).sort();
      sel.innerHTML = `<option value="all">Exact Source: All</option><option value="from_gmail">From Gmail (${gmailCount})</option>` + unique.map((u) => `<option value="${esc(u)}">${esc(u)}</option>`).join('');
      if (prev === 'from_gmail' || unique.includes(prev)) sel.value = prev;
    }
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
    const srcFilter = document.getElementById('filter-source')?.value || 'all';
    const sortBy = document.getElementById('sort-jobs').value;
    const trackedMap = new Map(state.tracked.map((t) => [t.dedupe_key.toLowerCase(), t]));
    const selected = state.selectedPlatforms;
    const niceName = {
      linkedin: 'LinkedIn', indeed: 'Indeed', naukri: 'Naukri', glassdoor: 'Glassdoor',
      internshala: 'Internshala', wellfound: 'Wellfound', cutshort: 'Cutshort', instahyre: 'Instahyre',
      foundit: 'Foundit', gmail: 'Gmail / Other', remotive: 'Remotive', remoteok: 'RemoteOK',
      jobicy: 'Jobicy', arbeitnow: 'Arbeitnow', himalayas: 'Himalayas',
      greenhouse: 'Greenhouse ATS', lever: 'Lever ATS', ashby: 'Ashby ATS',
    };

    let list = selected.length
      ? getCombinedJobPool().filter((j) => selected.includes(jobPlatformKey(j)))
      : [];
    if (srcFilter === 'from_gmail') list = list.filter((j) => isFromGmailJob(j));
    else if (srcFilter !== 'all') list = list.filter((j) => j.source === srcFilter);
    if (contactFilter === 'phone') list = list.filter((j) => Boolean(j.apply_phone));
    else if (contactFilter === 'email') list = list.filter((j) => Boolean(safeApplyEmail(j.apply_email)));
    else if (contactFilter === 'any') list = list.filter((j) => Boolean(safeApplyEmail(j.apply_email) || j.apply_phone));
    if (sortBy === 'newest') {
      list.sort((a, b) => parsePostedMs(b.posted_at) - parsePostedMs(a.posted_at));
    } else {
      list.sort((a, b) => (b.score - a.score) || (parsePostedMs(b.posted_at) - parsePostedMs(a.posted_at)));
    }
    state.lastRenderedJobs = list;

    const countEl = document.getElementById('discover-count-pill');
    if (countEl) {
      countEl.textContent = `${list.length} ${list.length === 1 ? 'job' : 'jobs'}`;
      countEl.title = state.liveKeysConfigured
        ? (state.cached ? `Cached ${state.cachedAgeMinutes}m ago · Quota Saved` : 'Live Fetch')
        : 'Matching current filters';
    }
    const refreshTopBtn = document.getElementById('btn-refresh-live-top');
    if (refreshTopBtn) {
      refreshTopBtn.classList.toggle('hidden', !state.liveKeysConfigured);
      refreshTopBtn.title = state.cached
        ? `Cached ${state.cachedAgeMinutes}m ago · Refresh live jobs`
        : 'Fetch fresh live jobs (bypass 6h cache)';
    }

    const banner = document.getElementById('platform-filter-banner');
    if (banner) {
      const hasCustomPlatforms = selected.length < CORE_PLATFORMS.length;
      const hasActiveFilters = hasCustomPlatforms || Boolean(state.lastQuery) || contactFilter !== 'all' || srcFilter !== 'all';

      if (!hasActiveFilters) {
        banner.className = 'hidden';
        banner.innerHTML = '';
      } else {
        const chips = [];
        if (state.lastQuery) {
          chips.push(`
            <button type="button" data-clear-filter="query"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800/60 hover:border-indigo-400 transition">
              <span>Search: “${esc(state.lastQuery)}”</span>
              <span aria-hidden="true" class="opacity-70 hover:opacity-100">×</span>
            </button>
          `);
        }
        if (selected.length === 0) {
          chips.push(`
            <button type="button" data-clear-filter="platforms"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-amber-50 dark:bg-amber-950/50 text-amber-800 dark:text-amber-300 border border-amber-300 dark:border-amber-700 transition">
              <span>No platforms selected</span>
              <span aria-hidden="true" class="opacity-80">Reset</span>
            </button>
          `);
        } else if (hasCustomPlatforms) {
          if (selected.length <= 5) {
            selected.forEach((k) => {
              chips.push(`
                <button type="button" data-remove-platform="${esc(k)}"
                  class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800/60 hover:border-indigo-400 transition">
                  <span>${esc(niceName[k] || k)}</span>
                  <span aria-hidden="true" class="opacity-70 hover:opacity-100">×</span>
                </button>
              `);
            });
          } else {
            chips.push(`
              <button type="button" data-clear-filter="platforms"
                class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-800/60 hover:border-indigo-400 transition">
                <span>Platforms: ${selected.length}/${CORE_PLATFORMS.length}</span>
                <span aria-hidden="true" class="opacity-70 hover:opacity-100">×</span>
              </button>
            `);
          }
        }
        if (contactFilter !== 'all') {
          const cLabel = contactFilter === 'phone' ? 'WhatsApp / Phone' : (contactFilter === 'email' ? 'Direct Email' : 'Any Contact');
          chips.push(`
            <button type="button" data-clear-filter="contact"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold bg-emerald-50 dark:bg-emerald-950/50 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-800/60 hover:border-emerald-400 transition">
              <span>${esc(cLabel)}</span>
              <span aria-hidden="true" class="opacity-70 hover:opacity-100">×</span>
            </button>
          `);
        }
        if (srcFilter !== 'all') {
          const sLabel = srcFilter === 'from_gmail' ? 'From Gmail' : `Source: ${srcFilter}`;
          chips.push(`
            <button type="button" data-clear-filter="source"
              class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-[11px] font-semibold ${srcFilter === 'from_gmail' ? 'bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-300 dark:border-amber-700' : 'jd-surface border'} hover:border-indigo-400 transition" style="${srcFilter === 'from_gmail' ? '' : 'border-color: var(--jd-border)'}">
              <span>${esc(sLabel)}</span>
              <span aria-hidden="true" class="opacity-70 hover:opacity-100">×</span>
            </button>
          `);
        }

        const cachePill = state.liveKeysConfigured
          ? (state.cached
            ? `<span class="text-[11px] font-medium px-2 py-0.5 rounded-full bg-emerald-100 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300">Cached ${state.cachedAgeMinutes}m</span>`
            : `<span class="text-[11px] font-medium px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-950/70 text-sky-700 dark:text-sky-300">Live</span>`)
          : '';

        banner.className = 'flex flex-wrap items-center justify-between gap-2 px-1 pt-0.5';
        banner.innerHTML = `
          <div class="flex flex-wrap items-center gap-1.5 min-w-0">
            <span class="text-[11px] font-semibold jd-muted mr-0.5">Active:</span>
            ${chips.join('')}
          </div>
          <div class="flex items-center gap-2 shrink-0">
            ${cachePill}
            <button type="button" id="btn-reset-all-filters"
              class="text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:underline px-1.5 py-0.5">
              Reset all
            </button>
          </div>
        `;

        banner.querySelectorAll('[data-remove-platform]').forEach((btn) => {
          btn.addEventListener('click', () => {
            const next = state.selectedPlatforms.filter((k) => k !== btn.dataset.removePlatform);
            setSelectedPlatforms(next);
          });
        });
        banner.querySelector('[data-clear-filter="query"]')?.addEventListener('click', () => {
          const inp = document.getElementById('search-query');
          if (inp) inp.value = '';
          searchJobs();
        });
        banner.querySelector('[data-clear-filter="platforms"]')?.addEventListener('click', () => {
          setSelectedPlatforms([...CORE_PLATFORMS]);
        });
        banner.querySelector('[data-clear-filter="contact"]')?.addEventListener('click', () => {
          const sel = document.getElementById('filter-contact');
          if (sel) sel.value = 'all';
          renderDiscovered();
        });
        banner.querySelector('[data-clear-filter="source"]')?.addEventListener('click', () => {
          const sel = document.getElementById('filter-source');
          if (sel) sel.value = 'all';
          renderDiscovered();
        });
        document.getElementById('btn-reset-all-filters')?.addEventListener('click', () => {
          const contactEl = document.getElementById('filter-contact');
          const sourceEl = document.getElementById('filter-source');
          if (contactEl) contactEl.value = 'all';
          if (sourceEl) sourceEl.value = 'all';
          const hadQuery = Boolean(state.lastQuery);
          const inp = document.getElementById('search-query');
          if (inp) inp.value = '';
          state.selectedPlatforms = [...CORE_PLATFORMS];
          saveSelectedPlatforms(state.selectedPlatforms);
          renderLaunchers();
          if (hadQuery) {
            searchJobs();
          } else {
            renderDiscovered();
          }
        });
      }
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
          ? 'Live auto-fetch ke liye free SERPAPI_API_KEY (LinkedIn + Indeed + Naukri + Glassdoor) ya RAPIDAPI_JSEARCH_KEY AWS Lambda Env Vars mein add karo — ya koi bhi job post Paste JD se add kar lo.'
          : 'Alag keyword try karo, location broad rakho (India / Remote), ya baaki platforms select karo.';
      grid.innerHTML = `<div class="col-span-full jd-card p-6 sm:p-10 text-center space-y-3">
        <div class="font-bold">${esc(title)}</div>
        <p class="text-xs jd-muted max-w-xl mx-auto">${esc(detail)}</p>
        <div class="flex flex-wrap justify-center gap-2 pt-1">
          ${!selected.length ? `<button type="button" id="btn-empty-select-all" class="jd-btn-primary text-xs px-3.5 py-2 rounded-xl">Select All Platforms</button>` : `<button type="button" id="btn-empty-paste-jd" class="jd-btn-primary text-xs px-3.5 py-2 rounded-xl">Paste Job Post</button>`}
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
        <article class="jd-card p-3.5 sm:p-5 flex flex-col justify-between gap-3 sm:gap-3.5 min-w-0" data-job-idx="${idx}">
          <div class="space-y-2.5">
            <div class="flex items-start justify-between gap-2">
              <div class="min-w-0">
                <div class="flex flex-wrap items-center gap-1.5 mb-1.5">
                  <span class="jd-pill bg-indigo-50 dark:bg-indigo-950/60 text-indigo-600 dark:text-indigo-300">${esc(j.source)}</span>
                  ${isFromGmailJob(j) ? `<span class="jd-pill bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-300/60 dark:border-amber-700/60">From Gmail</span>` : ''}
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

            <p class="text-xs jd-muted leading-relaxed line-clamp-3">${esc(formatDisplayReason(j))}</p>

            ${j.tags && j.tags.length ? `
              <div class="flex flex-wrap gap-1.5">
                ${j.tags.slice(0, 5).map((t) => {
                  const hit = (j.matchedSkills || []).includes(t);
                  return `<span class="text-[10px] font-semibold px-2 py-0.5 rounded-md ${hit ? 'bg-emerald-50 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300' : 'jd-surface-2 jd-muted'}">${esc(t)}</span>`;
                }).join('')}
              </div>
            ` : ''}

            ${(() => {
              const em = safeApplyEmail(j.apply_email);
              const fromEm = extractSenderEmail(j);
              const showSender = fromEm && fromEm !== em.toLowerCase();
              return em || showSender || j.apply_phone ? `
              <div class="flex flex-wrap gap-x-3 gap-y-1 pt-1 text-[11px]">
                ${em ? `<span class="text-indigo-600 dark:text-indigo-400 font-medium truncate max-w-full">✉️ ${esc(em)}</span>` : ''}
                ${showSender ? `<span class="text-sky-600 dark:text-sky-400 font-medium truncate max-w-full">📩 From: ${esc(fromEm)}</span>` : ''}
                ${j.apply_phone ? `<span class="text-emerald-600 dark:text-emerald-400 font-medium">📱 ${esc(j.apply_phone)}</span>` : ''}
              </div>
            ` : '';
            })()}
          </div>

          <div class="flex flex-wrap items-center gap-1.5 pt-3 border-t" style="border-color: var(--jd-border)">
            <a href="${esc(safeUrl(j.apply_url))}" data-action="apply-link" data-key="${esc(j.dedupe_key)}" target="_blank" rel="noopener noreferrer" class="jd-btn-primary text-xs px-2.5 py-1.5 rounded-lg inline-flex items-center gap-1">
              <i data-lucide="external-link" class="w-3 h-3"></i> Apply
            </a>
            <button data-action="mail" data-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2 py-1.5 rounded-lg border hover:border-indigo-400 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="mail" class="w-3 h-3"></i> Mail
            </button>
            ${(!safeApplyEmail(j.apply_email) || !j.apply_phone) ? `
              <button data-action="find-contact" data-key="${esc(j.dedupe_key)}" title="Search company website &amp; web for real HR email/phone" class="text-xs font-semibold px-2 py-1.5 rounded-lg border border-sky-400/60 text-sky-700 dark:text-sky-300 hover:bg-sky-50 dark:hover:bg-sky-950/40 transition inline-flex items-center gap-1">
                <i data-lucide="search" class="w-3 h-3"></i> Find HR
              </button>
            ` : ''}
            <button data-action="match" data-key="${esc(j.dedupe_key)}" title="ATS Resume Match & Cover Letter" class="text-xs font-semibold px-2 py-1.5 rounded-lg border hover:border-indigo-400 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="sparkles" class="w-3 h-3 text-indigo-500"></i> Match
            </button>
            <button data-action="mock" data-key="${esc(j.dedupe_key)}" title="Practice Job-Specific Voice Mock Interview" class="text-xs font-semibold px-2 py-1.5 rounded-lg border hover:border-emerald-500 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="headset" class="w-3 h-3 text-emerald-600"></i> Mock
            </button>
            ${waUrl && !hasScam ? `
              <a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" data-action="wa-click" data-key="${esc(j.dedupe_key)}" class="jd-btn-wa text-xs px-2 py-1.5 rounded-lg inline-flex items-center gap-1">
                <i data-lucide="message-circle" class="w-3 h-3"></i> WA
              </a>
            ` : ''}
            <button data-action="save" data-key="${esc(j.dedupe_key)}" class="ml-auto text-xs font-semibold px-2 py-1.5 rounded-lg border hover:border-emerald-500 transition inline-flex items-center gap-1" style="border-color: var(--jd-border)">
              <i data-lucide="${saved ? 'check' : 'bookmark'}" class="w-3 h-3 ${saved ? 'text-emerald-500' : ''}"></i>
              ${saved ? 'Saved' : 'Save'}
            </button>
          </div>
        </article>
      `;
    }).join('');

    grid.querySelectorAll('[data-action="apply-link"]').forEach((link) => {
      link.addEventListener('click', (ev) => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === link.dataset.key);
        if (!job) return;
        if (!state.auth.authenticated) {
          ev.preventDefault();
          requireAuth('Job par apply karne ke liye pehle Login ya Free Register karein.', () => {
            if (safeUrl(job.apply_url)) window.open(safeUrl(job.apply_url), '_blank', 'noopener,noreferrer');
          });
        }
      });
    });
    grid.querySelectorAll('[data-action="mail"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (job) openApplyModal(job);
      });
    });
    grid.querySelectorAll('[data-action="find-contact"]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (job) await findJobContact(job, btn);
      });
    });
    grid.querySelectorAll('[data-action="match"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (job) openMatchModal(job, false);
      });
    });
    grid.querySelectorAll('[data-action="mock"]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === btn.dataset.key);
        if (job) startMockInterview(job);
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
      link.addEventListener('click', async (ev) => {
        const job = state.lastRenderedJobs.find((x) => x.dedupe_key === link.dataset.key);
        if (!job) return;
        if (!state.auth.authenticated) {
          ev.preventDefault();
          requireAuth('WhatsApp par apply karne ke liye pehle Login ya Free Register karein.', async () => {
            if (link.href) window.open(link.href, '_blank', 'noopener,noreferrer');
            await saveJob(job, 'saved');
          });
          return;
        }
        await saveJob(job, 'saved');
      });
    });
    refreshIcons();
  }

  // --- Tracker ---
  async function loadTracker(syncRemote = false, fetchGmail = false) {
    try {
      const qs = syncRemote ? `?sync=1${fetchGmail ? '&fetch_gmail=1' : ''}` : '';
      const data = await api(`/api/jobs/log/${qs}`);
      state.tracked = data.jobs || [];
      state.counts = data.counts || {};
      state.today = data.today || '';
      document.getElementById('nav-tracker-count').textContent = state.counts.total || 0;
      document.getElementById('nav-wa-count').textContent = state.counts.withPhone || 0;
      renderTracker();
      loadFollowupsBanner();
      renderLaunchers();
      renderSourceFilters();
      renderDiscovered();
      if (syncRemote) {
        if (data.synced) {
          toast(
            fetchGmail ? 'Gmail Alerts + n8n job_hunt_log synced!' : 'Synced live with n8n job_hunt_log!',
            'success',
          );
          if (data.syncError) toast(data.syncError, 'warn');
        } else if (data.syncError) {
          toast(`n8n sync error: ${data.syncError}`, 'warn');
        } else {
          toast('Loaded saved jobs from database.', 'info');
        }
      }
      return { synced: Boolean(data.synced), syncError: data.syncError || '' };
    } catch (err) {
      toast(err.message, 'error');
      return { synced: false, syncError: err.message || 'Failed to sync' };
    }
  }

  async function saveJob(job, status = 'saved') {
    if (!requireAuth('Job save ya update karne ke liye pehle Login ya Register karein.', () => saveJob(job, status))) return;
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
          source: job.source || 'UniJobHub Web',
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
    if (!state.auth.authenticated) {
      const container = document.getElementById('tracker-list');
      const kanbanEl = document.getElementById('tracker-kanban');
      if (kanbanEl) kanbanEl.classList.add('hidden');
      if (container) {
        container.classList.remove('hidden');
        container.innerHTML = `
          <div class="jd-card p-8 text-center space-y-3">
            <div class="w-12 h-12 rounded-2xl bg-indigo-500/10 text-indigo-500 flex items-center justify-center mx-auto">
              <i data-lucide="lock" class="w-6 h-6"></i>
            </div>
            <h3 class="text-base font-extrabold">Private Job Tracker</h3>
            <p class="text-xs jd-muted max-w-md mx-auto">Apne saved jobs, follow-up reminders aur email applications privately save karne ke liye Login ya Free Register karein.</p>
            <button type="button" id="btn-tracker-login-cta" class="jd-btn-primary px-4 py-2 rounded-xl text-xs inline-flex items-center gap-1.5">
              <i data-lucide="log-in" class="w-3.5 h-3.5"></i> Login / Free Register
            </button>
          </div>
        `;
        document.getElementById('btn-tracker-login-cta')?.addEventListener('click', () => openAuthModal('login', 'Private Job Tracker dekhne ke liye Login karein.'));
        refreshIcons();
      }
      return;
    }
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
    renderTrackerAnalytics(c);
    let rows = [...state.tracked];
    if (q) {
      rows = rows.filter((j) =>
        `${j.title} ${j.company} ${j.apply_email} ${j.apply_phone} ${j.job_location} ${j.source}`.toLowerCase().includes(q)
      );
    }
    if (filt === 'with_phone') rows = rows.filter((j) => cleanWaDigits(j.apply_phone));
    else if (filt === 'with_email') rows = rows.filter((j) => Boolean(safeApplyEmail(j.apply_email)));
    else if (filt === 'from_gmail') rows = rows.filter((j) => isFromGmailJob(j));
    else if (filt === 'followup_due') rows = rows.filter((j) => j.followup_due && j.followup_due <= state.today && !['rejected', 'offer'].includes(j.status));
    else if (filt !== 'all') rows = rows.filter((j) => j.status === filt);

    const listBtn = document.getElementById('btn-view-list');
    const kanbanBtn = document.getElementById('btn-view-kanban');
    const container = document.getElementById('tracker-list');
    const kanbanEl = document.getElementById('tracker-kanban');
    const isKanban = state.trackerView === 'kanban';
    if (listBtn && kanbanBtn) {
      listBtn.className = `px-2.5 py-1.5 rounded-lg text-[11px] font-bold transition ${!isKanban ? 'bg-indigo-600 text-white' : 'jd-muted hover:text-indigo-500'}`;
      kanbanBtn.className = `px-2.5 py-1.5 rounded-lg text-[11px] font-bold transition ${isKanban ? 'bg-indigo-600 text-white' : 'jd-muted hover:text-indigo-500'}`;
    }
    container.classList.toggle('hidden', isKanban);
    if (kanbanEl) kanbanEl.classList.toggle('hidden', !isKanban);
    if (isKanban && kanbanEl) {
      renderKanban(rows, kanbanEl);
      refreshIcons();
      return;
    }
    if (!rows.length) {
      container.innerHTML = `<div class="jd-card p-10 text-center text-sm jd-muted">No jobs match your filter yet. Add one via "Paste JD / Add Job" or save from Discover!</div>`;
      return;
    }

    container.innerHTML = rows.map((j) => {
      const draft = buildDraft(j);
      const waUrl = j.apply_phone ? buildWaUrl(j.apply_phone, draft.waBody) : '';
      const overdue = j.followup_due && j.followup_due <= state.today && !['rejected', 'offer'].includes(j.status);
      return `
        <div class="jd-card p-3.5 sm:p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3 sm:gap-4">
          <div class="space-y-1.5 min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <h3 class="font-bold text-sm sm:text-base">${esc(j.title)}</h3>
              <span class="jd-pill ${statusClass(j.status)}">${esc(j.status)}</span>
              <span class="jd-pill ${scoreClass(j.score)}">${j.score}/10</span>
              <span class="jd-pill jd-surface-2 border jd-muted" style="border-color: var(--jd-border)">${esc(j.source)}</span>
              ${isFromGmailJob(j) ? `<span class="jd-pill bg-amber-50 dark:bg-amber-950/60 text-amber-700 dark:text-amber-300 border border-amber-300/60 dark:border-amber-700/60">From Gmail</span>` : ''}
              ${overdue ? `<span class="jd-pill bg-rose-100 text-rose-700 dark:bg-rose-950/70 dark:text-rose-300">Follow-up due: ${esc(j.followup_due)}</span>` : ''}
            </div>
            <div class="text-xs jd-muted flex flex-wrap items-center gap-x-3 gap-y-1">
              <span class="font-semibold text-slate-700 dark:text-slate-200">${esc(j.company)}</span>
              <span>${esc(j.job_location || '—')}</span>
              ${safeApplyEmail(j.apply_email) ? `<span class="text-indigo-600 dark:text-indigo-400">✉️ ${esc(safeApplyEmail(j.apply_email))}</span>` : ''}
              ${extractSenderEmail(j) && extractSenderEmail(j) !== safeApplyEmail(j.apply_email).toLowerCase() ? `<span class="text-sky-600 dark:text-sky-400">📩 From: ${esc(extractSenderEmail(j))}</span>` : ''}
              ${j.apply_phone ? `<span class="text-emerald-600 dark:text-emerald-400 font-semibold">📱 ${esc(j.apply_phone)}</span>` : '<span class="text-amber-600 dark:text-amber-400">No phone yet</span>'}
              ${j.followup_due ? `<span>Follow-up: ${esc(j.followup_due)}</span>` : ''}
            </div>
            ${formatDisplayReason(j) ? `<p class="text-xs jd-muted">${esc(formatDisplayReason(j))}</p>` : ''}
          </div>
          <div class="flex flex-wrap items-center gap-1.5 sm:gap-2 w-full lg:w-auto">
            <select data-status-key="${esc(j.dedupe_key)}" class="jd-input rounded-lg px-2.5 py-1.5 text-xs font-semibold">
              ${['saved', 'applied', 'interview', 'offer', 'rejected'].map((s) => `<option value="${s}" ${j.status === s ? 'selected' : ''}>${s[0].toUpperCase() + s.slice(1)}</option>`).join('')}
            </select>
            ${waUrl ? `<a href="${esc(waUrl)}" target="_blank" rel="noopener noreferrer" class="jd-btn-wa text-xs px-2.5 py-1.5 rounded-lg inline-flex items-center gap-1"><i data-lucide="message-circle" class="w-3.5 h-3.5"></i> WA</a>` : ''}
            ${cleanWaDigits(j.apply_phone) ? `<a href="tel:+${cleanWaDigits(j.apply_phone)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-emerald-500 inline-flex items-center gap-1" style="border-color: var(--jd-border)"><i data-lucide="phone" class="w-3 h-3"></i> Call</a>` : ''}
            <button data-match-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-indigo-400 inline-flex items-center gap-1" style="border-color: var(--jd-border)"><i data-lucide="sparkles" class="w-3 h-3 text-indigo-500"></i> Match</button>
            <button data-mock-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-emerald-500 inline-flex items-center gap-1" style="border-color: var(--jd-border)"><i data-lucide="headset" class="w-3 h-3 text-emerald-600"></i> Mock</button>
            <button data-edit-key="${esc(j.dedupe_key)}" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border hover:border-indigo-400" style="border-color: var(--jd-border)">Edit / #</button>
            ${(!safeApplyEmail(j.apply_email) || !j.apply_phone) ? `<button data-find-key="${esc(j.dedupe_key)}" title="Search company website &amp; web for HR contact" class="text-xs font-semibold px-2.5 py-1.5 rounded-lg border border-sky-400/60 text-sky-700 dark:text-sky-300 hover:bg-sky-50 dark:hover:bg-sky-950/40 inline-flex items-center gap-1"><i data-lucide="search" class="w-3 h-3"></i> Find HR</button>` : ''}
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
    container.querySelectorAll('[data-match-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.matchKey);
        if (job) openMatchModal(job, false);
      });
    });
    container.querySelectorAll('[data-mock-key]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.mockKey);
        if (job) startMockInterview(job);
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
    container.querySelectorAll('[data-find-key]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const job = state.tracked.find((x) => x.dedupe_key === btn.dataset.findKey);
        if (job) await findJobContact(job, btn);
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
    if (!state.auth.authenticated) {
      document.getElementById('nav-wa-count').textContent = 0;
      const statsEl = document.getElementById('wa-stats');
      if (statsEl) statsEl.innerHTML = '';
      const readyEl = document.getElementById('wa-ready-list');
      if (readyEl) {
        readyEl.innerHTML = `
          <div class="jd-card p-8 text-center space-y-3">
            <div class="w-12 h-12 rounded-2xl bg-emerald-500/10 text-emerald-500 flex items-center justify-center mx-auto">
              <i data-lucide="lock" class="w-6 h-6"></i>
            </div>
            <h3 class="text-base font-extrabold">Login Required for WhatsApp Queue</h3>
            <p class="text-xs jd-muted max-w-md mx-auto">Recruiters ko 1-click WhatsApp apply aur saved numbers track karne ke liye pehle Login ya Free Register karein.</p>
            <button type="button" id="btn-wa-login-cta" class="jd-btn-primary px-4 py-2 rounded-xl text-xs inline-flex items-center gap-1.5">
              <i data-lucide="log-in" class="w-3.5 h-3.5"></i> Login / Free Register
            </button>
          </div>
        `;
        document.getElementById('btn-wa-login-cta')?.addEventListener('click', () => openAuthModal('login', 'WhatsApp Queue kholne ke liye Login karein.'));
        refreshIcons();
      }
      return;
    }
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
      <div class="jd-card p-3 sm:p-3.5 flex flex-wrap items-center justify-between gap-2">
        <div class="min-w-0 flex-1">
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
  function extractAssistantJobsFromMessages(messages) {
    for (let i = (messages || []).length - 1; i >= 0; i -= 1) {
      const m = messages[i];
      if (!m || m.role !== 'assistant' || !Array.isArray(m.cards)) continue;
      for (let c = 0; c < m.cards.length; c += 1) {
        const card = m.cards[c];
        if (card?.type === 'job_picks' && Array.isArray(card.jobs) && card.jobs.length) {
          return card.jobs;
        }
      }
    }
    return [];
  }

  async function loadChatHistory() {
    ensureUserChatSession(false);
    const data = await api(`/api/assistant/chat/?sessionId=${encodeURIComponent(state.sessionId)}`);
    state.messages = data.messages || [];
    state.pendingEmailDraft = null;
    state.lastAssistantJobs = extractAssistantJobsFromMessages(state.messages);
    if (!state.messages.length) {
      const greetingName = state.auth.authenticated
        ? (state.profile?.fullName || state.auth.username || 'Friend')
        : 'Guest';
      const mailNote = state.emailAccount?.connected
        ? `\n\n✅ Aapki Gmail (\`${state.emailAccount.email}\`) connected hai — apply karte waqt isi se email jayegi.`
        : (state.auth.authenticated && !state.auth.isOwner
          ? '\n\n💡 1-click email apply ke liye **Profile -> My Gmail Access** mein apna Gmail connect karein.'
          : '');
      state.messages = [{
        id: 'welcome-' + state.sessionId,
        role: 'assistant',
        source: (state.auth.isOwner && state.status.n8nConfigured) ? 'n8n' : 'local',
        content: `Hi **${greetingName}**! Main tumhara **UniJobHub AI Career Assistant** hoon.${mailNote}\n\nYeh try karo:\n- *"Python Developer jobs dhundo"*\n- *"Best job apply karo mere behalf pe"*\n- *"Job list me jiska number ho usko WhatsApp msg bhejo"*\n- *"Mere saved jobs aur follow-ups dikhao"*`,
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
              <div class="p-2.5 rounded-lg jd-surface border flex flex-wrap items-center justify-between gap-2 text-xs" style="border-color: var(--jd-border)">
                <div class="min-w-0 flex-1">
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
            ${card.jobs.slice(0, 6).map((j, jIdx) => {
              const mailTo = safeApplyEmail(j.apply_email) || '';
              const fromEm = extractSenderEmail(j);
              const showSender = fromEm && fromEm !== mailTo.toLowerCase();
              const waPhone = j.apply_phone || j.hr_phone || '';
              const waHref = waPhone ? buildWaUrl(waPhone, buildDraft(j).waBody) : '';
              const url = safeUrl(j.apply_url);
              const fromGm = isFromGmailJob(j);
              return `
              <div class="p-2.5 rounded-xl jd-surface border flex flex-wrap items-center justify-between gap-2 text-xs" style="border-color: var(--jd-border)">
                <div class="min-w-0 flex-1 basis-[150px]">
                  <div class="flex items-center gap-1.5 flex-wrap">
                    <span class="font-bold max-w-full break-words">${esc(j.title)}</span>
                    ${fromGm ? '<span class="px-1.5 py-0.5 rounded bg-rose-500/15 text-rose-400 font-semibold text-[10px]">From Gmail</span>' : ''}
                  </div>
                  <div class="jd-muted truncate mt-0.5">${esc(j.company)} · ${esc(j.source)}${j.score ? ` · <b>${j.score}/10</b>` : ''}</div>
                  ${mailTo || showSender || waPhone ? `<div class="text-[11px] font-mono text-emerald-600 dark:text-emerald-400 truncate mt-0.5">${mailTo ? `✉️ ${esc(mailTo)}` : ''}${mailTo && showSender ? ' · ' : ''}${showSender ? `📩 ${esc(fromEm)}` : ''}${(mailTo || showSender) && waPhone ? ' · ' : ''}${waPhone ? `📱 ${esc(waPhone)}` : ''}</div>` : ''}
                </div>
                <div class="flex flex-wrap items-center gap-1">
                  ${mailTo ? `<button data-card-mail="${key}-${jIdx}" class="px-2 py-1 rounded-lg border text-[11px] font-semibold" style="border-color: var(--jd-border)">Mail</button>` : ''}
                  ${waHref ? `<a href="${esc(waHref)}" target="_blank" rel="noopener noreferrer" class="jd-btn-wa px-2 py-1 rounded-lg text-[11px]">WA</a>` : ''}
                  ${url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer" class="jd-btn-primary px-2.5 py-1 rounded-lg text-[11px]">Apply</a>` : ''}
                  <button data-card-save="${key}-${jIdx}" class="px-2 py-1 rounded-lg border text-[11px] font-semibold" style="border-color: var(--jd-border)">Save</button>
                </div>
              </div>`;
            }).join('')}
          </div>
        `;
      }
      if (card.type === 'action_button') {
        return `
          <div class="mt-2.5">
            <button type="button" data-card-action="${esc(card.action)}" class="jd-btn-primary px-3.5 py-2 rounded-xl text-xs font-semibold inline-flex items-center gap-1.5 shadow-sm">
              ${esc(card.label || 'Open Action')}
            </button>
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
          ${m.role === 'assistant' ? `<div class="text-[10px] jd-muted mt-1.5 font-medium">${m.source === 'n8n' ? '⚡ n8n AI Career Assistant' : m.source === 'site_action' ? '⚡ Live Site Control' : '✨ Smart Local Assistant'}</div>` : ''}
        </div>
      </div>
    `).join('');
    el.scrollTop = el.scrollHeight;

    const pickCardJob = (attrVal) => {
      const parts = String(attrVal || '').split('-');
      const mIdx = Number(parts[1]);
      const cIdx = Number(parts[2]);
      const jIdx = Number(parts[3]);
      return state.messages[mIdx]?.cards?.[cIdx]?.jobs?.[jIdx];
    };

    el.querySelectorAll('[data-card-save]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const j = pickCardJob(btn.dataset.cardSave);
        if (j) await saveJob(j, 'saved');
      });
    });

    el.querySelectorAll('[data-card-mail]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const j = pickCardJob(btn.dataset.cardMail);
        if (j) openApplyModal(j);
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
    el.querySelectorAll('[data-card-action]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.dataset.cardAction === 'upload_resume') {
          triggerAssistantResumePicker();
        }
      });
    });
  }

  function renderMessages() {
    renderMessagesInto(document.getElementById('assistant-messages'), 'full');
    renderMessagesInto(document.getElementById('drawer-messages'), 'drawer');
    refreshIcons();
  }

  function syncSpeakerButtons() {
    const on = Boolean(state.ttsEnabled);
    const fullBtn = document.getElementById('btn-tts-toggle');
    if (fullBtn) {
      fullBtn.className = `inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border text-xs font-semibold transition ${on ? 'bg-indigo-600 border-indigo-600 text-white' : ''}`;
      if (!on) fullBtn.style.borderColor = 'var(--jd-border)';
      fullBtn.innerHTML = `<i data-lucide="${on ? 'volume-2' : 'volume-x'}" class="w-3.5 h-3.5"></i><span class="hidden sm:inline">${on ? 'Speaker On' : 'Speaker Off'}</span>`;
    }
    const drawerBtn = document.getElementById('btn-drawer-speaker');
    if (drawerBtn) {
      drawerBtn.className = `p-1.5 rounded-xl border transition ${on ? 'bg-emerald-600 border-emerald-600 text-white shadow-sm' : 'jd-muted hover:text-indigo-500'}`;
      if (!on) drawerBtn.style.borderColor = 'var(--jd-border)';
      drawerBtn.title = on ? 'Speaker ON (click to mute)' : 'Speaker OFF (click to turn on)';
      drawerBtn.innerHTML = `<i data-lucide="${on ? 'volume-2' : 'volume-x'}" class="w-3.5 h-3.5"></i>`;
    }
  }

  function setSpeakerEnabled(enabled) {
    state.ttsEnabled = Boolean(enabled);
    if (!state.ttsEnabled) stopSpeaking();
    syncSpeakerButtons();
    refreshIcons();
  }

  async function sendAssistantMessage(rawText, opts = {}) {
    const message = String(rawText || '').trim();
    if (!message) return '';

    // Allow typed chat assistant to directly control the entire website too!
    if (!opts.skipLocalCmd) {
      const cmdRes = await executeSiteCommand(message, { fromVoice: false });
      if (cmdRes && cmdRes.handled) {
        if (!cmdRes.skipLog) {
          state.messages.push({ id: 'u-' + Date.now(), role: 'user', content: message });
          state.messages.push({
            id: 'a-' + (Date.now() + 1),
            role: 'assistant',
            content: cmdRes.reply,
            cards: Array.isArray(cmdRes.cards) ? cmdRes.cards : [],
            source: 'site_action',
          });
          renderMessages();
        }
        if (!opts.skipTts && (state.ttsEnabled || voice.active) && cmdRes.reply) {
          speakText(cmdRes.reply);
        }
        return cmdRes.reply || '';
      }
    }

    state.messages.push({ id: 'tmp-u-' + Date.now(), role: 'user', content: message });
    state.messages.push({ id: 'tmp-a', role: 'assistant', content: 'Soch raha hoon...', source: state.status.n8nConfigured ? 'n8n' : 'local' });
    renderMessages();

    try {
      const primaryPool = state.activeTab === 'discover' && state.lastRenderedJobs.length
        ? [...state.lastRenderedJobs, ...state.lastAssistantJobs, ...getCombinedJobPool()]
        : [...state.lastAssistantJobs, ...state.lastRenderedJobs, ...getCombinedJobPool()];
      const seenKeys = new Set();
      const ctxPool = [];
      for (const item of primaryPool) {
        if (!item) continue;
        const k = String(item.dedupe_key || item.id || `${item.title || ''}|${item.company || ''}`).toLowerCase();
        if (!k || seenKeys.has(k)) continue;
        seenKeys.add(k);
        ctxPool.push(item);
        if (ctxPool.length >= 45) break;
      }
      const data = await api('/api/assistant/chat/', {
        method: 'POST',
        body: JSON.stringify({
          message,
          sessionId: state.sessionId,
          contextJobs: ctxPool,
        }),
      });
      state.messages = state.messages.filter((m) => m.id !== 'tmp-a');
      state.messages.push(data.assistantMessage);
      const msgCards = Array.isArray(data.assistantMessage?.cards) ? data.assistantMessage.cards : [];
      const cardJobs = msgCards.flatMap((c) => (c?.type === 'job_picks' && Array.isArray(c.jobs) ? c.jobs : []));
      if (cardJobs.length) state.lastAssistantJobs = cardJobs;
      const draftCard = msgCards.find((c) => c?.type === 'email_draft');
      if (draftCard) {
        state.pendingEmailDraft = {
          to: draftCard.to || '',
          subject: draftCard.subject || '',
          body: draftCard.body || '',
          job: draftCard.job || {},
        };
      } else {
        state.pendingEmailDraft = null;
      }
      renderMessages();
      const shouldSwitchToDiscover = Boolean(data.clientAction?.switchTab);
      if (data.clientAction?.type === 'require_auth') {
        requireAuth(data.clientAction.message || 'Is action ke liye Login ya Register karein.');
      } else if (data.clientAction?.type === 'open_resume_picker') {
        triggerAssistantResumePicker({ silentGuard: true });
      } else if (data.clientAction?.type === 'open_apply_modal' && data.clientAction?.job) {
        const ca = data.clientAction;
        openApplyModal(
          { ...ca.job, apply_email: ca.to || ca.job.apply_email || '' },
          ca.subject,
          ca.body,
        );
        if (ca.focusTo) {
          setTimeout(() => document.getElementById('apply-to')?.focus(), 80);
        }
      } else if (data.clientAction?.type === 'sync_gmail') {
        await loadTracker(false);
        await searchJobs();
      } else if (data.clientAction?.type === 'filter_gmail') {
        if (shouldSwitchToDiscover) switchTab('discover');
        const srcEl = document.getElementById('filter-source');
        if (srcEl) {
          srcEl.value = 'from_gmail';
          renderDiscovered();
        }
        if (state.activeTab === 'discover') {
          document.getElementById('discover-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      } else if (data.clientAction?.type === 'filter_contact' && data.clientAction?.value) {
        if (shouldSwitchToDiscover) switchTab('discover');
        const cEl = document.getElementById('filter-contact');
        if (cEl) {
          cEl.value = data.clientAction.value;
          renderDiscovered();
        }
        if (state.activeTab === 'discover') {
          document.getElementById('discover-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      } else if (data.clientAction?.type === 'show_discover') {
        if (shouldSwitchToDiscover) switchTab('discover');
        renderDiscovered();
        if (state.activeTab === 'discover') {
          document.getElementById('discover-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
      }
      const replyText = data.assistantMessage?.content || '';
      if (!opts.skipTts && (state.ttsEnabled || voice.active) && 'speechSynthesis' in window) {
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

  function isDrawerOpen() {
    const d = document.getElementById('assistant-drawer');
    return Boolean(d && !d.classList.contains('hidden'));
  }

  function syncLiveUi() {
    const drawerOpen = isDrawerOpen();
    const cluster = document.getElementById('jd-fab-cluster');
    const fab = document.getElementById('btn-fab-assistant');
    const orbWrap = document.getElementById('voice-floating-orb');
    const liveBtn = document.getElementById('btn-live-talk-drawer');
    const stopBtn = document.getElementById('btn-live-stop-drawer');
    const drawerMic = document.getElementById('btn-drawer-mic');
    const sub = document.getElementById('drawer-live-subtitle');

    if (fab) fab.classList.toggle('hidden', state.activeTab === 'assistant');
    if (cluster) cluster.classList.toggle('hidden', drawerOpen || voice.active || state.activeTab === 'assistant');
    if (orbWrap) {
      const showOrb = voice.active && !drawerOpen;
      orbWrap.classList.toggle('hidden', !showOrb);
      if (showOrb) restoreVoicePos(orbWrap);
    }
    if (liveBtn) {
      if (voice.active) {
        liveBtn.title = 'Collapse to Live Voice icon';
        liveBtn.innerHTML = '<span class="w-2 h-2 rounded-full bg-lime-300 jd-pulse-dot"></span><span>Icon</span>';
      } else {
        liveBtn.title = 'Start Live Voice (icon mode)';
        liveBtn.innerHTML = '<i data-lucide="headset" class="w-3.5 h-3.5"></i><span>Live</span>';
      }
    }
    if (drawerMic) {
      const micHot = voice.active && !voice.muted;
      drawerMic.classList.toggle('bg-emerald-600', micHot);
      drawerMic.classList.toggle('border-emerald-600', micHot);
      drawerMic.classList.toggle('text-white', micHot);
      drawerMic.title = micHot ? 'Live Mic Always ON' : 'Speak one command';
    }
    if (stopBtn) stopBtn.classList.toggle('hidden', !voice.active);
    if (sub) {
      sub.textContent = voice.active
        ? `Live ON · Mic ON · Speaker ${state.ttsEnabled ? 'ON' : 'OFF'}`
        : 'Chat ya Live button dabao voice ke liye';
    }
    syncSpeakerButtons();
    refreshIcons();
  }

  function updateFabVisibility() {
    syncLiveUi();
  }

  function openDrawer() {
    const d = document.getElementById('assistant-drawer');
    if (d) d.classList.remove('hidden');
    syncLiveUi();
    renderMessages();
  }

  function closeDrawer() {
    const d = document.getElementById('assistant-drawer');
    if (d) d.classList.add('hidden');
    syncLiveUi();
  }

  // --- Live Talking Voice Assistant (Hands-Free 2-Way Voice + Command Execution) ---
  const voice = {
    active: false,
    muted: false,
    busy: false,
    wasDragged: false,
    lastUserText: '',
    pendingAction: null, // { type: 'delete_job' | 'clear_chat', job? }
    interviewJob: null,
    interviewTurn: 0,
    mode: 'idle', // idle | listening | thinking | speaking
    lang: 'hi-IN',
    rec: null,
    restartTimer: null,
    watchdogTimer: null,
    speakGuardTimer: null,
  };

  function getVoiceActiveEl() {
    return document.getElementById('voice-floating-orb');
  }

  function applyVoicePos(el, pos) {
    if (!el || !pos || !Number.isFinite(pos.left) || !Number.isFinite(pos.top)) return;
    const rect = el.getBoundingClientRect();
    const w = rect.width || 96;
    const h = rect.height || 96;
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

  function bindVoiceDrag(container) {
    if (!container) return;
    let dragging = false;
    let startX = 0;
    let startY = 0;
    let originLeft = 0;
    let originTop = 0;
    let moved = false;

    container.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      if (e.target.closest('#btn-voice-close')) return;
      const rect = container.getBoundingClientRect();
      dragging = true;
      moved = false;
      voice.wasDragged = false;
      startX = e.clientX;
      startY = e.clientY;
      originLeft = rect.left;
      originTop = rect.top;
      container.classList.add('jd-voice-dragging');
      try { container.setPointerCapture(e.pointerId); } catch (_) {}
    });

    container.addEventListener('pointermove', (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      const dy = e.clientY - startY;
      if (!moved && Math.abs(dx) + Math.abs(dy) < 5) return;
      moved = true;
      voice.wasDragged = true;
      applyVoicePos(container, { left: originLeft + dx, top: originTop + dy });
    });

    const endDrag = (e) => {
      if (!dragging) return;
      dragging = false;
      container.classList.remove('jd-voice-dragging');
      try { container.releasePointerCapture(e.pointerId); } catch (_) {}
      if (moved) {
        saveVoicePos(container);
        setTimeout(() => { voice.wasDragged = false; }, 120);
      }
    };
    container.addEventListener('pointerup', endDrag);
    container.addEventListener('pointercancel', endDrag);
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
    const wrap = getVoiceActiveEl();
    const orb = document.getElementById('voice-orb');
    const icon = document.getElementById('voice-orb-icon');
    const iconName = mode === 'listening' ? 'headset' : mode === 'thinking' ? 'loader-2' : mode === 'speaking' ? 'volume-2' : 'mic-off';
    const tip = [label || mode, hint].filter(Boolean).join(' — ');
    if (wrap) {
      wrap.classList.remove('jd-state-idle', 'jd-state-listening', 'jd-state-thinking', 'jd-state-speaking');
      wrap.classList.add(`jd-state-${mode}`);
    }
    if (orb) {
      orb.className = `jd-voice-orb jd-orb-${mode} w-16 h-16 rounded-full flex items-center justify-center text-white shadow-2xl transition-transform active:scale-95 focus:outline-none relative z-10 cursor-grab active:cursor-grabbing`;
      orb.title = tip || 'Live Voice Assistant (Tap: Pause/Resume, Drag: Move)';
      orb.setAttribute('aria-label', tip || 'Live Voice Assistant');
    }
    if (icon) {
      icon.setAttribute('data-lucide', iconName);
      icon.classList.toggle('animate-spin', mode === 'thinking');
    }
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

  function speakAndContinue(text, opts = {}) {
    if (!opts.alreadyLogged && voice.lastUserText) {
      state.messages.push({ id: 'v-u-' + Date.now(), role: 'user', content: voice.lastUserText });
      state.messages.push({ id: 'v-a-' + Date.now(), role: 'assistant', content: text, source: 'voice' });
      voice.lastUserText = '';
      renderMessages();
    }
    if (!voice.active) return;
    if (!state.ttsEnabled) {
      voice.busy = false;
      if (!voice.muted) scheduleListen(200);
      return;
    }
    setVoiceUi('speaking', 'Bol raha hoon...', 'Click: Chat kholo · ×: Band karo');
    speakText(text, () => {
      voice.busy = false;
      if (voice.active && !voice.muted) {
        scheduleListen(200);
      } else if (voice.active) {
        setVoiceUi('idle', 'Mic Paused', 'Click: Chat kholo · ×: Band karo');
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
        scheduleListen(220);
        return;
      }
      scheduleListen(450);
    };

    rec.onend = () => {
      if (voice.rec === rec) voice.rec = null;
      const spoken = finalText.trim();
      if (spoken && voice.active && !voice.busy) {
        handleVoiceCommand(spoken);
      } else if (voice.active && !voice.muted && !voice.busy && voice.mode !== 'speaking') {
        scheduleListen(200);
      }
    };

    try {
      rec.start();
    } catch (_) {
      scheduleListen(450);
    }
  }

  function extractVoiceSearchQuery(lower) {
    const cleaned = lower
      .replace(/\b(search|find|dhundo|dhund|dhundh|dikhao|batao|jobs?|openings?|vacancy|vacancies|fetch|karo|ke|liye|mere|mujhe|please|pls|chahiye|koi|acchi|nayi|latest|new|live|on|for|in|me|mein|par|pe|wale|wali|ka|ki)\b/g, ' ')
      .replace(/\b(linkedin|indeed|naukri|glassdoor|fresher|intern|remote)\b/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
    return cleaned || (document.getElementById('search-query')?.value || '');
  }

  function normVoiceKey(str) {
    return String(str || '').toLowerCase().replace(/[^a-z0-9]/g, '');
  }

  function findVoiceJobMatch(rawText, pool) {
    const list = Array.isArray(pool) ? pool : [];
    if (!list.length) return null;
    const lower = String(rawText || '').toLowerCase();
    // Ordinal shortcuts: pehli/first, doosri/second, teesri/third, top/best
    if (/\b(pehli|first|1st|top|best)\b/.test(lower)) return list[0];
    if (/\b(doosri|dusri|second|2nd)\b/.test(lower)) return list[1] || list[0];
    if (/\b(teesri|tisri|third|3rd)\b/.test(lower)) return list[2] || list[0];
    if (/\b(chauthi|fourth|4th)\b/.test(lower)) return list[3] || list[0];

    const stop = new Set([
      'job', 'jobs', 'ki', 'ka', 'ke', 'ko', 'me', 'mein', 'se', 'par', 'pe', 'the', 'this', 'that', 'ye', 'yeh', 'wali', 'wala',
      'delete', 'hata', 'hatao', 'remove', 'edit', 'modify', 'update', 'change', 'status', 'mark', 'save', 'saved', 'applied',
      'apply', 'interview', 'offer', 'rejected', 'reject', 'karo', 'krdo', 'kardo', 'do', 'dalo', 'daalo', 'rakho', 'set',
      'phone', 'number', 'num', 'whatsapp', 'mail', 'email', 'note', 'notes', 'reason', 'open', 'kholo', 'draft', 'mera', 'meri',
      'please', 'pls', 'abhi', 'from', 'tracker', 'list', 'for', 'to', 'as', 'in',
    ]);
    const tokens = lower.split(/[^a-z0-9]+/).filter((t) => t.length >= 2 && !stop.has(t));
    const compactRaw = normVoiceKey(lower);
    let best = null;
    let bestScore = 0;

    for (const job of list) {
      const compNorm = normVoiceKey(job.company);
      const titleNorm = normVoiceKey(job.title);
      const hay = `${job.company || ''} ${job.title || ''} ${job.job_location || ''} ${job.source || ''}`.toLowerCase();
      let score = 0;
      if (compNorm.length >= 3 && compactRaw.includes(compNorm)) score += 6;
      if (titleNorm.length >= 5 && compactRaw.includes(titleNorm)) score += 5;
      for (const tok of tokens) {
        if (hay.includes(tok)) score += 2;
        else if (tok.length >= 3 && (compNorm.includes(tok) || titleNorm.includes(tok))) score += 1.5;
      }
      if (score > bestScore) {
        bestScore = score;
        best = job;
      }
    }
    return bestScore >= 2 ? best : null;
  }

  function extractSpokenPhone(text) {
    const digits = String(text || '').replace(/\D/g, '');
    if (digits.length === 10 && /^[6-9]/.test(digits)) return `+91${digits}`;
    if (digits.length === 12 && digits.startsWith('91')) return `+${digits}`;
    if (digits.length >= 10 && digits.length <= 15) return `+${digits}`;
    return '';
  }

  function extractSpokenEmail(text) {
    const normalized = String(text || '')
      .replace(/\s+at\s+/gi, '@')
      .replace(/\s+dot\s+/gi, '.');
    const m = normalized.match(/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/);
    return m ? m[0].toLowerCase() : '';
  }

  function flashUpdatedField(el) {
    if (!el) return;
    el.classList.add('ring-2', 'ring-emerald-500');
    el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setTimeout(() => el.classList.remove('ring-2', 'ring-emerald-500'), 1800);
  }

  function extractMultiProfileUpdates(text) {
    const updates = [];
    const clauses = String(text || '')
      .split(/\s+(?:aur|and|,|&)\s+/i)
      .map((c) => c.trim())
      .filter(Boolean);
    const rules = [
      { id: 'prof-name', label: 'Naam', re: /\b(?:mera\s+naam|my\s+name|profile\s+name|naam|name)\s+(?:ko\s+|is\s+|hai\s+)?(.+)/i },
      { id: 'prof-role', label: 'Target role', re: /\b(?:target\s+role|mera\s+role|profile\s+role|role)\s+(?:ko\s+)?(.+)/i },
      { id: 'prof-loc', label: 'Location', re: /\b(?:profile\s+location|meri\s+location|preferred\s+location|location|city)\s+(?:ko\s+)?(.+)/i },
      { id: 'prof-skills', label: 'Skills', re: /\b(?:profile\s+skills|meri\s+skills|skills)\s+(?:me|mein|ko)?\s*(.+)/i },
      { id: 'prof-exp', label: 'Experience', re: /\b(?:profile\s+experience|experience|exp)\s+(?:ko\s+)?(.+)/i },
      { id: 'prof-ctc', label: 'Expected CTC', re: /\b(?:expected\s+ctc|profile\s+ctc|ctc)\s+(?:ko\s+)?(.+)/i },
      { id: 'prof-notice', label: 'Notice period', re: /\b(?:notice\s+period|notice)\s+(?:ko\s+)?(.+)/i },
      { id: 'prof-resume', label: 'Resume URL', re: /\b(?:resume\s+url|resume\s+link|resume)\s+(https?:\/\/\S+)/i },
      { id: 'prof-linkedin', label: 'LinkedIn URL', re: /\b(?:linkedin\s+url|linkedin\s+link|linkedin)\s+(https?:\/\/\S+)/i },
      { id: 'prof-portfolio', label: 'Portfolio URL', re: /\b(?:portfolio\s+url|github\s+url|portfolio|github)\s+(https?:\/\/\S+)/i },
      { id: 'prof-bio', label: 'Bio', re: /\b(?:bio|summary|about)\s+(.+)/i },
    ];
    const hasProfileHint = /\b(profile|mera naam|my name|meri location|meri skills|target role|notice period|expected ctc|resume link|linkedin url|portfolio url)\b/i.test(text);
    if (!hasProfileHint) return updates;

    for (const clause of clauses) {
      if (/\b(phone|number)\b/i.test(clause)) {
        const ph = extractSpokenPhone(clause);
        if (ph) {
          updates.push({ id: 'prof-phone', label: 'Phone', value: ph });
          continue;
        }
      }
      if (/\b(email|mail)\b/i.test(clause)) {
        const em = extractSpokenEmail(clause);
        if (em) {
          updates.push({ id: 'prof-email', label: 'Email', value: em });
          continue;
        }
      }
      for (const r of rules) {
        const m = clause.match(r.re);
        if (!m || !m[1]) continue;
        let val = m[1]
          .replace(/\b(?:set\s+karo|kar\s+do|karo|krdo|kardo|rakh\s+do|rakho|update\s+karo|save\s+karo|likh\s+do|likho|add\s+karo|daal\s+do|dalo|change\s+karo|me|mein)\b\s*$/gi, '')
          .replace(/^(?:is|hai|ko|:|=)\s+/i, '')
          .trim();
        if (val && !/\b(kholo|jao|jaa|open|show|dikhao|section|page|tab)\b/i.test(val)) {
          updates.push({ id: r.id, label: r.label, value: val });
          break;
        }
      }
    }
    return updates;
  }

  async function runPendingVoiceAction(action) {
    if (!action) return '';
    if (action.type === 'delete_job' && action.job) {
      try {
        await api(`/api/jobs/log/${encodeURIComponent(action.job.dedupe_key)}/`, { method: 'DELETE' });
        await loadTracker(false);
        const extra = action.job.n8n_row_id ? ' Note: ye n8n sheet mein bhi hai, sync hone par wapas aa sakti hai jab tak n8n se na hatao.' : '';
        return `${action.job.company} ki ${action.job.title} job delete kar di hai.${extra}`;
      } catch (err) {
        return `Delete nahi hua: ${err.message}`;
      }
    }
    if (action.type === 'clear_chat') {
      try {
        await api(`/api/assistant/chat/?sessionId=${encodeURIComponent(state.sessionId)}`, { method: 'DELETE' });
        state.messages = [];
        await loadChatHistory();
        return 'Chat history clear kar di hai.';
      } catch (err) {
        return `Chat clear nahi hui: ${err.message}`;
      }
    }
    return '';
  }

  async function executeSiteCommand(rawText, opts = {}) {
    const text = String(rawText || '').trim();
    if (!text) return { handled: false };
    const lower = text.toLowerCase();
    const ok = (reply, extra = {}) => ({ handled: true, reply, ...extra });
    const wantsPageOpen = /\b(page|tab|section|screen|kholo|khol|jao|jaa|jaye|jaaye|chalo|le\s*chalo)\b/.test(lower)
      || (/\bopen\b/.test(lower) && !/\b(mail|email|whatsapp|job)\b/.test(lower));
    const maybeSwitchTab = (tab) => {
      if (wantsPageOpen) switchTab(tab);
    };
    const jobCards = (list) => (Array.isArray(list) && list.length ? [{ type: 'job_picks', jobs: list.slice(0, 6) }] : []);
    const formatJobsBrief = (list, limit = 5) =>
      list.slice(0, limit).map((j, i) => {
        const em = safeApplyEmail(j.apply_email) || '';
        const ph = j.apply_phone || j.hr_phone || '';
        const contact = [em ? `✉️ ${em}` : '', ph ? `📱 ${ph}` : ''].filter(Boolean).join(' · ');
        return `${i + 1}. ${j.title} @ ${j.company} (${j.source})${contact ? ` — ${contact}` : ''}`;
      }).join('\n');
    const focusDiscoverGrid = () => {
      if (state.activeTab === 'discover') {
        setTimeout(() => {
          document.getElementById('discover-grid')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 60);
      }
    };

    // 0. Pending destructive confirmation (delete / clear chat)
    if (voice.pendingAction) {
      if (/\b(haan|han|haa|yes|yeah|confirm|pakka|kar do|kardo|krdo|ok|okay|delete karo|delete)\b/.test(lower)) {
        const act = voice.pendingAction;
        voice.pendingAction = null;
        return ok(await runPendingVoiceAction(act));
      }
      if (/\b(nahi|nahin|no|cancel|mat|ruko|chodo|rehne do)\b/.test(lower)) {
        voice.pendingAction = null;
        return ok('Cancel kar diya, kuch delete nahi hua.');
      }
      voice.pendingAction = null;
    }

    // 0B. Pending email draft confirmation via chat ("confirm send" / "haan bhej do")
    if (state.pendingEmailDraft) {
      const isConfirmSend = /^(?:(?:haan|han|haa|yes|yeah|ok|okay|pakka)\s+)?(?:confirm(?:\s*(?:and\s*)?send)?|send(?:\s*(?:it|karo|krdo|kardo|kar\s*do|mail|email))?|bhej(?:\s*do)?|mail\s*bhej(?:\s*do)?|email\s*bhej(?:\s*do)?)(?:\s+(?:please|pls))?[!.\s]*$/i.test(lower);
      if (isConfirmSend) {
        const pendingDraft = state.pendingEmailDraft;
        if (!pendingDraft.to || !pendingDraft.to.includes('@')) {
          openApplyModal({ ...(pendingDraft.job || {}), apply_email: '' }, pendingDraft.subject, pendingDraft.body);
          setTimeout(() => document.getElementById('apply-to')?.focus(), 80);
          return ok('Is job par recruiter email (`To`) abhi khaali hai — khule hue modal mein HR email daal kar **Confirm & Send Gmail** dabao (ya Official Apply Portal use karo).');
        }
        state.pendingEmailDraft = null;
        try {
          const res = await api('/api/apply/email/', {
            method: 'POST',
            body: JSON.stringify({
              to: pendingDraft.to,
              subject: pendingDraft.subject,
              body: pendingDraft.body,
              confirmed: true,
              job: pendingDraft.job || {},
            }),
          });
          if (res.sent || res.pendingApproval) {
            document.getElementById('apply-modal')?.classList.add('hidden');
            if (res.sent) await loadTracker(false);
            return ok(res.message || `Email ${pendingDraft.to} ko send ho gaya!`);
          }
          if (res.mailtoUrl) {
            openApplyModal({ ...(pendingDraft.job || {}), apply_email: pendingDraft.to }, pendingDraft.subject, pendingDraft.body);
            return ok(res.message || 'Direct Gmail connected nahi hai — Modal / Mail App se send karo.');
          }
          return ok(res.message || 'Email send nahi hua.');
        } catch (err) {
          return ok(`Email send error: ${err.message}`);
        }
      }
      if (/^(?:nahi|nahin|no|cancel|mat\s*bhejo|ruko|rehne\s*do)[!.\s]*$/i.test(lower)) {
        state.pendingEmailDraft = null;
        document.getElementById('apply-modal')?.classList.add('hidden');
        return ok('Email draft cancel kar diya — kuch send nahi hua.');
      }
      state.pendingEmailDraft = null;
    }

    // 1. Stop / close live voice or switch speaker / language
    if (opts.fromVoice && /^(stop|exit|bye|band karo|band kar|call kaato|chup|close voice|voice band|stop listening|interview band)\b|\b(band karo|call kaato|goodbye)\b/.test(lower)
      && !/\b(modal|popup|chat|drawer|glassdoor|indeed|naukri|linkedin|speaker)\b/.test(lower)) {
      const byeMsg = voice.interviewJob
        ? 'Mock interview complete! All the best — chat mein saare Q&A save hain.'
        : 'Theek hai, live voice mode band kar raha hoon. Jab zaroorat ho Live button daba dena!';
      voice.interviewJob = null;
      voice.interviewTurn = 0;
      return ok(byeMsg, { stopAfter: true });
    }
    if (/\b(speaker on|awaz on|awaaz on|unmute speaker|sound on)\b/.test(lower)) {
      setSpeakerEnabled(true);
      syncLiveUi();
      return ok('Speaker ON kar diya hai.');
    }
    if (/\b(speaker off|speaker band|mute speaker|awaz band|awaaz band|sound off)\b/.test(lower)) {
      setSpeakerEnabled(false);
      syncLiveUi();
      return ok('Speaker mute kar diya hai.');
    }
    if (/\b(english me|english mein|language english|switch to english)\b/.test(lower)) {
      voice.lang = 'en-IN';
      return ok('Voice language English India set kar di hai.');
    }
    if (/\b(hindi me|hindi mein|language hindi|switch to hindi)\b/.test(lower)) {
      voice.lang = 'hi-IN';
      return ok('Voice language Hindi set kar di hai.');
    }
    if (/\b(live on|live start|live chalu|start live)\b/.test(lower)) {
      startLiveVoice(opts.fromVoice === true);
      return ok('Live Voice ON kar diya hai — Mic aur Speaker dono active hain!');
    }
    if (/^(?:help|commands|voice commands|kya bol sakta)[!?.]*$/i.test(lower) || /\b(kya bol sakta|commands batao|voice commands)\b/.test(lower)) {
      return ok('Puri site voice ya chat se chala sakte ho: "Profile section me jaa aur mera naam Rahul aur location Una set karo", "HR jobs Delhi dhundo", "Sirf LinkedIn", "Kanban kholo", "Scalewave ka status interview karo", "Scalewave delete karo", "Mock interview", "Match check", ya "Speaker on/off".');
    }

    // 2. Active Job-Specific Mock Interview Mode (voice only)
    if (opts.fromVoice && voice.interviewJob) {
      try {
        const res = await api('/api/assistant/voice/', {
          method: 'POST',
          body: JSON.stringify({
            message: text,
            sessionId: `mock-${voice.interviewJob.dedupe_key.slice(0, 28)}`,
            mode: 'mock_interview',
            lang: voice.lang,
            job: voice.interviewJob,
            turnIndex: voice.interviewTurn,
          }),
        });
        voice.interviewTurn += 1;
        return ok(res.reply || 'Good answer! Next: is role ke liye apni top strength batao.');
      } catch (err) {
        return ok(`Network issue: ${err.message}`);
      }
    }

    // 3. Compound Profile updates (only switches to Profile tab if user asked to open a page/section!)
    const profUpdates = extractMultiProfileUpdates(text);
    if (profUpdates.length > 0) {
      maybeSwitchTab('profile');
      for (const u of profUpdates) {
        const el = document.getElementById(u.id);
        if (el) {
          el.value = u.value;
          flashUpdatedField(el);
        }
      }
      await saveProfile();
      const summary = profUpdates.map((u) => `${u.label}: "${u.value}"`).join(', ');
      return ok(`Profile update karke save kar diya — ${summary}.`);
    }

    // 4. Pro Feature Shortcuts (Kanban / List / Mock Interview / Match JD)
    if (/\b(kanban|board view|kanban board)\b/.test(lower)) {
      maybeSwitchTab('tracker');
      state.trackerView = 'kanban';
      renderTracker();
      return ok('Kanban board view set kar diya hai.');
    }
    if (/\b(list view|table view)\b/.test(lower)) {
      maybeSwitchTab('tracker');
      state.trackerView = 'list';
      renderTracker();
      return ok('Tracker list view set kar diya hai.');
    }
    if (/\b(mock interview|practice interview|interview start|interview lo)\b/.test(lower)) {
      const pool = state.activeTab === 'tracker' ? state.tracked : [...state.lastRenderedJobs, ...state.tracked];
      const target = findVoiceJobMatch(lower, pool) || pool[0];
      if (target) {
        startMockInterview(target);
        return ok(`${target.company} (${target.title}) ka Mock Interview start kar diya hai!`, { skipLog: true, skipSpeak: true });
      }
    }
    if (/\b(match check|match jd|ats score|resume match|cover letter)\b/.test(lower)) {
      const pool = state.activeTab === 'tracker' ? state.tracked : [...state.lastRenderedJobs, ...state.tracked];
      const target = findVoiceJobMatch(lower, pool) || pool[0];
      if (target) {
        await openMatchModal(target, false);
        return ok(`${target.company} ki ${target.title} job ka ATS Match khol diya hai.`);
      }
    }

    // 5. Scroll / Modals / Theme
    if (/\b(scroll down|neeche scroll|niche scroll|neeche jao|niche jao|scroll niche)\b/.test(lower)) {
      window.scrollBy({ top: 520, behavior: 'smooth' });
      return ok('Neeche scroll kar diya.');
    }
    if (/\b(scroll up|upar scroll|upar jao|scroll upar)\b/.test(lower)) {
      window.scrollBy({ top: -520, behavior: 'smooth' });
      return ok('Upar scroll kar diya.');
    }
    if (/\b(top pe|sabse upar|go to top|back to top)\b/.test(lower)) {
      window.scrollTo({ top: 0, behavior: 'smooth' });
      return ok('Sabse upar le aaya hoon.');
    }
    if (/\b(bottom pe|sabse niche|sabse neeche|go to bottom)\b/.test(lower)) {
      window.scrollTo({ top: document.documentElement.scrollHeight, behavior: 'smooth' });
      return ok('Sabse neeche le aaya hoon.');
    }
    if (/\b(modal band|popup band|close modal|add modal band|form band)\b/.test(lower)) {
      document.getElementById('add-modal')?.classList.add('hidden');
      document.getElementById('apply-modal')?.classList.add('hidden');
      document.getElementById('match-modal')?.classList.add('hidden');
      document.getElementById('auth-modal')?.classList.add('hidden');
      return ok('Window band kar di hai.');
    }
    if (/\b(chat band|drawer band|icon mode|popup chhupao|close chat)\b/.test(lower)) {
      closeDrawer();
      return ok('Chat chhupa di hai, ab icon mode ON hai.');
    }
    if (/\b(dark mode|night mode|dark theme|black mode)\b/.test(lower)) {
      document.documentElement.classList.add('dark');
      localStorage.setItem('jd_theme', 'dark');
      refreshIcons();
      return ok('Dark mode on kar diya hai.');
    }
    if (/\b(light mode|day mode|white mode|light theme)\b/.test(lower)) {
      document.documentElement.classList.remove('dark');
      localStorage.setItem('jd_theme', 'light');
      refreshIcons();
      return ok('Light mode on kar diya hai.');
    }

    // 6. Clear chat (safety-confirmed)
    if (/\b(clear chat|chat clear|history delete|chat delete|chat saaf)\b/.test(lower)) {
      voice.pendingAction = { type: 'clear_chat' };
      return ok('Pakka poori chat history clear karoon? "Haan" bolo/likho confirm karne ke liye, ya "Nahi" cancel ke liye.');
    }

    // 7. Delete job (safety-confirmed)
    if (/\b(delete|hata do|hatao|remove|mita do)\b/.test(lower) && !/\b(linkedin|indeed|naukri|glassdoor|filter|chat|history)\b/.test(lower)) {
      const target = findVoiceJobMatch(lower, state.tracked);
      if (!target) {
        return ok('Kaunsi job delete karni hai? Company ka naam bolo, jaise "Scalewave delete karo".');
      }
      voice.pendingAction = { type: 'delete_job', job: target };
      return ok(`Pakka ${target.company} ki ${target.title} job delete karoon? "Haan" bolo/likho confirm karne ke liye, ya "Nahi" cancel ke liye.`);
    }

    // 8. Modify / Update a tracked job
    const statusMap = { applied: 'applied', interview: 'interview', offer: 'offer', rejected: 'rejected', reject: 'rejected', saved: 'saved', save: 'saved' };
    const statusMatch = lower.match(/\b(status|mark|karo|krdo|kardo)\b/) && lower.match(/\b(applied|interview|offer|rejected|reject|saved)\b/);
    if (statusMatch && !/\b(dikhao|filter|page|tab)\b/.test(lower)) {
      const newStatus = statusMap[statusMatch[1]];
      const pool = state.activeTab === 'discover' ? [...state.tracked, ...state.lastRenderedJobs] : state.tracked;
      const target = findVoiceJobMatch(lower, pool);
      if (target) {
        await saveJob(target, newStatus);
        return ok(`${target.company} ki job ka status "${newStatus}" update kar diya hai.`);
      }
      return ok('Kaunsi job ka status badalna hai? Company ka naam bolo.');
    }
    if (/\b(phone|number)\b/.test(lower) && /\b(update|change|set|add|daalo|dalo|karo|krdo|kardo)\b/.test(lower) && !/\b(only phone|filter|profile)\b/.test(lower)) {
      const ph = extractSpokenPhone(text);
      const target = findVoiceJobMatch(lower, state.tracked);
      if (ph && target) {
        await saveJob({ ...target, apply_phone: ph }, target.status || 'saved');
        return ok(`${target.company} mein WhatsApp number ${ph} save kar diya hai.`);
      }
    }
    if (/\b(email|mail)\b/.test(lower) && /\b(update|change|set|add|daalo|dalo|karo|krdo|kardo)\b/.test(lower) && !/\b(only email|filter|profile|draft|bhejo|send)\b/.test(lower)) {
      const em = extractSpokenEmail(text);
      const target = findVoiceJobMatch(lower, state.tracked);
      if (em && target) {
        await saveJob({ ...target, apply_email: em }, target.status || 'saved');
        return ok(`${target.company} mein email ${em} save kar diya hai.`);
      }
    }
    if (/\bnote\b/.test(lower) && /\b(add|update|set|daalo|dalo|rakho|likho|karo)\b/.test(lower)) {
      const target = findVoiceJobMatch(lower, state.tracked);
      const notePart = text.split(/\bnote\b/i)[1]?.replace(/\b(add|update|set|daalo|dalo|rakho|likho|karo|krdo|kardo)\b$/gi, '').trim();
      if (target && notePart) {
        await saveJob({ ...target, reason: notePart }, target.status || 'saved');
        return ok(`${target.company} ka note update kar diya: ${notePart}`);
      }
    }
    if (/\b(edit karo|modify karo|edit job|open edit)\b/.test(lower)) {
      const target = findVoiceJobMatch(lower, state.tracked);
      if (target) {
        openAddModal(target);
        return ok(`${target.company} ka edit form khol diya hai.`);
      }
    }

    // 9. Save / Form submit / Mail / WhatsApp
    if (/\b(save karo|bookmark karo|tracker me daalo|tracker mein daalo)\b/.test(lower) && !/\b(profile|form)\b/.test(lower)) {
      const pool = state.lastRenderedJobs.length ? state.lastRenderedJobs : state.discovered;
      const target = findVoiceJobMatch(lower, pool);
      if (target) {
        await saveJob(target, 'saved');
        return ok(`${target.company} ki ${target.title} job save kar di hai.`);
      }
      return ok('Kaunsi job save karni hai? Pehle search karo ya company ka naam bolo.');
    }
    if (/\b(form save|form submit|submit karo|job save karo)\b/.test(lower) && !document.getElementById('add-modal')?.classList.contains('hidden')) {
      document.getElementById('add-job-form')?.requestSubmit();
      return ok('Form submit kar diya hai.');
    }
    // Mail/draft/apply commands route to backend /api/assistant/chat/ for persisted cards + email prioritization + modal open.
    if (/\b(whatsapp kholo|whatsapp msg|whatsapp message)\b/.test(lower) && !/\b(queue|tab|page|all|sabko|list)\b/.test(lower)) {
      const pool = state.activeTab === 'tracker' ? state.tracked : [...state.tracked, ...state.lastRenderedJobs];
      const target = findVoiceJobMatch(lower, pool.filter((j) => Boolean(j.apply_phone)));
      if (target) {
        const draft = buildDraft(target);
        const wa = buildWaUrl(target.apply_phone, draft.waBody);
        if (wa) {
          window.open(wa, '_blank', 'noopener,noreferrer');
          return ok(`${target.company} ke WhatsApp par ready message khol diya hai.`);
        }
      }
    }

    // 10. Sync / Export / Add Modal / Live Gmail Sync
    if (/\b(export csv|download csv|csv download)\b/.test(lower)) {
      if (!requireAuth('Tracker CSV download karne ke liye pehle Login karein.')) {
        return ok('CSV export karne ke liye pehle Login ya Free Register karein.');
      }
      window.location.href = '/api/jobs/export/';
      return ok('Job tracker ki CSV file download ho rahi hai.');
    }
    const wantsShowExistingGmail = /\b(from gmail|gmail jobs|gmail wale|gmail wali|gmail alerts?|sirf gmail|only gmail)\b/.test(lower)
      || (/\bgmail\s+se\b/.test(lower) && /\b(dikhao|dikhana|dikha|show|filter|whi|wohi|aayi|aye)\b/.test(lower) && !/\b(nayi|new|taaza|fresh|sync|pull)\b/.test(lower));
    if (!wantsShowExistingGmail && (/\b(sync gmail|gmail sync|refresh gmail|check gmail|nayi mail)\b/.test(lower) || (/\b(gmail|mail|email)\b/.test(lower) && /\b(nikal\w*|fetch|sync|laao|lao|check|refresh|pull)\b/.test(lower) && !/\b(draft|send|bhejo|filter|dikhao|dikhana|dikha|sirf|only email|jisme|jinme|kisme|kinme)\b/.test(lower)))) {
      if (!requireAuth('Apne Gmail se nayi jobs fetch karne ke liye pehle Login ya Register karein.')) {
        return ok('Gmail alerts sync karne ke liye pehle Login ya Register karein aur Profile mein apna Gmail connect karein.');
      }
      const spokenPlatforms = Array.from(new Set(lower.replace(/\blinkdin\b/g, 'linkedin').replace(/\bnoukri\b/g, 'naukri').replace(/\bindeen\b/g, 'indeed').replace(/\bglassdo+r\b/g, 'glassdoor').match(/\b(linkedin|indeed|naukri|glassdoor|internshala|wellfound|cutshort|instahyre|foundit|remotive|remoteok|jobicy|arbeitnow|himalayas|greenhouse|lever|ashby)\b/g) || []));
      maybeSwitchTab('discover');
      const syncRes = await loadTracker(true, true);
      if (spokenPlatforms.length) setSelectedPlatforms(spokenPlatforms);
      const srcEl = document.getElementById('filter-source');
      if (srcEl) srcEl.value = 'from_gmail';
      await searchJobs(null, false, { deep: true });
      const gmailList = state.lastRenderedJobs.length ? state.lastRenderedJobs : getCombinedJobPool().filter((j) => isFromGmailJob(j));
      const gmailCnt = getCombinedJobPool().filter((j) => isFromGmailJob(j)).length;
      state.lastIntent = 'from_gmail';
      focusDiscoverGrid();
      if (!state.auth.isOwner && !state.emailAccount?.connected) {
        return ok(
          'Apna personal Gmail connect karne ke liye Profile -> My Gmail Access mein jaao (Google OAuth ya 16-digit App Password).',
        );
      }
      if (!syncRes.synced && syncRes.syncError) {
        return ok(
          `⚠️ Live Gmail sync abhi offline hai (${syncRes.syncError}). Local DB me ${gmailCnt} From Gmail job(s) hain.`,
          { cards: jobCards(gmailList) },
        );
      }
      return ok(
        `Gmail Alerts sync complete! ${gmailCnt} From Gmail job(s) ready hain${state.lastRenderedJobs.length ? `:\n${formatJobsBrief(state.lastRenderedJobs)}` : '.'}`,
        { cards: jobCards(gmailList) },
      );
    }
    if (/\b(sync n8n|sync karo|n8n sync|tracker sync)\b/.test(lower)) {
      if (!requireAuth('Tracker sync karne ke liye pehle Login karein.')) {
        return ok('Tracker sync ke liye pehle Login karein.');
      }
      const syncRes = await loadTracker(true, false);
      await searchJobs(null, false, { deep: true });
      if (!syncRes.synced && (!state.status?.n8nConfigured || syncRes.syncError)) {
        return ok(`⚠️ Live sync abhi connected nahi hai${syncRes.syncError ? ` (${syncRes.syncError})` : ''}. Aapke private workspace me ${state.counts.total || 0} jobs hain.`);
      }
      return ok(`Sync ho gaya! Total ${state.counts.total || 0} jobs hain.`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(refresh live|live refresh|fresh jobs|cache clear|bypass cache)\b/.test(lower)) {
      if (!requireAuth('Deep live refresh ke liye pehle Login karein.', () => searchJobs(null, true, { deep: true }))) {
        return ok('Deep live refresh ke liye pehle Login ya Register karein.');
      }
      maybeSwitchTab('discover');
      await searchJobs(null, true, { deep: true });
      focusDiscoverGrid();
      return ok(`Live APIs fresh refresh kar di hain! ${state.lastRenderedJobs.length} jobs mili:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(paste jd|add job|naya job|job add)\b/.test(lower)) {
      openAddModal();
      return ok('Add Job window khol di hai. Post paste kar do!');
    }

    // 11. Tracker status filter & "From Gmail" filter
    if (wantsShowExistingGmail && /\b(dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|open|batao|list|whi|wohi|sirf|only|jo)\b/.test(lower)) {
      if (/\btracker\b/.test(lower) || (!wantsPageOpen && state.activeTab === 'tracker')) {
        maybeSwitchTab('tracker');
        const sel = document.getElementById('tracker-status-filter');
        if (sel) sel.value = 'from_gmail';
        renderTracker();
        state.lastIntent = 'tracker';
        const gmTracked = state.tracked.filter((t) => isFromGmailJob(t));
        return ok(
          gmTracked.length
            ? `Tracker mein "From Gmail" wali ${gmTracked.length} jobs:\n${formatJobsBrief(gmTracked)}`
            : 'Tracker mein abhi From Gmail alerts 0 hain.',
          { cards: jobCards(gmTracked) },
        );
      }
      maybeSwitchTab('discover');
      if (!state.selectedPlatforms.length) setSelectedPlatforms([...CORE_PLATFORMS]);
      renderSourceFilters();
      const srcEl = document.getElementById('filter-source');
      if (srcEl) srcEl.value = 'from_gmail';
      renderDiscovered();
      state.lastIntent = 'from_gmail';
      focusDiscoverGrid();
      const cnt = state.lastRenderedJobs.length;
      return ok(
        cnt
          ? `"From Gmail" tag wali ${cnt} jobs mili (main portal tags ke saath):\n${formatJobsBrief(state.lastRenderedJobs)}`
          : (state.status?.n8nConfigured
            ? 'Abhi screen par From Gmail jobs 0 hain. "Gmail se nayi jobs nikalo" try karo.'
            : 'Abhi local DB mein 0 From Gmail jobs hain kyunki .env mein N8N_JOB_DHUNDO_API_KEY active nahi hai.'),
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }
    const trackerFiltMatch = lower.match(/\b(applied|interview|offer|rejected|followup|follow-up|with phone)\b/);
    if (trackerFiltMatch && /\b(dikhao|dikhana|dikha|show|filter|list|tracker|sirf|only|whi|wohi)\b/.test(lower) && !/\b(status|mark|delete)\b/.test(lower)) {
      const key = trackerFiltMatch[1].replace('-', '_');
      const map = { applied: 'applied', interview: 'interview', offer: 'offer', rejected: 'rejected', followup: 'followup_due', follow_up: 'followup_due', 'with phone': 'with_phone' };
      maybeSwitchTab('tracker');
      const mapped = map[key] || 'all';
      const sel = document.getElementById('tracker-status-filter');
      if (sel) sel.value = mapped;
      renderTracker();
      const matchedRows = state.tracked.filter((j) => (mapped === 'with_phone' ? Boolean(cleanWaDigits(j.apply_phone)) : mapped === 'followup_due' ? Boolean(j.followup_due && j.followup_due <= state.today) : j.status === mapped));
      return ok(
        matchedRows.length
          ? `Tracker "${key}" (${matchedRows.length} jobs):\n${formatJobsBrief(matchedRows)}`
          : `Tracker mein "${key}" status wali 0 jobs hain.`,
        { cards: jobCards(matchedRows) },
      );
    }

    // 12. Discover filters, 3-col presets, popover toggle & multi-platform control
    if (/\b(platform|filter)\b/.test(lower) && /\b(popup|menu|popover|list)\b/.test(lower)) {
      const pop = document.getElementById('platforms-popover');
      const btn = document.getElementById('btn-platforms-popover');
      const wantClose = /\b(band|close|hide|chhupao)\b/.test(lower);
      if (pop && btn) {
        if (!wantClose) switchTab('discover');
        pop.classList.toggle('hidden', wantClose);
        btn.setAttribute('aria-expanded', wantClose ? 'false' : 'true');
        return ok(wantClose ? 'Platforms filter popover band kar diya hai.' : 'Saare 18 platforms ka categorized filter khol diya hai.');
      }
    }
    const wantsAnyContact = /\b(any contact|has contact|contact ho|mail ya number|email ya phone|phone ya email)\b/.test(lower)
      && /\b(sirf|only|jisme|jinme|kisme|kinme|isme\s*se|inme\s*se|dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|whi|wohi|wo|hai|batao)\b/.test(lower);
    if (wantsAnyContact) {
      maybeSwitchTab('discover');
      if (!state.selectedPlatforms.length) setSelectedPlatforms([...CORE_PLATFORMS]);
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'any';
      renderDiscovered();
      if (!state.lastRenderedJobs.length && state.selectedPlatforms.length < CORE_PLATFORMS.length) {
        setSelectedPlatforms([...CORE_PLATFORMS]);
        renderDiscovered();
      }
      state.lastIntent = 'any_contact';
      focusDiscoverGrid();
      return ok(
        `Contact (Email ya Phone) wali ${state.lastRenderedJobs.length} jobs mili:\n${formatJobsBrief(state.lastRenderedJobs)}`,
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }
    const wantsPhoneFilter = /\b(phones?|numbers?|mobiles?|whatsapp|wa)\b/.test(lower)
      && /\b(sirf|only|jisme|jinme|kisme|kinme|kis\s*me|kin\s*me|isme\s*se|inme\s*se|kaunsi|kaunse|kon\s*si|kon\s*se|konsi|konse|dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|whi|wohi|wo|wale|wali|batao|bata|list|check|hai|h)\b/.test(lower)
      && !/\b(bhejo|send|msg|message|call|update|add|daalo|dalo|set|profile|queue|tab|page)\b/.test(lower);
    if (wantsPhoneFilter) {
      if (/\btracker\b/.test(lower) || (!wantsPageOpen && state.activeTab === 'tracker')) {
        maybeSwitchTab('tracker');
        const tSel = document.getElementById('tracker-status-filter');
        if (tSel) tSel.value = 'with_phone';
        renderTracker();
        state.lastIntent = 'tracker';
        const phoneTracked = state.tracked.filter((j) => cleanWaDigits(j.apply_phone));
        return ok(
          phoneTracked.length
            ? `Tracker mein phone number wali ${phoneTracked.length} jobs:\n${formatJobsBrief(phoneTracked)}`
            : 'Tracker mein abhi phone number wali koi job nahi hai.',
          { cards: jobCards(phoneTracked) },
        );
      }
      maybeSwitchTab('discover');
      if (!state.selectedPlatforms.length) setSelectedPlatforms([...CORE_PLATFORMS]);
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'phone';
      renderDiscovered();
      if (!state.lastRenderedJobs.length && state.selectedPlatforms.length < CORE_PLATFORMS.length) {
        setSelectedPlatforms([...CORE_PLATFORMS]);
        renderDiscovered();
      }
      state.lastIntent = 'phone_only';
      focusDiscoverGrid();
      const cnt = state.lastRenderedJobs.length;
      return ok(
        cnt
          ? `Phone/WhatsApp number wali ${cnt} jobs mili:\n${formatJobsBrief(state.lastRenderedJobs)}`
          : 'Abhi loaded jobs mein phone number wali 0 jobs mili. Paste JD se phone number wala post add karo!',
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }
    const wantsMailFilter = /\b(e?-?mails?|mail\s*ids?|hr\s*e?-?mails?)\b/.test(lower)
      && /\b(sirf|only|jisme|jinme|kisme|kinme|kis\s*me|kin\s*me|isme\s*se|inme\s*se|kaunsi|kaunse|kon\s*si|kon\s*se|konsi|konse|dikhao|dikhana|dikha|show|filter|karo|krdo|kardo|whi|wohi|wo|wale|wali|batao|bata|list|check|hai|h)\b/.test(lower)
      && !/\b(bhej\w*|send\w*|draft\w*|apply|likh\w*|paste|update|add|daal\w*|dal\w*|set|profile|gmail\s+se|from\s+gmail|krwa\w*|karwa\w*|khol\w*|open|pehli|first|1st|doosri|dusri|second|2nd|teesri|third|3rd|best|top|is\s+job|ye\s+job|search|dhund\w*|nikal\w*|pata|find|company|info|contact)\b|(?:ko|par|pe)\s+e?-?mail/.test(lower);
    if (wantsMailFilter) {
      if (/\btracker\b/.test(lower) || (!wantsPageOpen && state.activeTab === 'tracker')) {
        maybeSwitchTab('tracker');
        const tSel = document.getElementById('tracker-status-filter');
        if (tSel) tSel.value = 'with_email';
        renderTracker();
        state.lastIntent = 'tracker';
        const mailTracked = state.tracked.filter((j) => Boolean(safeApplyEmail(j.apply_email)));
        return ok(
          mailTracked.length
            ? `Tracker mein email wali ${mailTracked.length} jobs:\n${formatJobsBrief(mailTracked)}`
            : 'Tracker mein abhi direct email wali koi job nahi hai.',
          { cards: jobCards(mailTracked) },
        );
      }
      maybeSwitchTab('discover');
      if (!state.selectedPlatforms.length) setSelectedPlatforms([...CORE_PLATFORMS]);
      const sel = document.getElementById('filter-contact');
      if (sel) sel.value = 'email';
      renderDiscovered();
      if (!state.lastRenderedJobs.length && state.selectedPlatforms.length < CORE_PLATFORMS.length) {
        setSelectedPlatforms([...CORE_PLATFORMS]);
        renderDiscovered();
      }
      const cnt = state.lastRenderedJobs.length;
      state.lastIntent = 'email_only';
      focusDiscoverGrid();
      return ok(
        cnt
          ? `Direct recruiter email wali ${cnt} jobs hain (Mail button se 1-click mail bhej sakte ho):\n${formatJobsBrief(state.lastRenderedJobs)}`
          : 'Abhi loaded jobs mein direct recruiter email wali 0 jobs dikh rahi hain (Paste JD ya Gmail Sync try karo).',
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }
    if (/\b(big 4|top 4|major portals)\b/.test(lower)) {
      maybeSwitchTab('discover');
      setSelectedPlatforms([...TOP4_PLATFORMS], { scroll: wantsPageOpen });
      state.lastIntent = 'discover';
      return ok(`Big 4 portals (LinkedIn, Indeed, Naukri, Glassdoor) — ${state.lastRenderedJobs.length} jobs:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(startups?|startup jobs|startups and intern|internshala group)\b/.test(lower) && /\b(dikhao|dikhana|select|filter|karo|show|open)\b/.test(lower)) {
      maybeSwitchTab('discover');
      setSelectedPlatforms([...STARTUP_PLATFORMS], { scroll: wantsPageOpen });
      state.lastIntent = 'discover';
      return ok(`Startups & Mail group — ${state.lastRenderedJobs.length} jobs:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(remote and ats|remote & ats|ats boards|remote platforms)\b/.test(lower)) {
      maybeSwitchTab('discover');
      setSelectedPlatforms([...REMOTE_ATS_PLATFORMS], { scroll: wantsPageOpen });
      state.lastIntent = 'discover';
      return ok(`Live Remote & ATS boards — ${state.lastRenderedJobs.length} jobs:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(all contacts|filter hatao|saari jobs dikhao|reset filter|reset all|all 18|all platforms|saare platforms|saari platforms)\b/.test(lower)) {
      maybeSwitchTab('discover');
      const sel = document.getElementById('filter-contact');
      const srcSel = document.getElementById('filter-source');
      const qInp = document.getElementById('search-query');
      if (sel) sel.value = 'all';
      if (srcSel) srcSel.value = 'all';
      const hadQuery = Boolean(state.lastQuery);
      if (qInp) qInp.value = '';
      setSelectedPlatforms([...CORE_PLATFORMS]);
      if (hadQuery) await searchJobs();
      state.lastIntent = 'discover';
      focusDiscoverGrid();
      return ok(`Saare filters reset aur sabhi 18 platforms select kar diye hain (${state.lastRenderedJobs.length} jobs).`, { cards: jobCards(state.lastRenderedJobs) });
    }
    const normalizedLowerPlatforms = lower.replace(/\blinkdin\b/g, 'linkedin').replace(/\bnoukri\b/g, 'naukri').replace(/\bindeen\b/g, 'indeed').replace(/\bglassdo+r\b/g, 'glassdoor');
    const voicePlatformMatches = normalizedLowerPlatforms.match(/\b(linkedin|indeed|naukri|glassdoor|internshala|wellfound|cutshort|instahyre|foundit|gmail|remotive|remoteok|jobicy|arbeitnow|himalayas|greenhouse|lever|ashby)\b/g);
    if (voicePlatformMatches && !/\b(post|whatsapp|paste|dhundo|dhundh|search|find|fetch|nikalo)\b/.test(lower)) {
      const uniqueKeys = Array.from(new Set(voicePlatformMatches));
      const labels = uniqueKeys.map((k) => k[0].toUpperCase() + k.slice(1)).join(', ');
      maybeSwitchTab('discover');
      state.lastIntent = 'discover';
      if (/\b(hide|hatao|remove|band|off)\b/.test(lower)) {
        setSelectedPlatforms(state.selectedPlatforms.filter((k) => !uniqueKeys.includes(k)), { scroll: wantsPageOpen });
        return ok(`${labels} hide kar diya hai.`);
      }
      if (/\b(add|bhi|plus|jodo|on|also)\b/.test(lower)) {
        setSelectedPlatforms(Array.from(new Set([...state.selectedPlatforms, ...uniqueKeys])), { scroll: wantsPageOpen });
        return ok(`${labels} bhi select kar diya hai (${state.lastRenderedJobs.length} jobs).`, { cards: jobCards(state.lastRenderedJobs) });
      }
      setSelectedPlatforms(uniqueKeys, { scroll: wantsPageOpen });
      const cnt = state.lastRenderedJobs.length;
      return ok(
        cnt ? `${labels} ki ${cnt} jobs:\n${formatJobsBrief(state.lastRenderedJobs)}` : `Abhi ${labels} par koi saved ya live job nahi mili.`,
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }
    if (/\b(newest|latest jobs|nayi jobs|new jobs)\b/.test(lower) && !/\b(dhundo|search|find)\b/.test(lower)) {
      maybeSwitchTab('discover');
      const s = document.getElementById('sort-jobs');
      if (s) s.value = 'newest';
      renderDiscovered();
      return ok(`Sabse nayi jobs:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }
    if (/\b(best match|sort score)\b/.test(lower)) {
      maybeSwitchTab('discover');
      const s = document.getElementById('sort-jobs');
      if (s) s.value = 'score';
      renderDiscovered();
      return ok(`Best match jobs:\n${formatJobsBrief(state.lastRenderedJobs)}`, { cards: jobCards(state.lastRenderedJobs) });
    }

    // 13. Explicit Navigation (only switches tab when user asks to open/go to a page/section/tab!)
    if (/\b(whatsapp queue|whatsapp tab|whatsapp page|whatsapp kholo|whatsapp section)\b/.test(lower) || (/\bwhatsapp\b/.test(lower) && wantsPageOpen && !/\b(msg|message|bhejo)\b/.test(lower))) {
      await loadWhatsAppQueue();
      if (wantsPageOpen) {
        switchTab('whatsapp');
        return ok(`WhatsApp Queue khol di hai. ${state.waQueue.ready?.length || 0} ready hain.`);
      }
      return ok(`WhatsApp Queue mein ${state.waQueue.ready?.length || 0} ready aur ${state.waQueue.skipped?.length || 0} skipped jobs hain.`);
    }
    if (/\b(tracker|saved jobs|applied jobs|follow ?up)\b/.test(lower) && wantsPageOpen && !/\b(whatsapp|apply karo|email)\b/.test(lower)) {
      switchTab('tracker');
      await loadTracker(false);
      return ok(`Job Tracker khol diya hai. Total ${state.counts.total || 0} jobs hain, ${state.counts.applied || 0} applied.`);
    }
    if (/\b(profile|settings)\b/.test(lower) && wantsPageOpen) {
      switchTab('profile');
      return ok('Profile section khol diya hai! Ab bolo kya update karna hai (jaise "mera naam Satish aur location Una set karo").');
    }
    if (/\b(discover|home|jobs page|discover page|discover section)\b/.test(lower) && wantsPageOpen) {
      switchTab('discover');
      return ok('Discover Jobs page khol diya hai.');
    }
    if (/\b(chat kholo|assistant page|full chat)\b/.test(lower)) {
      switchTab('assistant');
      return ok('Full AI Assistant chat khol diya hai.');
    }
    if (/\b(assistant kholo|popup kholo)\b/.test(lower)) {
      openDrawer();
      return ok('Assistant chat khol di hai.');
    }

    // 14. Live search for ANY job role / industry + optional any of 18 platforms + city/remote
    const isContactLookupCmd = /\b(?:hr|company|recruiter)\s*(?:ki|ka|ke)?\s*(?:e?-?mail|mail|contact|number|phone)\b|\b(?:e?-?mail|contact|number|phone)\s*(?:id\s*)?(?:dhund\w*|search|nikal\w*|find|pata)\b/.test(lower);
    if (/\b(dhundo|dhundh|search|find|fetch|nikalo)\b/.test(lower) && !isContactLookupCmd) {
      const spokenPlatforms = Array.from(new Set(lower.match(/\b(linkedin|indeed|naukri|glassdoor|internshala|wellfound|cutshort|instahyre|foundit|gmail|remotive|remoteok|jobicy|arbeitnow|himalayas|greenhouse|lever|ashby)\b/g) || []));
      const locMatch = lower.match(/\b(?:in|me|mein)\s+(delhi|mumbai|pune|noida|gurgaon|gurugram|bangalore|bengaluru|hyderabad|chennai|kolkata|chandigarh|mohali|jaipur|ahmedabad|himachal|una|remote|india)\b/)
        || lower.match(/\b(delhi|mumbai|pune|noida|gurgaon|gurugram|bangalore|bengaluru|hyderabad|chennai|kolkata|chandigarh|mohali|jaipur|ahmedabad|himachal|una|remote)\b/);
      const q = extractVoiceSearchQuery(lower)
        .replace(/\b(delhi|mumbai|pune|noida|gurgaon|gurugram|bangalore|bengaluru|hyderabad|chennai|kolkata|chandigarh|mohali|jaipur|ahmedabad|himachal|una)\b/g, ' ')
        .replace(/\s+/g, ' ')
        .trim();
      maybeSwitchTab('discover');
      if (spokenPlatforms.length) setSelectedPlatforms(spokenPlatforms);
      const inp = document.getElementById('search-query');
      if (inp && q) inp.value = q;
      const locInp = document.getElementById('search-location');
      if (locInp && locMatch) locInp.value = locMatch[1][0].toUpperCase() + locMatch[1].slice(1);
      const fresher = document.getElementById('search-fresher');
      if (fresher) fresher.checked = /\b(fresher|intern|entry)\b/.test(lower);
      await searchJobs();
      const cnt = state.lastRenderedJobs.length;
      const top = state.lastRenderedJobs[0];
      state.lastIntent = 'discover';
      focusDiscoverGrid();
      return ok(
        top ? `${q || 'jobs'} ke liye ${cnt} jobs mil gayi! Top picks:\n${formatJobsBrief(state.lastRenderedJobs)}` : `${q || 'jobs'} ke liye abhi selected platforms par koi job nahi mili.`,
        { cards: jobCards(state.lastRenderedJobs) },
      );
    }

    // 15. Short conversational follow-ups ("dikhana", "dikhao", "dikha do", "show", "batao", "kaunsi hai")
    const isShortFollowUp = /^(please\s+|ab\s+|vo\s+|wo\s+|ye\s+|inhe\s+|unko\s+|unhe\s+|mujhe\s+|zara\s+|jra\s+)?(dikhana|dikha\s*do|dikha\s*de|dikhao(\s+na)?|show(\s+(me|them|all|it))?|batao|bata\s*do|kaunsi(\s+hai|\s+hain)?|kaha(\s+hai|\s+hain)?|kidhar(\s+hai|\s+hain)?|open(\s+it)?)$/i.test(lower);
    if (isShortFollowUp) {
      if (state.lastIntent === 'tracker') {
        renderTracker();
        return ok(`Tracker ki ${state.tracked.length} jobs:\n${formatJobsBrief(state.tracked)}`, { cards: jobCards(state.tracked) });
      }
      if (state.lastIntent === 'from_gmail') {
        const srcEl = document.getElementById('filter-source');
        if (srcEl) srcEl.value = 'from_gmail';
      } else if (state.lastIntent === 'email_only') {
        const cEl = document.getElementById('filter-contact');
        if (cEl) cEl.value = 'email';
      } else if (state.lastIntent === 'phone_only') {
        const cEl = document.getElementById('filter-contact');
        if (cEl) cEl.value = 'phone';
      }
      renderDiscovered();
      focusDiscoverGrid();
      const jobsNow = state.lastRenderedJobs;
      if (jobsNow.length) {
        return ok(
          `Yeh rahi ${jobsNow.length} jobs:\n${formatJobsBrief(jobsNow)}`,
          { cards: jobCards(jobsNow) },
        );
      }
      return ok(
        state.status?.n8nConfigured
          ? 'Abhi active filter par 0 jobs hain. "Saari jobs dikhao" ya "Python jobs dhundo" bolo.'
          : 'Abhi active filter par 0 jobs hain. Local server me N8N_JOB_DHUNDO_API_KEY set nahi hai, isliye live Gmail alerts abhi nahi aayi; "Saari jobs dikhao" try karo.',
      );
    }

    return { handled: false };
  }

  async function handleVoiceCommand(rawText) {
    const text = String(rawText || '').trim();
    if (!text) return;
    voice.busy = true;
    voice.lastUserText = text;
    stopRecognition();
    stopSpeaking();
    setVoiceUi('thinking', 'Command chala raha hoon...', text.slice(0, 60));

    const cmdRes = await executeSiteCommand(text, { fromVoice: true });
    if (cmdRes && cmdRes.handled) {
      if (cmdRes.stopAfter) {
        setVoiceUi('speaking', 'Bye!', '');
        if (state.ttsEnabled) speakText(cmdRes.reply, () => stopLiveVoice());
        else stopLiveVoice();
        return;
      }
      if (!cmdRes.skipSpeak) {
        speakAndContinue(cmdRes.reply, { alreadyLogged: Boolean(cmdRes.skipLog) });
      } else {
        voice.busy = false;
      }
      return;
    }

    // Fallback: Live n8n ai Career assistant (gpt-6.1-terra)
    voice.lastUserText = '';
    const reply = await sendAssistantMessage(text, { skipTts: true, skipLocalCmd: true });
    speakAndContinue(reply || 'Done! Screen par reply dekh lo.', { alreadyLogged: true });
  }

  function startLiveVoice(collapseChat = true) {
    voice.active = true;
    voice.muted = false; // Mic ALWAYS ON in live mode
    voice.busy = false;
    setSpeakerEnabled(true); // Speaker ALWAYS ON by default in live mode
    if (collapseChat) {
      document.getElementById('assistant-drawer')?.classList.add('hidden');
    }
    if (voice.watchdogTimer) clearInterval(voice.watchdogTimer);
    voice.watchdogTimer = setInterval(() => {
      if (voice.active && !voice.muted && !voice.busy && voice.mode !== 'speaking' && !voice.rec) {
        startVoiceListening();
      }
    }, 1500);
    syncLiveUi();
    startVoiceListening();
  }

  function stopLiveVoice() {
    voice.active = false;
    voice.busy = false;
    voice.lastUserText = '';
    if (voice.watchdogTimer) {
      clearInterval(voice.watchdogTimer);
      voice.watchdogTimer = null;
    }
    stopRecognition();
    stopSpeaking();
    setVoiceUi('idle', 'Ready', '');
    syncLiveUi();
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

    // Draggable icon-only headset orb
    bindVoiceDrag(getVoiceActiveEl());
    window.addEventListener('resize', () => {
      if (!voice.active) return;
      const activeEl = getVoiceActiveEl();
      if (activeEl && activeEl.style.left) {
        const r = activeEl.getBoundingClientRect();
        applyVoicePos(activeEl, { left: r.left, top: r.top });
      }
    });

    // Inside chat header: Live button starts live (collapses to single icon), or collapses back if already live
    document.getElementById('btn-live-talk-drawer')?.addEventListener('click', () => {
      if (voice.active) {
        closeDrawer();
      } else {
        startLiveVoice(true);
      }
    });
    document.getElementById('btn-live-talk-tab')?.addEventListener('click', () => startLiveVoice(true));
    document.getElementById('btn-live-stop-drawer')?.addEventListener('click', stopLiveVoice);
    document.getElementById('btn-voice-close')?.addEventListener('click', (e) => {
      e.stopPropagation();
      stopLiveVoice();
    });
    // Clicking the live headset icon (without dragging) opens chat so user can read their conversation
    document.getElementById('voice-orb')?.addEventListener('click', () => {
      if (voice.wasDragged) return;
      openDrawer();
      if (voice.muted && voice.active) {
        voice.muted = false;
        voice.busy = false;
        startVoiceListening();
      }
    });
  }

  function safeApplyEmail(raw) {
    const e = String(raw || '').trim().replace(/(?:website|apply|email|phone)+$/i, '').toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[a-z]{2,12}$/.test(e)) return '';
    const own = String(state.profile?.email || '').trim().toLowerCase();
    if (own && e === own) return '';
    const atIdx = e.indexOf('@');
    const localPart = e.slice(0, atIdx);
    const domainPart = e.slice(atIdx + 1);
    if (/\.(?:svg|png|jpe?g|gif|webp|ico|avif|woff2?|ttf|eot|css|js|map|json|xml|pdf|zip|gz|tar|mp[34]|mov|avi|apk|exe|dmg)$/i.test(domainPart)) {
      return '';
    }
    if (/^(?:1x|2x|3x|4x)(?:[-.]|$)/i.test(domainPart)) {
      return '';
    }
    if (/(no[-_.]?reply|donot[-_.]?reply|do[-_.]?not[-_.]?reply|noreply|mailer[-_.]?daemon|postmaster|bounce|unsubscribe|opt[-_.]?out|auto[-_.]?reply|automated|notifications?|invitations?|messages[-_.]?noreply|connections?|customer[-_.]?support|customer[-_.]?care|helpdesk|servicedesk|^support$|^sales$|^billing$|^legal$|^compliance$|^dpo$|job[-_.]?alerts?|alerts?(?:[-_.]|$)|digest|newsletter|bulletin|daemon|grievance|privacy|abuse|security|feedback|webmaster|hostmaster)/i.test(localPart)) {
      return '';
    }
    if (/(?:^|\.)(?:alerts?|notify|notifications?|updates?|bounce|mailer|newsletter|digest)\./i.test(domainPart)) {
      return '';
    }
    if (/(?:^|\.)(?:linkedin|indeed|naukri|glassdoor|internshala|wellfound|angel|cutshort|instahyre|foundit|monsterindia|monster|shine|hirist|jooble|apna|timesjobs|ziprecruiter|workindia|simplyhired|dice|careerbuilder|remotive|remoteok|jobicy|arbeitnow|himalayas|weworkremotely)\.(?:com|in|co|io|org|net|de|ai|tech|jobs)$/i.test(domainPart)) {
      return '';
    }
    if (/(?:^|\.)(?:sendgrid\.net|amazonses\.com|mailgun\.org|mandrillapp\.com|postmarkapp\.com|sparkpostmail\.com|hubspotemail\.net|mktomail\.com|greenhouse-mail\.io|smartrecruiters\.com|myworkdayjobs\.com|icims\.com|taleo\.net|workablemail\.com|bamboohr\.com|applytojob\.com|jobvite\.com|duckduckgo\.com|bing\.com|google\.com|yahoo\.com|cloudflare\.com|example\.com|example\.org|example\.net|sentry\.io|wixpress\.com|schema\.org)$/i.test(domainPart)) {
      return '';
    }
    return e;
  }

  async function findJobContact(job, triggerBtn = null) {
    if (!requireAuth('Company HR email / phone web search karne ke liye pehle Login karein.', () => findJobContact(job, triggerBtn))) return null;
    if (!job) return null;
    const origHtml = triggerBtn ? triggerBtn.innerHTML : '';
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = 'Searching...';
    }
    try {
      const res = await api('/api/jobs/find-contact/', {
        method: 'POST',
        body: JSON.stringify({ job }),
      });
      const patchList = (arr) => (arr || []).forEach((item) => {
        if (item && item.dedupe_key === job.dedupe_key) {
          if (res.apply_email) item.apply_email = res.apply_email;
          if (res.apply_phone) item.apply_phone = res.apply_phone;
        }
      });
      if (res.apply_email) job.apply_email = res.apply_email;
      if (res.apply_phone) job.apply_phone = res.apply_phone;
      patchList(state.discovered);
      patchList(state.tracked);
      patchList(state.lastRenderedJobs);
      patchList(state.lastAssistantJobs);

      if (state.currentApplyJob && state.currentApplyJob.dedupe_key === job.dedupe_key) {
        if (res.apply_email) {
          const toEl = document.getElementById('apply-to');
          if (toEl && !toEl.value.trim()) {
            toEl.value = res.apply_email;
            toEl.dispatchEvent(new Event('input'));
          }
        }
        if (res.apply_phone) {
          state.currentApplyJob.apply_phone = res.apply_phone;
        }
      }
      renderDiscovered();
      renderTracker();
      toast(res.message || (res.found ? 'Contact found!' : 'No public HR email found.'), res.found ? 'success' : 'info');
      return res;
    } catch (err) {
      toast(err.message, 'error');
      return null;
    } finally {
      if (triggerBtn && triggerBtn.isConnected) {
        triggerBtn.disabled = false;
        triggerBtn.innerHTML = origHtml;
      }
    }
  }

  // --- Apply Modal ---
  function openApplyModal(job, customSubject, customBody) {
    if (!requireAuth('Recruiter ko mail / apply karne ke liye pehle Login ya Free Register karein.', () => openApplyModal(job, customSubject, customBody))) return;
    state.currentApplyJob = job;
    const draft = buildDraft(job);
    const to = safeApplyEmail(job.apply_email);
    const subject = customSubject || draft.subject;
    const body = customBody || draft.emailBody;
    document.getElementById('apply-modal-title').textContent = `${job.title} — ${job.company}`;
    document.getElementById('apply-modal-meta').textContent = `${job.job_location || ''} · ${job.source || ''}`;
    document.getElementById('apply-to').value = to;
    document.getElementById('apply-subject').value = subject;
    document.getElementById('apply-body').value = body;

    const existing = state.tracked.find((x) => x.dedupe_key === job.dedupe_key);
    const warns = [];
    if (state.emailAccount?.connected && state.emailAccount?.email) {
      warns.push(`<div class="p-2.5 rounded-xl bg-emerald-500/10 border border-emerald-500/40 text-xs font-semibold text-emerald-700 dark:text-emerald-300">✉️ Direct Send Ready: Yeh email <strong>aapki apni Gmail (${esc(state.emailAccount.email)})</strong> se bheji jayegi.</div>`);
    } else if (state.auth.isOwner) {
      warns.push('<div class="p-2.5 rounded-xl bg-indigo-500/10 border border-indigo-500/40 text-xs font-semibold text-indigo-700 dark:text-indigo-300">✉️ Owner Account: n8n Gmail bridge / connected Gmail use hoga.</div>');
    } else {
      warns.push('<div class="p-2.5 rounded-xl bg-amber-500/10 border border-amber-400/50 text-xs font-semibold text-amber-800 dark:text-amber-300 flex flex-wrap items-center justify-between gap-2"><span>ℹ️ Aapki Gmail abhi connect nahi hai — direct send ke liye apni Gmail connect karein (ya Mail App use karein).</span><button type="button" id="btn-apply-connect-gmail" class="underline font-bold">Connect Gmail -></button></div>');
    }
    if (existing?.status === 'applied') warns.push('<div class="p-2.5 rounded-xl bg-amber-50 dark:bg-amber-950/50 border border-amber-200 dark:border-amber-800 text-xs font-semibold text-amber-800 dark:text-amber-300">⚠️ Duplicate Warning: You already applied to this job in your tracker.</div>');
    if (job.scamFlags?.length) warns.push(`<div class="p-2.5 rounded-xl bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800 text-xs font-semibold text-rose-700 dark:text-rose-300">🚨 Scam Warning: ${esc(job.scamFlags.join(', '))} — Do NOT pay fees or share OTP!</div>`);
    document.getElementById('apply-modal-warnings').innerHTML = warns.join('');
    document.getElementById('btn-apply-connect-gmail')?.addEventListener('click', () => {
      document.getElementById('apply-modal')?.classList.add('hidden');
      switchTab('profile');
    });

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
        state.pendingEmailDraft = null;
        toast(res.message, 'success');
        document.getElementById('apply-modal').classList.add('hidden');
        await loadTracker(false);
      } else if (res.pendingApproval) {
        state.pendingEmailDraft = null;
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
    if (!requireAuth('Paste JD ya Job add karne ke liye pehle Login karein.', () => openAddModal(prefill))) return;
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
    document.getElementById('btn-sync-gmail-discover')?.addEventListener('click', async () => {
      if (!requireAuth('Apne Gmail se job alerts sync karne ke liye pehle Login ya Register karein.', () => document.getElementById('btn-sync-gmail-discover')?.click())) return;
      const btn = document.getElementById('btn-sync-gmail-discover');
      const prevHtml = btn ? btn.innerHTML : '';
      if (btn) {
        btn.disabled = true;
        btn.innerHTML = '<i data-lucide="loader-2" class="w-3.5 h-3.5 animate-spin"></i><span>Syncing...</span>';
        refreshIcons();
      }
      try {
        const res = await fetch('/api/email/sync/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
          credentials: 'same-origin',
          body: '{}',
        });
        const data = await res.json().catch(() => ({}));
        if (data.needsEmailConnect) {
          toast(data.error || 'Profile tab mein apna Gmail connect karein.', 'warn');
          switchTab('profile');
          return;
        }
        if (!res.ok) throw new Error(data.error || 'Gmail sync failed');
        toast(`Synced ${data.syncedCount || 0} job(s) from Gmail!`, 'success');
        await Promise.all([loadTracker(false), searchJobs(null, false, { deep: true })]);
      } catch (err) {
        toast(err.message, 'error');
      } finally {
        if (btn) {
          btn.disabled = false;
          btn.innerHTML = prevHtml;
          refreshIcons();
        }
      }
    });
    document.getElementById('btn-deep-search')?.addEventListener('click', () => {
      if (!requireAuth('Deep Search (All 18+ Boards, Personalized Match & Gmail Alerts) unlock karne ke liye Login ya Free Register karein.', () => searchJobs(null, true, { deep: true }))) return;
      searchJobs(null, true, { deep: true });
    });
    document.getElementById('btn-refresh-live-top')?.addEventListener('click', () => {
      if (!requireAuth('Live API refresh (Deep Search) ke liye Login karein.', () => searchJobs(null, true, { deep: true }))) return;
      searchJobs(null, true, { deep: true });
    });
    document.getElementById('btn-select-top4-platforms')?.addEventListener('click', () => setSelectedPlatforms([...TOP4_PLATFORMS]));
    document.getElementById('btn-select-startups-platforms')?.addEventListener('click', () => setSelectedPlatforms([...STARTUP_PLATFORMS]));
    document.getElementById('btn-select-remote-platforms')?.addEventListener('click', () => setSelectedPlatforms([...REMOTE_ATS_PLATFORMS]));
    document.getElementById('btn-select-all-platforms')?.addEventListener('click', () => setSelectedPlatforms([...CORE_PLATFORMS]));
    document.getElementById('btn-clear-all-platforms')?.addEventListener('click', () => setSelectedPlatforms([]));

    const popBtn = document.getElementById('btn-platforms-popover');
    const popEl = document.getElementById('platforms-popover');
    const dockEl = document.getElementById('discover-filter-dock');
    const setPopoverOpen = (open) => {
      if (!popEl || !popBtn) return;
      popEl.classList.toggle('hidden', !open);
      popBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
    };
    popBtn?.addEventListener('click', (e) => {
      e.stopPropagation();
      setPopoverOpen(popEl?.classList.contains('hidden'));
    });
    document.getElementById('btn-close-platforms-popover')?.addEventListener('click', () => setPopoverOpen(false));
    document.addEventListener('click', (e) => {
      if (!popEl || popEl.classList.contains('hidden')) return;
      const path = typeof e.composedPath === 'function' ? e.composedPath() : [];
      if (dockEl && (dockEl.contains(e.target) || path.includes(dockEl))) return;
      setPopoverOpen(false);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && popEl && !popEl.classList.contains('hidden')) setPopoverOpen(false);
    });
    document.getElementById('btn-toggle-feed-details')?.addEventListener('click', () => {
      const badges = document.getElementById('source-badges');
      const btn = document.getElementById('btn-toggle-feed-details');
      if (!badges || !btn) return;
      const nowHidden = badges.classList.toggle('hidden');
      btn.setAttribute('aria-expanded', nowHidden ? 'false' : 'true');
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
    document.getElementById('btn-view-list')?.addEventListener('click', () => {
      state.trackerView = 'list';
      renderTracker();
    });
    document.getElementById('btn-view-kanban')?.addEventListener('click', () => {
      state.trackerView = 'kanban';
      renderTracker();
    });
    document.getElementById('btn-sync-n8n').addEventListener('click', () => loadTracker(true));

    // Match JD Modal controls
    document.getElementById('btn-close-match')?.addEventListener('click', () => document.getElementById('match-modal')?.classList.add('hidden'));
    document.getElementById('btn-match-ai-tailor')?.addEventListener('click', () => {
      if (state.currentMatchJob) openMatchModal(state.currentMatchJob, true);
    });
    document.getElementById('btn-match-copy')?.addEventListener('click', async () => {
      await navigator.clipboard.writeText(document.getElementById('match-cover-letter')?.value || '');
      toast('Tailored cover letter copied!', 'success');
    });
    document.getElementById('btn-match-use-email')?.addEventListener('click', () => {
      if (!state.currentMatchJob) return;
      const body = document.getElementById('match-cover-letter')?.value || '';
      document.getElementById('match-modal')?.classList.add('hidden');
      openApplyModal(state.currentMatchJob, state.currentMatchSubject || undefined, body);
    });
    document.getElementById('btn-match-mock-interview')?.addEventListener('click', () => {
      if (!state.currentMatchJob) return;
      document.getElementById('match-modal')?.classList.add('hidden');
      startMockInterview(state.currentMatchJob);
    });

    // PDF Resume Upload
    document.getElementById('btn-upload-resume')?.addEventListener('click', uploadResumePdf);

    // Quick-Share Bookmarklet
    initBookmarklet();

    // Optional Multi-User Auth
    let authMode = 'login';
    const setAuthMode = (mode) => {
      authMode = mode;
      const isSignup = mode === 'signup';
      document.getElementById('auth-mode-login').className = `py-1.5 rounded-lg text-xs font-bold ${!isSignup ? 'bg-indigo-600 text-white' : 'jd-muted'}`;
      document.getElementById('auth-mode-signup').className = `py-1.5 rounded-lg text-xs font-bold ${isSignup ? 'bg-indigo-600 text-white' : 'jd-muted'}`;
      document.getElementById('auth-email-wrap').classList.toggle('hidden', !isSignup);
      document.getElementById('btn-auth-submit').textContent = isSignup ? 'Create Account' : 'Sign In';
    };
    document.getElementById('btn-auth-modal')?.addEventListener('click', () => {
      refreshAuthStatus();
      openAuthModal('login');
    });
    document.getElementById('btn-header-auth')?.addEventListener('click', () => {
      refreshAuthStatus();
      openAuthModal('login');
    });
    document.getElementById('btn-banner-login')?.addEventListener('click', () => openAuthModal('login'));
    document.getElementById('btn-banner-start')?.addEventListener('click', () => openStartAuthScreen('login'));
    document.getElementById('btn-close-auth')?.addEventListener('click', () => document.getElementById('auth-modal')?.classList.add('hidden'));
    document.getElementById('auth-mode-login')?.addEventListener('click', () => setAuthModalMode('login'));
    document.getElementById('auth-mode-signup')?.addEventListener('click', () => setAuthModalMode('signup'));

    document.getElementById('start-mode-login')?.addEventListener('click', () => setStartAuthMode('login'));
    document.getElementById('start-mode-signup')?.addEventListener('click', () => setStartAuthMode('signup'));
    document.querySelectorAll('[data-toggle-pw]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const inp = document.getElementById(btn.dataset.togglePw);
        if (!inp) return;
        const show = inp.type === 'password';
        inp.type = show ? 'text' : 'password';
        btn.innerHTML = `<i data-lucide="${show ? 'eye-off' : 'eye'}" class="w-4 h-4"></i>`;
        refreshIcons();
      });
    });

    document.querySelectorAll('.jd-role-chip').forEach((chip) => {
      chip.addEventListener('click', () => {
        document.querySelectorAll('.jd-role-chip').forEach((c) => c.classList.remove('active'));
        chip.classList.add('active');
        const rInp = document.getElementById('start-role');
        const sInp = document.getElementById('start-skills');
        if (rInp && chip.dataset.rolePreset) rInp.value = chip.dataset.rolePreset;
        if (sInp && chip.dataset.skillsPreset) sInp.value = chip.dataset.skillsPreset;
      });
    });

    let startEmailTimer = null;
    document.getElementById('start-email')?.addEventListener('input', (ev) => {
      clearTimeout(startEmailTimer);
      startEmailTimer = setTimeout(() => {
        if (startAuthMode === 'signup') {
          runEmailExistsCheck(ev.target.value, 'start-email-check-msg', (em) => {
            setStartAuthMode('login');
            const u = document.getElementById('start-username');
            if (u) u.value = em;
          });
        }
      }, 400);
    });
    document.getElementById('start-email')?.addEventListener('blur', (ev) => {
      if (startAuthMode === 'signup') {
        runEmailExistsCheck(ev.target.value, 'start-email-check-msg', (em) => {
          setStartAuthMode('login');
          const u = document.getElementById('start-username');
          if (u) u.value = em;
        });
      }
    });

    let modalEmailTimer = null;
    document.getElementById('auth-email')?.addEventListener('input', (ev) => {
      clearTimeout(modalEmailTimer);
      modalEmailTimer = setTimeout(() => {
        if (authMode === 'signup') {
          runEmailExistsCheck(ev.target.value, 'auth-email-check-msg', (em) => {
            setAuthModalMode('login');
            const u = document.getElementById('auth-username');
            if (u) u.value = em;
          });
        }
      }, 400);
    });
    document.getElementById('auth-email')?.addEventListener('blur', (ev) => {
      if (authMode === 'signup') {
        runEmailExistsCheck(ev.target.value, 'auth-email-check-msg', (em) => {
          setAuthModalMode('login');
          const u = document.getElementById('auth-username');
          if (u) u.value = em;
        });
      }
    });

    document.getElementById('start-auth-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setFormError('start-auth-error', '');
      const username = startAuthMode === 'signup' ? '' : (document.getElementById('start-username')?.value.trim() || '');
      const password = document.getElementById('start-password')?.value || '';
      const payload = startAuthMode === 'signup' ? {
        username,
        password,
        fullName: document.getElementById('start-fullname')?.value.trim() || '',
        email: document.getElementById('start-email')?.value.trim().toLowerCase() || '',
        targetRole: document.getElementById('start-role')?.value.trim() || '',
        location: document.getElementById('start-location')?.value.trim() || '',
        skills: document.getElementById('start-skills')?.value.trim() || '',
      } : { username, password };

      if (startAuthMode === 'signup') {
        if (payload.fullName.length < 2) return setFormError('start-auth-error', 'Full Name daalna zaroori hai.');
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(payload.email)) return setFormError('start-auth-error', 'Valid Email address daalna zaroori hai.');
        if (payload.targetRole.length < 2) return setFormError('start-auth-error', 'Target Job Role daalna zaroori hai.');
        if (payload.location.length < 2) return setFormError('start-auth-error', 'Preferred City / Location daalna zaroori hai.');
        if (payload.skills.length < 2) return setFormError('start-auth-error', 'Kam se kam 1 skill daalna zaroori hai.');
        if (password.length < 6) return setFormError('start-auth-error', 'Password kam se kam 6 characters ka rakho.');
        const alreadyExists = await runEmailExistsCheck(payload.email, 'start-email-check-msg', (em) => {
          setStartAuthMode('login');
          const u = document.getElementById('start-username');
          if (u) u.value = em;
        });
        if (alreadyExists) {
          return setFormError('start-auth-error', 'Is email se account pehle se register hai! Please Sign In karein.', {
            label: 'Switch to Sign In ->',
            onClick: () => {
              setStartAuthMode('login');
              const u = document.getElementById('start-username');
              if (u) u.value = payload.email;
            },
          });
        }
      } else {
        if (!username) return setFormError('start-auth-error', 'Username ya Email daalna zaroori hai.');
        if (password.length < 6) return setFormError('start-auth-error', 'Password kam se kam 6 characters ka rakho.');
      }

      try {
        await api(startAuthMode === 'signup' ? '/api/auth/signup/' : '/api/auth/login/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        await onAuthSuccess(
          startAuthMode === 'signup' ? 'Private account ready! Deep Search unlocked.' : 'Signed in & Deep Search unlocked!',
          startAuthMode === 'signup',
        );
      } catch (err) {
        if (err.extra?.alreadyRegistered) {
          setFormError('start-auth-error', err.message, {
            label: 'Sign In karein ->',
            onClick: () => {
              setStartAuthMode('login');
              const u = document.getElementById('start-username');
              if (u) u.value = payload.email;
            },
          });
        } else if (err.extra?.notRegistered) {
          setFormError('start-auth-error', err.message, {
            label: 'Free Register karein ->',
            onClick: () => {
              setStartAuthMode('signup');
              if (username.includes('@')) {
                const em = document.getElementById('start-email');
                if (em) em.value = username;
              }
            },
          });
        } else {
          setFormError('start-auth-error', err.message);
        }
        toast(err.message, 'error');
      }
    });

    document.getElementById('auth-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      setFormError('auth-modal-error', '');
      const username = authMode === 'signup' ? '' : (document.getElementById('auth-username')?.value.trim() || '');
      const password = document.getElementById('auth-password')?.value || '';
      const email = document.getElementById('auth-email')?.value.trim().toLowerCase() || '';
      const payload = authMode === 'signup' ? {
        username,
        password,
        email,
        fullName: document.getElementById('auth-fullname')?.value.trim() || '',
        targetRole: document.getElementById('auth-role')?.value.trim() || '',
        location: document.getElementById('auth-location')?.value.trim() || '',
        skills: document.getElementById('auth-skills')?.value.trim() || '',
      } : { username, password };

      if (authMode === 'signup') {
        if (payload.fullName.length < 2) return setFormError('auth-modal-error', 'Full Name daalna zaroori hai.');
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(payload.email)) return setFormError('auth-modal-error', 'Valid Email address daalna zaroori hai.');
        if (payload.targetRole.length < 2) return setFormError('auth-modal-error', 'Target Role daalna zaroori hai.');
        if (payload.location.length < 2) return setFormError('auth-modal-error', 'Preferred City daalna zaroori hai.');
        if (payload.skills.length < 2) return setFormError('auth-modal-error', 'Kam se kam 1 skill daalna zaroori hai.');
        if (password.length < 6) return setFormError('auth-modal-error', 'Password kam se kam 6 characters ka rakho.');
        const alreadyExists = await runEmailExistsCheck(payload.email, 'auth-email-check-msg', (em) => {
          setAuthModalMode('login');
          const u = document.getElementById('auth-username');
          if (u) u.value = em;
        });
        if (alreadyExists) {
          return setFormError('auth-modal-error', 'Is email se account pehle se register hai! Please Sign In karein.', {
            label: 'Switch to Sign In ->',
            onClick: () => {
              setAuthModalMode('login');
              const u = document.getElementById('auth-username');
              if (u) u.value = payload.email;
            },
          });
        }
      } else {
        if (!username) return setFormError('auth-modal-error', 'Username ya Email daalna zaroori hai.');
        if (password.length < 6) return setFormError('auth-modal-error', 'Password kam se kam 6 characters ka rakho.');
      }

      try {
        await api(authMode === 'signup' ? '/api/auth/signup/' : '/api/auth/login/', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        await onAuthSuccess(
          authMode === 'signup' ? 'Account created & signed in!' : 'Signed in!',
          authMode === 'signup',
        );
      } catch (err) {
        if (err.extra?.alreadyRegistered) {
          setFormError('auth-modal-error', err.message, {
            label: 'Sign In karein ->',
            onClick: () => {
              setAuthModalMode('login');
              const u = document.getElementById('auth-username');
              if (u) u.value = payload.email;
            },
          });
        } else if (err.extra?.notRegistered) {
          setFormError('auth-modal-error', err.message, {
            label: 'Free Register karein ->',
            onClick: () => {
              setAuthModalMode('signup');
              if (username.includes('@')) {
                const em = document.getElementById('auth-email');
                if (em) em.value = username;
              }
            },
          });
        } else {
          setFormError('auth-modal-error', err.message);
        }
        toast(err.message, 'error');
      }
    });
    document.getElementById('btn-auth-logout')?.addEventListener('click', async () => {
      await api('/api/auth/logout/', { method: 'POST' });
      state.pendingAuthAction = null;
      state.emailAccount = { connected: false, provider: '', email: '' };
      state.discovered = [];
      state.lastRenderedJobs = [];
      state.lastAssistantJobs = [];
      state.pendingEmailDraft = null;
      state.sources = [];
      state.launchers = [];
      state.tracked = [];
      state.counts = {};
      state.messages = [];
      document.getElementById('auth-modal')?.classList.add('hidden');
      renderDiscovered();
      renderTracker();
      await Promise.all([loadStatus(), refreshAuthStatus(), loadProfile(), loadWhatsAppQueue()]);
      ensureUserChatSession(true);
      openStartAuthScreen('login');
      toast('Logged out — aage use karne ke liye Sign In karein.', 'info');
    });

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
    document.getElementById('btn-apply-find-contact')?.addEventListener('click', async (e) => {
      if (state.currentApplyJob) await findJobContact(state.currentApplyJob, e.currentTarget);
    });
    document.getElementById('btn-send-gmail').addEventListener('click', sendGmailConfirmed);
    document.getElementById('btn-copy-draft').addEventListener('click', async () => {
      const txt = `To: ${document.getElementById('apply-to').value}\nSubject: ${document.getElementById('apply-subject').value}\n\n${document.getElementById('apply-body').value}`;
      await navigator.clipboard.writeText(txt);
      toast('Email draft copied!', 'success');
    });

    document.getElementById('btn-toggle-drawer').addEventListener('click', () => (isDrawerOpen() ? closeDrawer() : openDrawer()));
    document.getElementById('btn-fab-assistant')?.addEventListener('click', openDrawer);
    document.getElementById('btn-close-drawer').addEventListener('click', closeDrawer);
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
    document.getElementById('btn-new-chat')?.addEventListener('click', startNewChat);
    document.getElementById('btn-drawer-new-chat')?.addEventListener('click', startNewChat);
    document.getElementById('btn-assistant-resume-upload')?.addEventListener('click', () => triggerAssistantResumePicker());
    document.getElementById('btn-assistant-upload-chip')?.addEventListener('click', () => triggerAssistantResumePicker());
    document.getElementById('btn-drawer-resume-upload')?.addEventListener('click', () => triggerAssistantResumePicker());
    document.getElementById('btn-drawer-upload-chip')?.addEventListener('click', () => triggerAssistantResumePicker());
    document.getElementById('assistant-resume-input')?.addEventListener('change', async (e) => {
      const file = e.target?.files?.[0];
      e.target.value = '';
      if (file) await submitResumePdfFile(file, { fromAssistant: true });
    });
    document.getElementById('btn-clear-chat').addEventListener('click', async () => {
      await api(`/api/assistant/chat/?sessionId=${encodeURIComponent(state.sessionId)}`, { method: 'DELETE' });
      state.messages = [];
      await loadChatHistory();
      toast('Chat cleared.', 'info');
    });
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && voice.active && !voice.muted && !voice.busy && voice.mode !== 'speaking' && !voice.rec) {
        startVoiceListening();
      }
    });
    document.getElementById('btn-drawer-speaker')?.addEventListener('click', () => {
      setSpeakerEnabled(!state.ttsEnabled);
      syncLiveUi();
      toast(state.ttsEnabled ? 'Speaker ON' : 'Speaker muted', 'info');
    });
    document.getElementById('btn-tts-toggle').addEventListener('click', () => {
      setSpeakerEnabled(!state.ttsEnabled);
      syncLiveUi();
      toast(state.ttsEnabled ? 'Speaker ON' : 'Speaker muted', 'info');
    });
    syncSpeakerButtons();
    initVoiceMic();
  }

  // --- Pro Feature Helpers (Analytics, Kanban, Follow-ups, Match JD, Mock Interview, PDF Upload, Auth, Bookmarklet) ---
  function renderTrackerAnalytics(c) {
    const el = document.getElementById('tracker-analytics');
    if (!el) return;
    const total = Math.max(1, c.total || 0);
    const stages = [
      ['Saved', c.saved || 0, 'bg-slate-400'],
      ['Applied', c.applied || 0, 'bg-indigo-500'],
      ['Interview', c.interview || 0, 'bg-amber-500'],
      ['Offer', c.offer || 0, 'bg-emerald-500'],
      ['Rejected', c.rejected || 0, 'bg-rose-500'],
    ];
    el.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="text-xs font-bold flex items-center gap-2">
          <i data-lucide="bar-chart-3" class="w-4 h-4 text-indigo-500"></i>
          Pipeline Analytics
        </div>
        <div class="text-xs font-semibold jd-muted">
          Response Rate: <span class="text-emerald-600 dark:text-emerald-400 font-extrabold">${c.responseRate || 0}%</span>
        </div>
      </div>
      <div class="h-3 rounded-full overflow-hidden flex bg-slate-200 dark:bg-slate-800">
        ${stages.map(([lbl, n, cls]) => n > 0 ? `<div class="${cls}" title="${lbl}: ${n}" style="width:${(n / total) * 100}%"></div>` : '').join('')}
      </div>
      <div class="flex flex-wrap gap-3 text-[11px] jd-muted">
        ${stages.map(([lbl, n, cls]) => `<span class="inline-flex items-center gap-1.5"><span class="w-2.5 h-2.5 rounded-full ${cls}"></span>${lbl}: <strong class="text-slate-700 dark:text-slate-200">${n}</strong></span>`).join('')}
      </div>
    `;
  }

  function renderKanban(rows, kanbanEl) {
    const cols = [
      ['saved', 'Saved', 'border-t-slate-400'],
      ['applied', 'Applied', 'border-t-indigo-500'],
      ['interview', 'Interview', 'border-t-amber-500'],
      ['offer', 'Offer', 'border-t-emerald-500'],
      ['rejected', 'Rejected', 'border-t-rose-500'],
    ];
    kanbanEl.innerHTML = cols.map(([key, title, topCls]) => {
      const colRows = rows.filter((r) => r.status === key);
      return `
        <div class="jd-card jd-kanban-col p-3 border-t-4 ${topCls} space-y-2.5" data-kanban-col="${key}">
          <div class="flex items-center justify-between">
            <span class="text-xs font-extrabold">${title}</span>
            <span class="text-[10px] font-bold px-2 py-0.5 rounded-full jd-surface-2 jd-muted">${colRows.length}</span>
          </div>
          <div class="space-y-2">
            ${colRows.length ? colRows.map((j) => `
              <div class="jd-surface-2 border rounded-xl p-2.5 space-y-1.5 jd-kanban-card" draggable="true" data-drag-key="${esc(j.dedupe_key)}" style="border-color: var(--jd-border)">
                <div class="font-bold text-xs leading-snug line-clamp-2">${esc(j.title)}</div>
                <div class="text-[11px] jd-muted truncate">${esc(j.company)}</div>
                <div class="flex items-center justify-between gap-1 pt-1">
                  <span class="text-[10px] font-semibold jd-muted">${esc(j.source)}</span>
                  <span class="jd-pill ${scoreClass(j.score)}">${j.score}/10</span>
                </div>
              </div>
            `).join('') : '<div class="text-[11px] jd-muted text-center py-6">Drop card here</div>'}
          </div>
        </div>
      `;
    }).join('');

    kanbanEl.querySelectorAll('[data-drag-key]').forEach((card) => {
      card.addEventListener('dragstart', (e) => {
        e.dataTransfer.setData('text/plain', card.dataset.dragKey);
        card.classList.add('opacity-50');
      });
      card.addEventListener('dragend', () => card.classList.remove('opacity-50'));
    });
    kanbanEl.querySelectorAll('[data-kanban-col]').forEach((col) => {
      col.addEventListener('dragover', (e) => {
        e.preventDefault();
        col.classList.add('jd-kanban-drop-active');
      });
      col.addEventListener('dragleave', () => col.classList.remove('jd-kanban-drop-active'));
      col.addEventListener('drop', async (e) => {
        e.preventDefault();
        col.classList.remove('jd-kanban-drop-active');
        const key = e.dataTransfer.getData('text/plain');
        const job = state.tracked.find((x) => x.dedupe_key === key);
        const newStatus = col.dataset.kanbanCol;
        if (job && newStatus && job.status !== newStatus) {
          await saveJob(job, newStatus);
        }
      });
    });
  }

  async function loadFollowupsBanner() {
    const el = document.getElementById('tracker-followups-banner');
    if (!el) return;
    try {
      const data = await api('/api/jobs/followups/');
      if (!data.dueCount) {
        el.className = 'hidden';
        el.innerHTML = '';
        return;
      }
      el.className = 'jd-card p-4 border-l-4 border-l-rose-500 bg-rose-50/50 dark:bg-rose-950/25 space-y-2.5';
      el.innerHTML = `
        <div class="flex items-center justify-between gap-2">
          <div class="text-xs font-extrabold text-rose-700 dark:text-rose-300 flex items-center gap-1.5">
            <i data-lucide="bell-ring" class="w-4 h-4"></i>
            ${data.dueCount} Follow-up Reminder(s) Due Today!
          </div>
          <span class="text-[11px] jd-muted">7-day auto check</span>
        </div>
        <div class="flex flex-wrap gap-2">
          ${data.due.slice(0, 5).map((j, i) => `
            <div class="jd-surface border rounded-xl px-3 py-2 flex items-center gap-2 text-xs" style="border-color: var(--jd-border)">
              <span class="font-bold">${esc(j.company)}</span>
              <button type="button" data-fu-mail="${i}" class="text-[11px] font-bold text-indigo-600 dark:text-indigo-400 hover:underline">Email</button>
              ${j.followupWaUrl ? `<a href="${esc(j.followupWaUrl)}" target="_blank" rel="noopener noreferrer" class="text-[11px] font-bold text-emerald-600 dark:text-emerald-400 hover:underline">WA</a>` : ''}
            </div>
          `).join('')}
        </div>
      `;
      el.querySelectorAll('[data-fu-mail]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const item = data.due[Number(btn.dataset.fuMail)];
          if (item) openApplyModal(item, item.followupSubject, item.followupBody);
        });
      });
      refreshIcons();
    } catch (_) {}
  }

  async function openMatchModal(job, useAi = false) {
    if (!requireAuth('ATS Resume Match & Cover Letter ke liye pehle Login karein.', () => openMatchModal(job, useAi))) return;
    state.currentMatchJob = job;
    const modal = document.getElementById('match-modal');
    if (!modal) return;
    document.getElementById('match-modal-title').textContent = `${job.title} — ${job.company}`;
    document.getElementById('match-modal-meta').textContent = `${job.source || ''} · ${job.job_location || 'India'}`;
    document.getElementById('match-cover-letter').value = useAi ? 'GPT tailored draft ban raha hoon...' : 'Analyzing JD...';
    modal.classList.remove('hidden');
    refreshIcons();
    try {
      const data = await api('/api/jobs/match/', { method: 'POST', body: JSON.stringify({ job, useAi }) });
      state.currentMatchSubject = data.subject || '';
      document.getElementById('match-ats-score').textContent = `${data.atsScore}%`;
      document.getElementById('match-ats-bar').style.width = `${data.atsScore}%`;
      document.getElementById('match-skills-matched').innerHTML = (data.matchedSkills || [])
        .map((s) => `<span class="jd-pill bg-emerald-100 dark:bg-emerald-950/70 text-emerald-700 dark:text-emerald-300">✓ ${esc(s)}</span>`).join('');
      document.getElementById('match-skills-missing').innerHTML = (data.missingSkills || [])
        .map((s) => `<span class="jd-pill bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300">Missing: ${esc(s)}</span>`).join('');
      document.getElementById('match-tips').innerHTML = (data.tips || []).map((t) => `<li>${esc(t)}</li>`).join('');
      document.getElementById('match-cover-letter').value = data.coverLetter || '';
      if (data.mode === 'n8n_gpt') toast('Cover letter tailored via GPT!', 'success');
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function startMockInterview(job) {
    if (!requireAuth('AI Voice Mock Interview ke liye pehle Login karein.', () => startMockInterview(job))) return;
    voice.interviewJob = job;
    voice.interviewTurn = 0;
    startLiveVoice(true);
    const intro = `Namaste! Main ${job.company} ke ${job.title} role ke liye aapka mock interview le raha hoon. Chaliye start karte hain — apna short introduction dijiye.`;
    voice.lastUserText = `Mock Interview Start: ${job.title} @ ${job.company}`;
    speakAndContinue(intro);
  }

  function triggerAssistantResumePicker(opts = {}) {
    if (!requireAuth('Resume PDF upload karne ke liye pehle Login karein.', () => triggerAssistantResumePicker())) return;
    const inp = document.getElementById('assistant-resume-input');
    if (!inp) return;
    inp.value = '';
    try {
      inp.click();
    } catch (_) {
      if (!opts.silentGuard) toast('Please click the Upload Resume PDF button.', 'info');
    }
  }

  async function submitResumePdfFile(file, opts = {}) {
    if (!requireAuth('Resume PDF upload karne ke liye pehle Login karein.', () => submitResumePdfFile(file, opts))) return;
    if (!file) return toast('Please choose a PDF file first.', 'warn');
    if (!/\.pdf$/i.test(file.name || '') && file.type !== 'application/pdf') {
      return toast('Sirf PDF file (.pdf) upload karein.', 'warn');
    }
    if (file.size > 5 * 1024 * 1024) {
      return toast('PDF size max 5 MB honi chahiye.', 'warn');
    }

    const st = document.getElementById('resume-upload-status');
    if (st) st.textContent = 'Parsing PDF...';
    let tmpUid = null;
    if (opts.fromAssistant) {
      ensureUserChatSession(false);
      tmpUid = 'tmp-u-' + Date.now();
      state.messages.push({ id: tmpUid, role: 'user', content: `📄 Resume uploaded: ${file.name}` });
      state.messages.push({ id: 'tmp-a', role: 'assistant', content: 'Resume parse karke matching jobs dhundh raha hoon...', source: 'local' });
      renderMessages();
    }
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (opts.fromAssistant && state.sessionId) fd.append('sessionId', state.sessionId);
      const res = await fetch('/api/profile/resume-upload/', {
        method: 'POST',
        headers: { 'X-CSRFToken': getCsrfToken() },
        credentials: 'same-origin',
        body: fd,
      });
      const data = await res.json();
      if (!res.ok || !data.ok) throw new Error(data.error || 'Upload failed');
      await loadProfile();
      const fields = (data.extractedFields || []).join(', ');
      if (st) st.innerHTML = `<span class="text-emerald-600 font-semibold">Auto-filled (${data.pages}p): ${esc(fields || 'Saved')}</span>`;
      if (opts.fromAssistant && data.assistantMessage) {
        state.messages = state.messages.filter((m) => m.id !== tmpUid && m.id !== 'tmp-a');
        if (data.userMessage) state.messages.push(data.userMessage);
        state.messages.push(data.assistantMessage);
        const cardJobs = (data.assistantMessage.cards || []).flatMap((c) => (c?.type === 'job_picks' && Array.isArray(c.jobs) ? c.jobs : []));
        if (cardJobs.length) state.lastAssistantJobs = cardJobs;
        state.pendingEmailDraft = null;
        renderMessages();
      }
      toast(opts.fromAssistant ? 'Resume parsed & matching jobs ready in Assistant!' : 'Resume parsed & Profile auto-filled!', 'success');
    } catch (err) {
      if (opts.fromAssistant) {
        state.messages = state.messages.filter((m) => m.id !== 'tmp-a');
        state.messages.push({ id: 'err-' + Date.now(), role: 'assistant', content: `❌ Resume upload failed: ${err.message}`, source: 'local' });
        renderMessages();
      }
      if (st) st.innerHTML = `<span class="text-rose-600 font-semibold">${esc(err.message)}</span>`;
      toast(err.message, 'error');
    }
  }

  async function uploadResumePdf() {
    if (!requireAuth('Resume PDF upload karne ke liye pehle Login karein.', () => uploadResumePdf())) return;
    const inp = document.getElementById('resume-pdf-input');
    const file = inp?.files?.[0];
    await submitResumePdfFile(file, { fromAssistant: false });
  }

  async function refreshAuthStatus() {
    try {
      const data = await api('/api/auth/me/');
      state.auth = {
        authenticated: Boolean(data.authenticated),
        isOwner: Boolean(data.isOwner),
        username: data.username || '',
        email: data.email || '',
        googleOAuthConfigured: Boolean(data.googleOAuthConfigured),
      };
      if (data.emailAccount) state.emailAccount = data.emailAccount;
      const lbl = document.getElementById('sidebar-auth-label');
      if (lbl) lbl.textContent = state.auth.authenticated ? `@${state.auth.username}` : 'Sign In / Register';
      const hLbl = document.getElementById('header-auth-label');
      if (hLbl) hLbl.textContent = state.auth.authenticated ? `@${state.auth.username}` : 'Login';
      document.getElementById('guest-mode-banner')?.classList.toggle('hidden', state.auth.authenticated);
      document.getElementById('auth-logged-in-panel')?.classList.toggle('hidden', !state.auth.authenticated);
      document.getElementById('auth-form')?.classList.toggle('hidden', state.auth.authenticated);
      document.getElementById('auth-google-modal-wrap')?.classList.toggle('hidden', state.auth.authenticated || !state.auth.googleOAuthConfigured);
      const disp = document.getElementById('auth-username-display');
      if (disp) disp.textContent = `@${state.auth.username}`;
      renderIntegrations();
      renderUserGmailPanel();
    } catch (_) {}
  }

  function initBookmarklet() {
    const base = window.location.origin;
    const code = `javascript:(()=>{const t=(window.getSelection&&String(window.getSelection()))||'';const u=location.href;window.open('${base}/?share_text='+encodeURIComponent(t.slice(0,2500))+'&share_url='+encodeURIComponent(u),'_blank');})();`;
    const link = document.getElementById('bookmarklet-link');
    if (link) link.href = code;
    document.getElementById('btn-copy-bookmarklet')?.addEventListener('click', async () => {
      await navigator.clipboard.writeText(code);
      toast('Bookmarklet code copied!', 'success');
    });
  }

  function handleIncomingShareParams() {
    const params = new URLSearchParams(window.location.search);
    const gmailOk = params.get('gmail_connected');
    const googleErr = params.get('google_error');
    if (gmailOk) {
      toast('Google & Gmail connected! Aapki alerts sync ho rahi hain.', 'success');
    } else if (googleErr) {
      const msg = googleErr === 'not_configured'
        ? 'Google OAuth server par configured nahi hai — Free Register + Profile mein App Password use karein.'
        : `Google connect error: ${googleErr}`;
      toast(msg, 'warn');
    }
    const sharedText = (params.get('share_text') || '').trim();
    const sharedUrl = (params.get('share_url') || '').trim();
    if (gmailOk || googleErr) {
      window.history.replaceState({}, '', window.location.pathname);
    }
    if (!sharedText && !sharedUrl && !params.get('paste')) return;
    openAddModal({ apply_url: sharedUrl });
    const txt = [sharedText, sharedUrl].filter(Boolean).join('\n');
    const ta = document.getElementById('paste-jd-text');
    if (ta && txt) {
      ta.value = txt;
      parseJdText();
    }
    window.history.replaceState({}, '', window.location.pathname);
  }

  // --- Boot ---
  async function boot() {
    initTheme();
    bindEvents();
    refreshIcons();
    await Promise.all([loadStatus(), refreshAuthStatus()]);
    if (state.auth.authenticated) {
      await Promise.all([loadProfile(), loadTracker(false)]);
      const qEl = document.getElementById('search-query');
      if (qEl && !qEl.value.trim() && state.profile?.targetRole) {
        qEl.value = state.profile.targetRole;
      }
      await Promise.all([loadChatHistory(), loadWhatsAppQueue(), searchJobs(null, false, { deep: true })]);
    } else {
      openStartAuthScreen('login');
      renderDiscovered();
      renderTracker();
    }
    handleIncomingShareParams();
  }

  boot();
})();
