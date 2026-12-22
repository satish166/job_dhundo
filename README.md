# job_dhundo (Django + n8n AI Career Assistant)

Responsive Django web app for multi-platform job discovery, 1-click apply & direct email, batch WhatsApp `wa.me` outreach for jobs with phone numbers, and an embedded **AI Career Assistant** connected to your n8n `ai Career assistant` workflow (`k6WwtGaN5tCA2DeC`) and `Serve Job Dhundo website API` bridge (`yEEG4Ps6BVz5NrVh`).

## Features
- **Multi-Platform Live Job Fetch (100% Real Data, Zero Mock Rows)**: Fetches real openings in parallel from **8 zero-key live sources** (**Remotive, Arbeitnow, Jobicy, Himalayas, RemoteOK**, plus direct official company ATS boards on **Greenhouse**, **Lever (India: Meesho, Paytm, CRED)**, and **Ashby (OpenAI, LangChain, Cohere, Perplexity, Supabase)**) + optional API-key aggregators (**Adzuna India, RapidAPI JSearch, SerpApi Google Jobs, Jooble India**), paired with 1-click filtered deep-search launchers for **LinkedIn, Naukri, Indeed India, Internshala, Wellfound, Glassdoor, Cutshort, and Instahyre**.
- **n8n Gmail Job-Alert Sync**: Draft workflow `Ingest job alerts from Gmail` (`E1ljboxJLAeqqI6m`) polls unread alert emails from LinkedIn/Naukri/Indeed/Internshala/Wellfound/Glassdoor/Cutshort/Instahyre, extracts only real explicitly stated jobs (skips scams, never fabricates), upserts into `job_hunt_log`, and marks emails read.
- **1-Click Apply & Direct Email**: Preview tailored `To / Subject / Body`, check duplicate-application and scam flags, send directly via n8n **Gmail**, open `mailto:`, or open the official job link.
- **Batch WhatsApp Queue**: Scans every job in your tracker with `apply_phone`, auto-cleans Indian 10-digit numbers to `+91`, blocks scam-flagged posts, generates personalized Hinglish/English drafts, launches `https://wa.me/<DIGITS>?text=...` in 1 click (free, zero ban risk), marks sent/applied (+7d follow-up), and lists skipped jobs missing numbers.
- **Embedded AI Career Assistant**: Slide-over drawer + full tab with voice mic/TTS. Connected to n8n `Serve Job Dhundo website API` (`GPT + web search + Postgres memory + job_hunt_log tools`) with smart local fallback when `.env` key is not set.
- **Smart JD / Post Parser**: Paste any job post from LinkedIn, Naukri, WhatsApp, or Telegram to auto-extract title, company, phone, email, URL, skills, match score, and scam warnings.
- **Responsive UI**: Desktop sidebar, tablet grid, mobile bottom navigation bar, plus Light & Dark themes.

## Quick Start

```bash
cd /home/toxsl/Desktop/job_dhundo/job_dhundo
source .venv/bin/activate
python3 manage.py migrate
python3 manage.py seed_jobs
python3 manage.py runserver 8000
```

Open `http://127.0.0.1:8000` (and Django Admin at `/admin/`).

## Connect Live n8n (`ai Career assistant` + `job_hunt_log` + Gmail)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Fill in `N8N_JOB_DHUNDO_API_KEY` with the value of your n8n `Header Auth account` credential (`X-Voice-Key`).
3. Restart `python3 manage.py runserver`.

Connected n8n resources:
- **Chat Assistant**: `ai Career assistant` (`k6WwtGaN5tCA2DeC`) — upgraded with batch `job_hunt_log` WhatsApp scan & published.
- **Website API Bridge**: `Serve Job Dhundo website API` (`yEEG4Ps6BVz5NrVh`) — `https://satish166.app.n8n.cloud/webhook/job-dhundo-api` (`list_jobs`, `upsert_job`, `send_email`, `chat`).
- **Data Table**: `job_hunt_log` (`vjavn11evlcHHt6F`).
