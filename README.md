# 🚀 Autonomous AI Job Application & Recruitment Suite

An enterprise-grade, multi-platform job application and recruitment outreach suite powered by **Multi-LLM Fallback (AWS Bedrock, Google Gemini, Groq, xAI Grok, and Local Ollama)**, **Playwright**, and **MongoDB**. 

It automates the full recruitment lifecycle across **LinkedIn** and **Wellfound (AngelList)**:
1. **Multi-Profile Architecture**: Run completely distinct candidate profiles (e.g. `devops`, `business_analyst`) with isolated MongoDB databases, tailored resumes, keywords, and session cookies.
2. **Scraping & Apollo Cache Extraction**: Scrapes live job feeds and recruiter posts with advanced anti-bot stealth and Next.js Apollo GraphQL cache parsing.
3. **Smart Relevance & Remote Filtering**: Matches profile skills, extracts experience constraints, and enforces remote/worldwide filters.
4. **Native Wellfound Auto-Apply**: Automates React modal applications, injects context-aware AI intro pitches, handles screening forms, and tracks application lifecycle statuses.
5. **Backlog Fast-Apply**: Instantly apply to unapplied database jobs (`--apply-only`) with custom batch limits (`--limit 20`) without repeating already attempted or unavailable listings.
6. **Recruiter Email Extraction & MX Verification**: Discovers recruiter emails in post text, checks DNS MX records, and filters disposable domains.
7. **AI Cold Outreach**: Generates spam-score 0, hyper-personalized cold emails with PDF resumes attached.
8. **Deduplication & Cooldown**: MongoDB tracks all past applications, external ATS redirects, ineligible roles, and sent emails to prevent duplicate outreach.

---

## 📌 Architecture & Pipeline Flow

```
                                  ┌────────────────────────┐
                                  │   CLI Orchestrator     │
                                  │   (--profile <name>)   │
                                  └───────────┬────────────┘
                                              │
               ┌──────────────────────────────┴──────────────────────────────┐
               ▼                                                             ▼
     [ profiles/devops ]                                           [ profiles/business_analyst ]
     DB: job_applier_devops                                        DB: job_applier_analyst
     Cookies: wf_cookies_devops.json                               Cookies: wf_cookies_analyst.json
               │                                                             │
               └──────────────────────────────┬──────────────────────────────┘
                                              │
               ┌──────────────────────────────┴──────────────────────────────┐
               ▼                                                             ▼
     [ LinkedIn Pipeline ]                                         [ Wellfound Pipeline ]
     Recruiter Post Scrape                                         Scrape / Backlog Mode
               │                                                             │
               └──────────────────────────────┬──────────────────────────────┘
                                              │
                                              ▼
                                  ┌────────────────────────┐
                                  │    Relevance Filter    │
                                  │ Keywords + Exp + Remote│
                                  └───────────┬────────────┘
                                              │
                     ┌────────────────────────┴────────────────────────┐
                     │                                                 │
                     ▼                                                 ▼
          [ Recruiter Outreach ]                             [ Wellfound Auto-Apply ]
                     │                                                 │
                     ▼                                                 ▼
          ┌─────────────────────┐                           ┌─────────────────────┐
          │ DNS MX Verification │                           │  React Modal Apply  │
          └──────────┬──────────┘                           │  JS Overlay Bypass  │
                     │                                      └──────────┬──────────┘
                     ▼                                                 │
          ┌─────────────────────┐                                      ▼
          │ Multi-AI Generation │                           ┌─────────────────────┐
          │ Bedrock/Gemini/Groq │                           │ Form Question Fill  │
          └──────────┬──────────┘                           │ + Custom AI Pitch   │
                     │                                      └──────────┬──────────┘
                     ▼                                                 │
          ┌─────────────────────┐                                      ▼
          │ SMTP Send + Resume  │                           ┌─────────────────────┐
          └──────────┬──────────┘                           │ Status Verification │
                     │                                      │ applied | ineligible│
                     │                                      │ not_available | etc │
                     │                                      └──────────┬──────────┘
                     │                                                 │
                     └────────────────────────┬────────────────────────┘
                                              │
                                              ▼
                                  ┌────────────────────────┐
                                  │    MongoDB Tracking    │
                                  │ Cooldown & Dedup State │
                                  └────────────────────────┘
```

---

## ✨ Key Highlights

- **Multi-Profile Isolation**:
  - Run independent job search campaigns under `profiles/<profile_name>/profile.env`.
  - Automatically isolates databases (`job_applier_devops` vs `job_applier_analyst`), session cookies, target keywords, resume PDFs, and sender emails.
- **Multi-Provider AI Fallback Cascade**:
  - Seamless fallback between **AWS Bedrock** (Claude 3.5 Sonnet / Haiku), **Google Gemini** (`gemini-2.5-flash`), **Groq / xAI Grok** (`openai/gpt-oss-120b`, `grok-2-latest`), and **Local Ollama** (`gemma3:27b`, `gpt-oss:20b`).
  - If a primary AI encounters rate limits or quota errors, the fallback AI engages automatically with zero downtime.
- **Wellfound Backlog Direct-Apply (`--apply-only`)**:
  - Skip scraping entirely and immediately process your unapplied MongoDB backlog.
  - Custom batch sizes (`--limit <N>`) and live status inspection (`--status`).
- **Terminal Status Tracking**:
  - Prevents ever retrying unavailable or ineligible jobs from the beginning.
  - Automatically classifies every job application into terminal states:
    - `applied`: Successfully submitted.
    - `external_ats`: Detected external redirect (Greenhouse, Lever, Ashby, Workday).
    - `ineligible`: Location restricted or visa sponsorship requirement mismatch.
    - `not_available`: Job expired, closed, or missing active apply button.
    - `already_applied`: Previously applied on Wellfound.
    - `failed`: Modal screening error (skippable by default; retriable with `--retry-failed`).
- **Worldwide Remote Targeting**:
  - Enforces remote/work-from-home verification when targeting global remote roles (`WELLFOUND_LOCATION=remote`).
- **Anti-Spam Verification & High Deliverability**:
  - Crafts RFC-compliant `multipart/mixed` and `multipart/alternative` cold emails with score-0 anti-spam heuristics.
  - Real-time DNS MX checks to protect sender domain reputation and eliminate bounces.

---

## 📂 Project Structure

```
├── main.py                     # Master orchestrator & LinkedIn entry point
├── config.py                   # Central configuration & profile loader
├── requirements.txt            # Python dependencies
├── .env.example                # Sample environment configuration template
├── .gitignore                  # Production git ignore (protects cookies, PDFs, keys)
│
├── profiles/                   # Multi-Candidate Profiles
│   ├── devops/
│   │   └── profile.env         # DevOps, Cloud, Platform & SRE profile
│   └── business_analyst/
│       └── profile.env         # Business & Data Analyst profile
│
├── wellfound/                  # Wellfound (AngelList) subsystem
│   ├── main.py                 # Wellfound runner (--apply-only, --status, --limit)
│   ├── config.py               # Wellfound settings & profile loader
│   ├── database/
│   │   └── mongo_handler.py    # Backlog queue, terminal statuses, cooldowns
│   ├── scraper/
│   │   ├── job_scraper.py      # Apollo GraphQL cache extractor (__NEXT_DATA__)
│   │   └── auto_apply.py       # Modal filler, JS click dispatch, note generator
│   ├── session/
│   │   ├── session_manager.py  # Profile-aware cookie loader
│   │   └── wf_cookies_*.json   # Saved session cookies per profile (gitignored)
│   └── tools/
│       ├── save_session.py     # Interactive login session saver (--profile <name>)
│       ├── check_mongo_applied.py      # Quick DB status check
│       └── sync_mongo_with_wellfound.py# Reconcile DB with live Wellfound applications
│
├── scraper/                    # LinkedIn subsystem
│   ├── linkedin_scraper.py     # Feed parser & scroll engine
│   ├── email_extractor.py      # Regex & heuristic email parser
│   └── session_manager.py      # Profile-aware LinkedIn cookie session
│
├── ai/                         # Multi-LLM Engine
│   ├── llm_handler.py          # Unified Bedrock ➔ Gemini ➔ Groq ➔ Ollama fallback
│   ├── ollama_handler.py       # Ollama integration
│   └── relevance_filter.py     # Keyword & experience parser
│
├── mailer/                     # Email Dispatch Subsystem
│   ├── smtp_handler.py         # Multi-part MIME SMTP mailer with PDF attachment
│   └── email_verifier.py       # Syntax, disposable email, and DNS MX verifier
│
├── database/                   # LinkedIn MongoDB Handler
│   └── mongo_handler.py        # Lead deduplication & email tracking
│
├── tools/
│   └── export_cookies.py       # Interactive LinkedIn session exporter
│
└── assets/                     # Resumes and documents
    └── *.pdf                   # Candidate PDF resumes (gitignored)
```

---

## 🛠️ Prerequisites

1. **Python 3.10+**
2. **MongoDB**: Running locally at `mongodb://localhost:27017` or via MongoDB Atlas.
3. **Playwright Chromium**:
   ```bash
   playwright install chromium
   ```
4. **AI Provider (at least one)**:
   - **Google Gemini**: Get an API key at [Google AI Studio](https://aistudio.google.com/).
   - **AWS Bedrock**: AWS IAM credentials with Bedrock Claude model access.
   - **GroqCloud / xAI**: Groq API key (`gsk_...`) or xAI Grok key.
   - **Ollama**: Local instance running `ollama run gemma3:27b` or `gpt-oss:20b`.
5. **Gmail SMTP App Password**:
   - Generate a 16-character App Password at [Google App Passwords](https://myaccount.google.com/apppasswords).

---

## ⚡ Quickstart

### 1. Installation

```bash
git clone https://github.com/sidharthhhh/job_applier.git
cd job_applier

# Create virtual environment
python -m venv .venv

# Activate virtual environment
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

# Install dependencies & Playwright
pip install -r requirements.txt
playwright install chromium
```

### 2. Configure Profiles

The project supports custom candidate profiles under `profiles/`:
- `profiles/devops/profile.env`: DevOps, SRE, Cloud, Platform & AI Engineering.
- `profiles/business_analyst/profile.env`: Customer Support/Success, Business & Data Analyst.

You can also configure the root `.env` as the default profile:
```bash
copy .env.example .env     # Windows
cp .env.example .env       # Linux / macOS
```

---

## 👤 Candidate Profile Setup

Each profile under `profiles/<profile_name>/profile.env` supports independent configuration:

```env
# ── Identity & Resume ─────────────────────────────────────
YOUR_NAME=Candidate Name
YOUR_ROLE=Business Analyst | Customer Support Specialist
YOUR_EXPERIENCE=2 years
YOUR_LOCATION=Remote (Worldwide / Anywhere)
YOUR_MOBILE=+91 XXXXXXXXXX
YOUR_NOTICE_PERIOD=Immediate joiner   # shown in emails only with --k8s
YOUR_LINKEDIN=https://www.linkedin.com/in/profile/
RESUME_PATH=assets/candidate_resume.pdf

# ── Keywords & Targeting ──────────────────────────────────
MAX_TARGET_EXPERIENCE=3
TARGET_ROLE_KEYWORDS=remote,customer support,customer success,business analyst,sql,power bi
WELLFOUND_ROLE_SLUGS=customer-support,customer-success-manager,business-analyst,data-analyst
WELLFOUND_LOCATION=remote

# ── Database & Outbound Email ─────────────────────────────
MONGO_DB=job_applier_candidate
SMTP_EMAIL=candidate@gmail.com
SMTP_PASSWORD=your_16_digit_app_password
WELLFOUND_EMAIL=candidate@gmail.com
WELLFOUND_PASSWORD=wellfound_password

# ── Screening / Job-Form Answers (Naukri apply forms) ─────
# Naukri auto-apply refuses to run until the first five are set.
CURRENT_CTC=6 LPA
EXPECTED_CTC=9 LPA
NOTICE_PERIOD=Immediate              # Immediate / 15 days / 30 days / 1 month
HIGHEST_QUALIFICATION=B.Tech in Computer Science
CURRENT_LOCATION=Bengaluru, India
OFFERS_IN_HAND=0
RELEVANT_EXPERIENCE=2 years
HAS_PF=true
WILLING_TO_RELOCATE=true
OTHER_SKILL_YEARS=1                  # years claimed for skills NOT in YOUR_SKILLS
CURRENT_COMPANY=                     # optional; otherwise answered "Available on request"
CORE_SKILLS=                         # optional extra skills to claim full experience for
```

Every Naukri screening answer (CTC, notice days, experience per skill, contacts, location) is derived from these fields and `YOUR_*`. Nothing personal is hardcoded in the code. Skills in `YOUR_SKILLS`, words from `YOUR_ROLE` (e.g. DevOps, Cloud, Platform, MLOps) and `CORE_SKILLS` get your full experience years. Other skills get `OTHER_SKILL_YEARS`. Unknown numeric/ID fields (pincode, PAN, dates) are left blank rather than guessed. Optional `screening_qa.json` at the project root can override specific questions (`{"keyword_qa_rules": [{"keywords": ["bond"], "answer": "No"}]}`).

---

## 🤖 AI Provider & Fallback Setup

Configure your primary and fallback AI models in `.env` or `profile.env`:

```env
# Primary Provider: bedrock | gemini | grok | ollama
AI_PROVIDER=bedrock

# Automatic Fallback if primary fails or runs out of quota
AI_FALLBACK_PROVIDER=gemini

# ── Gemini Configuration ──────────────────────────────────
GEMINI_API_KEY=AIzaSy...
GEMINI_MODEL=gemini-2.5-flash

# ── Groq / xAI Grok Configuration ────────────────────────
# Works with GroqCloud (gsk_...) or xAI (xai-...) keys automatically:
GROK_API_KEY=gsk_...
GROK_MODEL=openai/gpt-oss-120b

# ── AWS Bedrock Configuration ─────────────────────────────
AWS_REGION=ap-southeast-2
BEDROCK_MODEL_ID=anthropic.claude-3-5-sonnet-20241022-v2:0

# ── Local Ollama Configuration ────────────────────────────
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_MODEL=gemma3:12b
```

---

## 🔑 One-Time Login Session Setup

Saved session cookies allow the automator to run completely headlessly without re-prompting for logins or 2FA.

### LinkedIn Session
```powershell
# For default profile:
python tools/export_cookies.py

# For a specific profile:
python tools/export_cookies.py --profile business_analyst
```

### Wellfound Session
```powershell
# For default profile:
python wellfound/tools/save_session.py

# For a specific profile:
python wellfound/tools/save_session.py --profile business_analyst
```
*A browser will open. Log in to your account, verify the feed loads, then press **Enter** in your terminal. Cookies are saved to `wellfound/session/wf_cookies_<profile>.json`.*

### Naukri Session
```powershell
python naukri/tools/save_session.py                     # default profile
python naukri/tools/save_session.py --profile devops    # specific profile
```
*A visible Chrome opens on the Naukri login page. Log in (OTP if asked); cookies are saved automatically to `naukri/session/naukri_cookies_<profile>.json`.*

Remote Radar needs no login (public job APIs).

---

## 🚀 Daily Usage & CLI Guide

> Replace `devops` in the examples below with your own profile folder name under `profiles/`.
> Leave out `--profile` to use the root `.env` (the default profile).

### 0. Before Every Run

```powershell
# 1. Activate the virtual environment
.venv\Scripts\activate              # Windows (PowerShell)
source .venv/bin/activate           # Linux / macOS

# 2. Make sure MongoDB is running (otherwise you get "ServerSelectionTimeoutError ... localhost:27017")
docker start mongodb                                    # existing container
docker run -d --name mongodb -p 27017:27017 mongo:latest # first time only
docker update --restart unless-stopped mongodb          # optional: auto-start with Docker

# 3. See every available flag
python main.py --help
python wellfound/main.py --help
python naukri/main.py --help
python remote_radar/main.py --help
```

**One entry point, one platform per run:** `python main.py` = LinkedIn, `--wellfound`, `--naukri`, `--remote-radar`. `--profile`, `--dry-run`, `--k8s`, `--limit` and similar flags work with every platform that supports them.

**Shared rules across platforms**
- LinkedIn, Naukri and Remote Radar emails use the same AI writer and signature, and say where the job was seen (LinkedIn, Naukri.com, Remotive...).
- LinkedIn, Naukri and Remote Radar count `MAX_EMAILS_PER_DAY` per platform per day, across runs (Wellfound caps each run). `--limit` only lowers it for one run.
- `--k8s` is always opt-in. Without it, nothing Kubernetes-specific (queries, strict filter, "immediate joiner" line) is applied.
- Output is UTF-8, so `python main.py ... > run.log` works on Windows.

### ⚡ Command Cheat Sheet

| Goal | Command |
|---|---|
| **LinkedIn** — full run (scrape ➜ filter ➜ extract emails ➜ AI draft ➜ send) | `python main.py --profile devops` |
| LinkedIn — preview everything, send nothing | `python main.py --profile devops --dry-run` |
| LinkedIn — scrape & save emails only (no AI, no SMTP) | `python main.py --profile devops --scrape-only` |
| LinkedIn — send to saved backlog only (no browser) | `python main.py --profile devops --email-only` |
| LinkedIn — force scraping even if `SCRAPE_MODE=false` | `python main.py --profile devops --scrape` |
| LinkedIn — test SMTP login and exit | `python main.py --profile devops --test-smtp` |
| LinkedIn — DB stats (posts, pending, sent today) and exit | `python main.py --profile devops --status` |
| **LinkedIn — Kubernetes roles only** ☸️ | `python main.py --profile devops --k8s` |
| LinkedIn — Kubernetes only, preview | `python main.py --profile devops --k8s --dry-run` |
| LinkedIn — Kubernetes only, backlog | `python main.py --profile devops --k8s --email-only` |
| LinkedIn — Kubernetes only, scrape & save | `python main.py --profile devops --k8s --scrape-only` |
| **Wellfound** — full run (scrape ➜ apply ➜ cold email) | `python wellfound/main.py --profile devops` |
| Wellfound — apply to saved jobs only | `python wellfound/main.py --profile devops --apply-only` |
| Wellfound — queue / DB stats | `python wellfound/main.py --profile devops --status` |
| **Naukri** — full run (scrape ➜ auto-apply ➜ recruiter email) | `python main.py --naukri --profile devops` |
| Naukri — preview (no applying, no sending) | `python main.py --naukri --profile devops --dry-run` |
| Naukri — Kubernetes roles only ☸️ | `python main.py --naukri --profile devops --k8s` |
| Naukri — apply to saved jobs only | `python main.py --naukri --profile devops --apply-only --limit 20` |
| Naukri — scrape & save only | `python main.py --naukri --profile devops --scrape-only` |
| Naukri — DB stats | `python main.py --naukri --profile devops --status` |
| **Remote Radar** — fetch worldwide remote/contract ➜ CSV ➜ cold email | `python main.py --remote-radar --profile devops` |
| Remote Radar — preview | `python main.py --remote-radar --profile devops --dry-run` |
| Remote Radar — Kubernetes only ☸️ | `python main.py --remote-radar --profile devops --k8s` |
| Save LinkedIn login session | `python tools/export_cookies.py --profile devops` |
| Save Wellfound login session | `python wellfound/tools/save_session.py --profile devops` |
| Save Naukri login session | `python naukri/tools/save_session.py --profile devops` |

---

### 1. LinkedIn Automator (`main.py`)

#### Full Pipeline (Scrape ➜ Email)
Scrapes recruiter posts matching `LINKEDIN_SEARCH_QUERIES`, keeps relevant ones (keywords + experience), extracts emails, drafts with AI, and sends cold emails with your resume attached:
```powershell
python main.py                      # default profile (root .env)
python main.py --profile devops     # named profile
```

#### Dry Run (Recommended First)
Runs scraping, filtering, email verification, and AI drafting, then prints previews. **No emails are sent and nothing is marked as sent:**
```powershell
python main.py --profile devops --dry-run
python main.py --profile devops --email-only --dry-run   # preview the saved backlog
```

#### Scrape Only
Scrapes LinkedIn and saves posts + extracted emails to MongoDB as `pending`. Skips AI and SMTP, so SMTP credentials are not required:
```powershell
python main.py --profile devops --scrape-only
```

#### Backlog Email Mode
No browser. Sends to unsent `pending` emails already in MongoDB (respects `EMAIL_COOLDOWN_DAYS` and `MAX_EMAILS_PER_DAY`):
```powershell
python main.py --profile devops --email-only
```

#### Force Scrape
Overrides `SCRAPE_MODE=false` in your env for this run:
```powershell
python main.py --profile devops --scrape
```

#### Test SMTP Connection
Checks your SMTP login and exits:
```powershell
python main.py --profile devops --test-smtp
```

#### ☸️ Kubernetes-Only Mode (`--kubernetes` / `--k8s`)
Targets **only Kubernetes roles**. Everything below is active **only when you pass the flag**. Without it, the normal pipeline runs unchanged.

| What changes | With `--k8s` |
|---|---|
| Search queries | Replaced with precise K8s queries: exact titles (Kubernetes Engineer / Administrator, DevOps / SRE / Platform / Cloud Engineer + Kubernetes, EKS / AKS / GKE, OpenShift) + a contact phrase (`email`, `send resume`), plus "immediate joiner" searches and `#kubernetes`/`#k8s`/`#cka` hashtags |
| Relevance filter | Post must mention Kubernetes (kubernetes, k8s, EKS/AKS/GKE, OpenShift, Helm charts, CKA, …) **and** be hiring for a DevOps / SRE / Platform / Cloud / K8s role. A "Java Developer, Kubernetes is a plus" post is rejected |
| `--email-only` backlog | Only pending emails from Kubernetes posts are sent |
| Availability | If `YOUR_NOTICE_PERIOD` is set (e.g. `Immediate joiner`), each email states it in one sentence and the signature gets an `Availability:` line |
| Experience / seniority | Still enforced (`MAX_TARGET_EXPERIENCE`, `EXCLUDE_TITLE_KEYWORDS`) |

```powershell
python main.py --profile devops --k8s --dry-run                # 1. preview first
python main.py --profile devops --k8s                          # 2. scrape + email K8s roles
python main.py --profile devops --k8s --scrape-only            # scrape & save K8s leads only
python main.py --profile devops --k8s --email-only             # send to K8s leads in backlog
python main.py --profile devops --k8s --email-only --dry-run   # preview K8s backlog
python main.py --profile devops --kubernetes                   # long form, same as --k8s
```

Optional overrides in your profile env (comma-separated):
```env
YOUR_NOTICE_PERIOD=Immediate joiner        # used only with --k8s
KUBERNETES_SEARCH_QUERIES="#kubernetes #hiring,hiring \"Kubernetes Engineer\" email"
KUBERNETES_KEYWORDS=kubernetes,k8s,eks,aks,gke,openshift,helm chart,cka,ckad
```

#### LinkedIn CLI Flags Reference

| Flag | Description |
|---|---|
| `--profile <name>` | Load `profiles/<name>/profile.env` (separate DB, session & SMTP per profile) |
| `--dry-run` | Draft and preview emails, never send |
| `--scrape-only` | Scrape + save emails to MongoDB, skip AI & SMTP |
| `--email-only` | Skip scraping, send from MongoDB backlog |
| `--scrape` | Force scraping regardless of `SCRAPE_MODE` |
| `--test-smtp` | Test SMTP login and exit |
| `--status`, `--stats` | Show LinkedIn DB stats (posts, pending, sent today, replies) and exit. Never starts a run |
| `--kubernetes`, `--k8s` | Kubernetes roles only (queries, filter, backlog, availability line) |
| `--wellfound` | Run the Wellfound automator instead (same as `python wellfound/main.py`) |
| `--naukri` | Run the Naukri automator instead (see section 3) |
| `--remote-radar`, `--remote` | Run the Global Remote/Contract Radar instead (see section 4) |

`--scrape-only`, `--email-only` and `--scrape` can't be combined with each other. `--k8s` and `--dry-run` combine with any of them. The browser's visibility for LinkedIn comes from `HEADLESS` in `.env`.

---

### 2. Wellfound Automator (`wellfound/main.py`)

You can also run it from the root: `python main.py --wellfound ...` (or `python main.py --apply-only ...`) passes the Wellfound flags through.

#### Full Scrape & Apply Pipeline
Scrapes fresh listings, saves to MongoDB, applies to matches, and cold-emails recruiters:
```powershell
python wellfound/main.py --profile devops
```

#### Scrape Fresh Jobs Only
```powershell
python wellfound/main.py --profile devops --scrape-only
```

#### Direct Backlog Apply (Skip Scraping)
```powershell
python wellfound/main.py --profile devops --apply-only               # up to daily limit (default 40)
python wellfound/main.py --profile devops --apply-only --limit 15    # custom batch size
python wellfound/main.py --profile devops --apply-only --no-email    # apply, no cold emails
python wellfound/main.py --profile devops --apply-only --all-roles   # ignore keyword filter
python wellfound/main.py --profile devops --apply-only --headed      # watch the browser
```

#### Dry-Run Application Preview
```powershell
python wellfound/main.py --profile devops --apply-only --dry-run --limit 3
```

#### Re-attempt Failed Applications
Failed jobs and jobs without an apply button are skipped by default:
```powershell
python wellfound/main.py --profile devops --apply-only --retry-failed
```

#### Cooldown Override
```powershell
python wellfound/main.py --profile devops --apply-only --cooldown 14
```

#### Database & Queue Status
```powershell
python wellfound/main.py --profile devops --status
```

#### Wellfound CLI Flags Reference

| CLI Option | Description | Example |
|---|---|---|
| `--profile <name>` | Select candidate profile (`profiles/<name>/profile.env`) | `--profile devops` |
| `--apply-only`, `--unapplied`, `--backlog-only` | Apply directly to unapplied MongoDB jobs (skips scraping) | `--apply-only` |
| `--scrape-only` | Scrape job listings into MongoDB without applying | `--scrape-only` |
| `--limit <N>`, `--max <N>` | Cap applications for this run (overrides `WF_MAX_APPLIES_PER_DAY`) | `--limit 20` |
| `--status`, `--stats` | Show backlog stats, breakdown, and next unapplied jobs | `--status` |
| `--dry-run` | Preview application note & form answers without submitting | `--dry-run` |
| `--retry-failed` | Re-attempt jobs previously marked as failed | `--retry-failed` |
| `--all-roles`, `--no-filter` | Skip the keyword filter and apply to all unapplied jobs | `--all-roles` |
| `--no-email` | Skip recruiter email extraction & cold emails | `--no-email` |
| `--cooldown <days>` | Override re-apply cooldown (`WF_APPLY_COOLDOWN_DAYS`) | `--cooldown 14` |
| `--headed`, `--no-headless` | Show the browser window | `--headed` |

> `--k8s` has no effect on Wellfound runs (it works for LinkedIn, Naukri and Remote Radar).

---

### 3. Naukri Automator (`--naukri`)

Searches Naukri with `NAUKRI_KEYWORDS`, keeps jobs matching your keywords, seniority and `NAUKRI_MAX_TARGET_EXPERIENCE`, then:
1. Applies natively (1-click apply, then answers the screening chatbot/questionnaire **from your profile fields**).
2. Saves recruiter emails found on job pages/descriptions.
3. Verifies them via MX records, then drafts with your AI chain (Bedrock → Gemini → Grok) and sends with your resume attached.

Requires a saved Naukri session (`python naukri/tools/save_session.py --profile devops`). The browser runs **visible** by default because Naukri blocks headless browsers.

```powershell
python main.py --naukri --profile devops --dry-run                 # 1. preview: scrape + filter (saves jobs to DB), list jobs it WOULD apply to, preview emails
python main.py --naukri --profile devops                           # 2. full run
python main.py --naukri --profile devops --limit 15                # cap applications this run
python main.py --naukri --profile devops --apply-only              # skip scraping, apply to saved backlog
python main.py --naukri --profile devops --scrape-only             # scrape & save only
python main.py --naukri --profile devops --email-only              # only email saved recruiter emails
python main.py --naukri --profile devops --no-email                # apply, but no cold emails
python main.py --naukri --profile devops --k8s                     # Kubernetes roles only
python main.py --naukri --profile devops --k8s --dry-run           # preview Kubernetes run
python main.py --naukri --profile devops --status                  # DB stats & 24h quota
python naukri/main.py --profile devops ...                         # same flags, standalone
```

| Flag | Description |
|---|---|
| `--profile <name>` | Candidate profile (identity, screening answers, DB, cookies) |
| `--dry-run` | Scrape + filter, list jobs it would apply to, preview AI emails. Nothing is submitted or sent |
| `--apply-only`, `--backlog-only` | Skip scraping; apply to unapplied jobs already in MongoDB |
| `--scrape-only` | Scrape & save relevant jobs only |
| `--email-only` | Only email pending recruiter emails in MongoDB |
| `--limit <N>`, `--max <N>` | Max applications this run. The 24h quota `NAUKRI_MAX_APPLIES_PER_DAY` still applies |
| `--no-email` | Skip recruiter cold emails |
| `--k8s`, `--kubernetes` | Search `NAUKRI_KUBERNETES_KEYWORDS` + strict Kubernetes role filter (also filters the email backlog) |
| `--status`, `--stats` | Show Naukri DB stats and exit |
| `--headed` | Visible browser (already the default) |

**Safety:** a real (non-dry-run) apply stops with a clear error if `CURRENT_CTC`, `EXPECTED_CTC`, `NOTICE_PERIOD`, `HIGHEST_QUALIFICATION` or `CURRENT_LOCATION` is empty. It also stops when Naukri reports the daily apply limit. Collections: `naukri_scraped_jobs`, `naukri_applied_jobs`, `naukri_extracted_emails`, `naukri_sent_emails`.

---

### 4. Global Remote / Contract Radar (`--remote-radar`)

Pulls DevOps/Cloud roles from public remote-job APIs (`RR_SOURCES`: Himalayas, Remotive, Jobicy, RemoteOK, HN "Who is hiring", WeWorkRemotely, Working Nomads, Arbeitnow). It keeps worldwide-eligible roles that match your keywords and experience (contract/freelance first) and exports all links to `exports/remote_contract_jobs.csv` (`exports/remote_contract_jobs_k8s.csv` with `--k8s`). Then it cold-emails any founder/recruiter emails found, after MX verification. No login needed.

```powershell
python main.py --remote-radar --profile devops --dry-run           # fetch + CSV + preview emails
python main.py --remote-radar --profile devops                     # fetch + CSV + send emails
python main.py --remote-radar --profile devops --limit 5           # max 5 emails this run (daily MAX_EMAILS_PER_DAY still applies)
python main.py --remote-radar --profile devops --scrape-only       # fetch + CSV only
python main.py --remote-radar --profile devops --no-email          # same, explicit
python main.py --remote-radar --profile devops --apply-only        # skip fetch, use saved jobs
python main.py --remote-radar --profile devops --k8s               # Kubernetes roles only
python main.py --remote-radar --profile devops --sources himalayas --dry-run   # one job board only
python main.py --remote-radar --profile devops --sources himalayas,remotive    # several boards
python main.py --remote-radar --profile devops --k8s --scrape-only --open  # find jobs + open every apply link in your browser
python main.py --remote-radar --profile devops --title devops --scrape-only  # only titles containing "DevOps" (e.g. --title devops,sre)
python remote_radar/main.py --profile devops ...                   # same flags, standalone
```

Jobs restricted to a region (US-only, EU-only…) and senior/staff/lead titles are filtered out when `RR_MAX_TARGET_EXPERIENCE <= 3`. Remote Radar is **DevOps / Cloud / SRE / Platform focused**, separately from your LinkedIn keywords. Each board is queried with its DevOps filter (Jobicy `industry=devops`, RemoteOK `tag=devops/kubernetes/aws/cloud`, WeWorkRemotely DevOps/SysAdmin feed, Remotive `devops`, Himalayas search). A job must have a DevOps/Cloud/Infra word in its **title** (`RR_TITLE_KEYWORDS`). AI/ML/data titles are rejected unless they are also infra roles, e.g. "ML Platform Engineer" (`RR_EXCLUDE_TITLE_KEYWORDS`). Manager-level titles and country locks written in the title ("Remote, UK", "Eligible in Bulgaria") are skipped. Description keywords: `RR_TARGET_ROLE_KEYWORDS`. A `--k8s` run is a narrower view: it never deletes the jobs your normal runs saved.

`--sources` limits a run to specific boards (`himalayas, remotive, jobicy, remoteok, hn_hiring, weworkremotely, workingnomads, arbeitnow`) and exports to `exports/remote_contract_jobs_<sources>.csv`. Boards with search (Himalayas) are queried with `RR_SEARCH_KEYWORDS` (default: devops, kubernetes, site reliability, cloud engineer, platform engineer; `--k8s` uses `RR_KUBERNETES_SEARCH_KEYWORDS`). Himalayas jobs count only if open worldwide or to India.

> **Applying on Himalayas:** Himalayas has no single native form, because its Apply button goes to each company's own site (Greenhouse, Lever, Workday...), and its pages block bots (Cloudflare). Remote Radar finds and filters the jobs, gives you the apply links (console + CSV), and emails any recruiter addresses it finds. You submit the application on the company site.

---

### 5. Login Session Tools

```powershell
python tools/export_cookies.py                          # LinkedIn, default profile
python tools/export_cookies.py --profile devops         # LinkedIn, named profile
python wellfound/tools/save_session.py                  # Wellfound, default profile
python wellfound/tools/save_session.py --profile devops # Wellfound, named profile
python naukri/tools/save_session.py                     # Naukri, default profile
python naukri/tools/save_session.py --profile devops    # Naukri, named profile
```

---

### 6. Recommended Daily Routine

```powershell
docker start mongodb
.venv\Scripts\activate

# LinkedIn — Kubernetes roles, immediate joiner
python main.py --profile devops --k8s --dry-run     # check previews
python main.py --profile devops --k8s               # send

# Wellfound — applications
python wellfound/main.py --profile devops --status
python wellfound/main.py --profile devops --apply-only --limit 20

# Naukri — applications (Kubernetes roles)
python main.py --naukri --profile devops --k8s --dry-run
python main.py --naukri --profile devops --k8s --limit 20

# Remote Radar — worldwide remote / contract
python main.py --remote-radar --profile devops --dry-run
python main.py --remote-radar --profile devops
```

---

## 🐳 Docker (Production)

The app ships as a hardened container image: the official Playwright base (Chromium + Xvfb) pinned to the same version as `requirements.txt`, multi-stage build, non-root user `pwuser` (uid 1001), and tini as PID 1. **No secrets or personal data are baked into the image.** `.env`, `profiles/`, `assets/` and login sessions are mounted at runtime (see `.dockerignore`).

### How it runs
| Piece | Where |
|---|---|
| MongoDB 9.0 | `mongo` service with authentication, a named volume, a healthcheck, and the port bound to `127.0.0.1` only |
| App | `app` service: one-off CLI runs (`docker compose run --rm app ...`) |
| Browser | Runs under a virtual display (Xvfb), so "visible" mode works headlessly. Naukri needs this. |
| Config & secrets | `./.env`, `./profiles`, `./assets` mounted **read-only** |
| Login sessions | `./session` (LinkedIn), `./wellfound/session`, `./naukri/session` |
| Output | `./exports` (Remote Radar CSVs) |

### One-time setup
```powershell
# 1. Database credentials go in .env (already added for you; alphanumeric only)
#    MONGO_ROOT_USERNAME=jobapplier
#    MONGO_ROOT_PASSWORD=<long random string>

# 2. Log in on your PC (needs a visible browser / OTP — cannot be done inside Docker)
python tools/export_cookies.py --profile sidharth
python naukri/tools/save_session.py --profile sidharth
python wellfound/tools/save_session.py --profile sidharth

# 3. Start the database
docker compose up -d mongo
```

### Run
Use the published image (`ghcr.io/sidharthhhh/job_applier:latest`), or build it locally with `docker compose build app`.
```powershell
docker compose run --rm app --help
docker compose run --rm app --profile sidharth --status
docker compose run --rm app --profile sidharth --k8s                                # LinkedIn
docker compose run --rm app --naukri --profile sidharth --apply-only --limit 20     # Naukri
docker compose run --rm app --wellfound --profile sidharth --apply-only             # Wellfound
docker compose run --rm app --remote-radar --profile sidharth --scrape-only         # Remote Radar
docker compose run --rm app python naukri/main.py --profile sidharth --status       # any script
```
Every flag from the CLI guide above works after `docker compose run --rm app`.

### Behaviour in Docker
- `NON_INTERACTIVE=true`: if a login session has expired, the run **stops with a clear message** instead of waiting for a manual login. Re-run the login command on your PC (step 2), then run again.
- LinkedIn uses a separate Linux browser profile (`chrome-profiles` volume), seeded from your `session/<profile>/cookies.json`. Your Windows Chrome profile is never touched.
- Logs rotate (10 MB × 5). Memory is capped at 3 GB and CPU at 2 cores. `/dev/shm` is 1 GB for Chromium.

### Move your existing data into the Compose database
The Compose MongoDB starts empty. To copy your current data (from the old `mongodb` container on port 27017):
```powershell
docker compose up -d mongo
docker exec mongodb mongodump --archive=/tmp/backup.gz --gzip
docker cp mongodb:/tmp/backup.gz ./backup.gz
docker compose cp ./backup.gz mongo:/tmp/backup.gz
docker compose exec mongo sh -c 'mongorestore --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --archive=/tmp/backup.gz --gzip'
```
Running locally without Docker keeps using `mongodb://localhost:27017` from `.env`. The container's `MONGO_URI` is set by `compose.yaml`.

### Scheduling (daily runs)
The image is a batch job, so schedule it with your OS:
- **Windows Task Scheduler:** create a daily task that runs `docker compose -f C:\path\to\job_applier\compose.yaml run --rm app --naukri --profile sidharth --apply-only`
- **Linux cron:** `0 9 * * * cd /opt/job_applier && docker compose run --rm app --naukri --profile sidharth --apply-only >> run.log 2>&1`

---

## ⚙️ CI/CD (GitHub Actions)

| Workflow | Trigger | What it does |
|---|---|---|
| **CI** (`.github/workflows/ci.yml`) | Push to `feature/**`, `fix/**`, PRs to `main`, manual | 1. **gitleaks** secret scan of the full history<br>2. **ruff** lint + **pytest** (60 hermetic tests) on Python 3.12 & 3.13<br>3. **hadolint** Dockerfile lint<br>4. Image build (BuildKit + GitHub cache) + smoke tests: CLI starts, runs as non-root, Chromium launches headless & headed, **no secrets/personal files in the image**<br>5. **Trivy** CVE scan, uploaded to GitHub Security. Fails on fixable CRITICAL vulnerabilities. |
| **Release** (`.github/workflows/release.yml`) | Push to `main`, tags `v*.*.*`, manual | Runs CI as a gate, then builds and pushes to **GHCR** with tags (`latest`, `main`, `sha-xxxx`, semver), attaches **SBOM + SLSA provenance**, and **signs the image with cosign** (keyless, GitHub OIDC). |
| **Dependabot** (`.github/dependabot.yml`) | Weekly | Grouped update PRs for pip, the Docker base image, Compose images and GitHub Actions |

Supply-chain hardening: every action is pinned to a full commit SHA, workflow permissions are least-privilege (`contents: read` by default), and nothing personal ever reaches CI (all tests use fake data).

**Release a version:**
```powershell
git tag v1.0.0
git push origin v1.0.0      # → ghcr.io/sidharthhhh/job_applier:1.0.0, :1.0, :1, :latest
```

**Verify an image signature:**
```bash
cosign verify ghcr.io/sidharthhhh/job_applier:latest \
  --certificate-identity-regexp "https://github.com/sidharthhhh/job_applier/.github/workflows/release.yml@.*" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

**Run the checks locally:**
```powershell
pip install -r requirements-dev.txt
ruff check .
pytest
```

> `playwright` in `requirements.txt` and `PLAYWRIGHT_VERSION` in the `Dockerfile` must always match. Bump them together.

---

## 🛡️ Anti-Detection & Reliability Architecture

1. **React Modal Overlay Bypass**: Dispatches synthetic DOM events (`MouseEvent`, `dispatchEvent`) directly to bypass modal backdrop interceptors on Wellfound.
2. **React Controlled Input State**: Uses native prototype property setters (`HTMLTextAreaElement.prototype.value`) alongside `input` and `change` events so React form state synchronizes accurately.
3. **Apollo Cache Extraction**: Scrapes Wellfound's embedded `__NEXT_DATA__` JSON directly, bypassing CSS obfuscation, infinite scroll locks, and DOM parsing instability.
4. **Stealth Browser Context**: Automatically removes `navigator.webdriver`, configures realistic viewport dimensions, headers, and persistent cookies.
5. **Terminal Status State Machine**: Ensures unavailable, external, or restricted jobs are permanently flagged to avoid queue loops.

---

## 🔒 Security & Best Practices

- **Zero Accidental Leaks**: Profile files (`profiles/*`), credentials (`.env`), session cookies (`*cookies*.json`), and resumes (`assets/*.pdf`) are protected by `.gitignore`.
- **Safe Outbound Limits**: Default safety caps (`WF_MAX_APPLIES_PER_DAY=40`, `MAX_EMAILS_PER_DAY=30`) prevent account restrictions or spam flagging.
- **Compliance**: Adhere to the Terms of Service of respective platforms and email regulations (CAN-SPAM, GDPR).

---

## 📄 License & Ownership

**Copyright © 2026 Sidharth Shukla** ([@sidharthhhh](https://github.com/sidharthhhh)). Licensed under the [MIT License](LICENSE).

Built and maintained by Sidharth Shukla: the multi-platform automator (LinkedIn, Wellfound, Naukri, Remote Radar), Kubernetes mode, profile-driven screening, the Docker production image and the CI/CD pipeline.
The original LinkedIn automator is © 2026 Abhishek Kumar and is used under the MIT License.

You may use, modify and distribute this software. Any copy must keep the copyright notice above and the `LICENSE` file.
