# 🚀 Autonomous AI Job Application & Recruitment Suite

[![CI](https://github.com/sidharthhhh/job_applier/actions/workflows/ci.yml/badge.svg)](https://github.com/sidharthhhh/job_applier/actions/workflows/ci.yml)
[![Release](https://github.com/sidharthhhh/job_applier/actions/workflows/release.yml/badge.svg)](https://github.com/sidharthhhh/job_applier/actions/workflows/release.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)
[![GitHub stars](https://img.shields.io/github/stars/sidharthhhh/job_applier?style=social)](https://github.com/sidharthhhh/job_applier)

> 💙 **Built by job seekers, for job seekers.** Read our story, our vision, and a formal note to organisations: **[👉 Developer Vision](assets/DEVELOPER_VISION.md)**
> Feedback and ideas: **[swayam1044@gmail.com](mailto:swayam1044@gmail.com?subject=Job%20Applier%20feedback)** · If this helps you, please **⭐ star the repo**!

A multi-platform job search automation suite. It finds jobs that fit your profile, applies, researches the companies, and sends personalised cold emails with your resume. It's built on **Playwright**, **MongoDB** and a **multi-LLM fallback chain** (AWS Bedrock → Google Gemini → Groq/xAI Grok → local Ollama), ships as a hardened **Docker** image, and is tested and released through **GitHub Actions**.

| Platform | What it does | Run with |
|---|---|---|
| **LinkedIn** | Scrapes recruiter hiring posts → extracts emails → AI cold email with resume | `python main.py` |
| **Wellfound** | Scrapes startup jobs (title-filtered to your roles) → native auto-apply with AI intro note → recruiter email | `python main.py --wellfound` |
| **Naukri** | Scrapes jobs → native 1-click apply, answering screening forms from your profile → recruiter email | `python main.py --naukri` |
| **Remote Radar** | Worldwide remote/contract jobs from 8 public job boards (Himalayas, WeWorkRemotely, Remotive, …) → CSV of apply links + recruiter email | `python main.py --remote-radar` |
| **Company Intel** | Researches companies (YC, Wellfound, job boards): founders + LinkedIn/X, public emails, socials, funding, open jobs | `python main.py --company-intel` |

**Key capabilities**
1. **Multiple candidate profiles:** e.g. `sidharth` (DevOps) and `sidharth_fullstack` (backend), each with its own target roles, skills, pitch, resume and logins.
2. **Precise targeting:** role filters on job titles, experience and seniority limits, remote/India eligibility, and an optional **Kubernetes-only mode** (`--k8s`).
3. **Profile-driven screening answers:** CTC, notice period, experience per skill, location and so on. Nothing personal is hardcoded.
4. **No repeat emails, ever:** one shared guard checks every platform's and profile's send history before any email goes out.
5. **Safe by default:** `--dry-run` everywhere, daily caps, login sessions saved per profile, robots.txt-respecting research, and secrets that never leave your machine.

---

## 🆕 What's New

**New platforms & features**
- **Every platform follows your profile; nothing about any field is built in:**
  - LinkedIn, Naukri, Remote Radar and Company Intel take their search terms, title filters and job keywords from the profile's own `YOUR_ROLE` titles (and `TARGET_ROLE_KEYWORDS`) unless you set them. A support specialist or data analyst profile works without copying anyone's DevOps lists.
  - Remote Radar asks two new optional questions: `RR_BOARD_CATEGORIES` (which category of each job board to search, e.g. `remotive:devops`, `wwr:remote-customer-support-jobs`) and `RR_EXCLUDE_UNLESS` (words that keep an excluded title). See the questions in `profiles/_template/profile.env.example`.
  - Words of your own titles are never filtered out: a support profile keeps "Customer Support" jobs, a team lead keeps "Lead" titles.
- **All saved logins live in one folder, `session/`:** LinkedIn per profile, `session/naukri/`, `session/wellfound/`. It is created by the first login you save.
- **Wellfound scraping follows your profile:**
  - `--profile <name>` searches only that person's role pages. Without `WELLFOUND_ROLE_SLUGS`, pages are built from the profile's own `YOUR_ROLE` and `TARGET_ROLE_KEYWORDS` titles. Nothing about any field (DevOps, support, analytics…) is built in.
  - **Answer a few questions in `profile.env`** instead of anything being hard-coded: your job titles, "any software/tech job?" (`WF_ANY_TECH_JOB`), co-founder posts, equity-only/unpaid, volunteer, internships and contract jobs. Unanswered questions use sensible defaults: no co-founder, equity-only, volunteer or intern posts, and contract jobs allowed.
  - **Scrape broadly, apply strictly:** every listing that is one of your roles is saved, so extra jobs are fine. Only jobs that fit **all** your answers are applied to. Each startup's other openings (sales, design…) are never saved.
  - **Only the roles you search for:** a title must be for a role your own search names (engineer, analyst, manager, specialist…). A DevOps engineer never gets "DevOps Recruiter", and an operations analyst never gets "Security Operations Engineer". To include a role, add it to your search.
  - Saved jobs remember which profile's search found them (`scraped_for`). See [Only your roles are scraped and applied to](#only-your-roles-are-scraped-and-applied-to).
- **LinkedIn runs survive a stop and never repeat a search:**
  - Posts **and** emails are saved to MongoDB after **every** search query, so stopping mid-run (Ctrl+C or closing the window) loses at most the query in progress.
  - Finished queries are remembered in MongoDB (`scrape_query_state`), so a restart skips queries searched in the last `LINKEDIN_QUERY_COOLDOWN_HOURS` (default 12) and resumes where it stopped. `--rescrape` searches everything again, and `--status` shows the progress.
  - Images and videos are skipped while reading search results (`LINKEDIN_BLOCK_MEDIA=true`), which cuts browser RAM and bandwidth on long runs. Login and security pages still load normally. See [Stop anytime & resume](#stop-anytime--resume-no-repeated-searches).
- **Smarter Wellfound application questions:** every question in the apply form is read with its options and answered from your profile:
  - **Facts** come from rules: phone, email, salary, notice period, years per skill, relocation.
  - **Links** come from your profile: LinkedIn, GitHub, portfolio, X/Twitter, LeetCode, Kaggle, blog and more. A link you haven't set is left blank, never faked.
  - **Work authorization and sponsorship** are answered truthfully for the country named (`WORK_AUTHORIZED_COUNTRIES`).
  - **Diversity (EEO) questions** get "prefer not to say".
  - **Everything else** goes to the AI in one request per form, limited to the options offered.
  - **No more blanket answers:** no "Yes" in text boxes, no ticking every skill, and a yes/no question that can't be decided truthfully is left unanswered instead of guessed.
- **Naukri automator** (`--naukri`): native 1-click apply that answers screening chatbots and forms from your profile (CTC, notice period, experience per skill, location…), detects Naukri's real daily-limit notice, and keeps one saved login per profile.
- **Remote Radar** (`--remote-radar`): worldwide remote/contract jobs in your field from 8 public job boards, keeping only roles open worldwide or to India. Supports `--sources`, `--title`, `--open` and `--k8s`, and writes a separate CSV per run type.
- **Company Intel** (`--company-intel`): researches companies from YC, Wellfound and the job boards (merged per company) or from your own list, collecting founders with LinkedIn/X/GitHub, public emails, socials, funding mentions, open jobs, plus **company & product information** and **AI outreach** (one personalised email per company to a founder or company inbox, never repeated, 30 s+ gaps): products and features, pricing, open-source projects, and an AI summary of what they build and how you fit.
- **Kubernetes mode** (`--k8s`) for LinkedIn, Naukri and Remote Radar, with an "immediate joiner" line added to emails only in this mode.
- **No API key? Assisted mode:** use your ChatGPT / Claude / Gemini account by copy-paste (`--ai assisted`), with one paste for up to 10 outreach emails (`--assisted-batch`). See [No API key? Start here](#-no-api-key-start-here).
- **Claude & ChatGPT** join Bedrock, Gemini, Grok and Ollama. Switch each provider on or off with `ENABLE_<NAME>`, or pick them per run with `--ai claude,openai`. See [AI Provider Setup](#-ai-provider--fallback-setup).
- **Multiple tracks per person:** e.g. `sidharth` (DevOps) and `sidharth_fullstack` (backend/Node.js/system design) sharing one history.
- **Docker + CI/CD:** non-root Playwright image with Xvfb, a Compose stack with authenticated MongoDB, and GitHub Actions for lint, type checks, 771 tests, gitleaks, Trivy, a signed GHCR release, and Dependabot.
- **AI guardrails everywhere:** untrusted job/company text can't steer the AI, and unsafe AI output (secrets, placeholders, injected text, stray contact details) never reaches an email or an application form. See [Security](#-security--best-practices).
- **MIT `LICENSE`** with ownership details.

**Fixes that change behaviour**
- **No repeat emails, ever.** Previously Wellfound never marked leads as sent, and platforms didn't share their send history, so recruiters could be emailed again. Now one guard in the mailer checks every platform and profile, plus a global ledger. Stale "pending" leads were repaired. `EMAIL_RECONTACT_DAYS` re-enables follow-ups if you want them.
- **Wellfound applies only to your roles.** The old filter matched any keyword anywhere in the description and accepted ~42% of all jobs, including Sales, Support and Director posts. Now the job **title** decides (`WF_TITLE_KEYWORDS`), with seniority and non-engineering titles excluded, and scraping saves only matching jobs.
- **Remote Radar keeps only your titles:** a job's title must be one of yours, and country locks written in the title are respected. The built-in DevOps lists are gone: if you relied on them, put your lists in your profile (`RR_TITLE_KEYWORDS`, `RR_EXCLUDE_TITLE_KEYWORDS`, `RR_BOARD_CATEGORIES`; the DevOps example is in `.env.example`).
- **Naukri finds more jobs.** The cap now applies per keyword; it used to be one shared budget across all keywords.
- **Wellfound emails use the selected profile's** sender, name and pitch (they used to always use the default `.env`).
- **Playwright version has one source of truth** (`requirements.txt`); CI builds on the matching browser image.

---

## 📌 Architecture

```
                          python main.py  [--profile <name>]  [--k8s]  [--dry-run]
                                              │
        ┌──────────────┬──────────────┬───────┴───────┬────────────────┬──────────────────┐
        ▼              ▼              ▼               ▼                ▼                  │
   [ LinkedIn ]   [ Wellfound ]   [ Naukri ]   [ Remote Radar ]  [ Company Intel ]        │
   recruiter      startup jobs    jobs +       8 public job      YC · Wellfound ·         │
   posts          (Apollo data)   screening    board APIs/RSS    boards · your domains    │
        │              │              │               │                │                  │
        └──────────────┴──────┬───────┴───────────────┘                │                  │
                              ▼                                        ▼                  │
                ┌──────────────────────────┐        ┌───────────────────────────────┐     │
                │  Role / relevance filter │        │ Website · founders · emails · │     │
                │ title · exp · remote·k8s │        │ socials · funding · open jobs │     │
                └────────────┬─────────────┘        └───────────────┬───────────────┘     │
                ┌────────────┴─────────────┐                        │                     │
                ▼                          ▼                        ▼                     │
       [ Native auto-apply ]   [ Recruiter email: MX check ]   exports/*.csv / *.json     │
       Wellfound · Naukri      AI chain (6 AIs + you) + guardrails                        │
                │              Duplicate guard → SMTP + resume                            │
                └────────────┬─────────────┘                                              │
                             ▼                                                            │
                ┌──────────────────────────────────────────────────┐                      │
                │ MongoDB: jobs · applications · leads · sends ·    │◀─────────────────────┘
                │ send ledger (no repeats) · company profiles       │   profiles/<name>/profile.env
                └──────────────────────────────────────────────────┘   (identity, roles, secrets)
```

---

## ✨ Key Highlights

- **Multi-profile:** `profiles/<name>/profile.env` holds a complete candidate: identity, skills, pitch, target roles per platform, screening answers, SMTP and logins. Profiles for the same person can share one database, so applications and emails are never duplicated across them.
- **Multi-provider AI fallback:** AWS Bedrock → Google Gemini → Claude → ChatGPT → Groq/xAI Grok → local Ollama, each switchable with `ENABLE_<NAME>` or chosen per run with `--ai`. If one is down or out of quota, the next takes over automatically. With no API key, **assisted mode** lets you use your ChatGPT, Claude or Gemini account by copy-paste. Emails mention where the job was seen (LinkedIn, Naukri.com, Remotive…).
- **Resumable LinkedIn scraping:** results are saved after every search query, and finished queries are skipped on restart, so long runs can be stopped at any time without losing data or repeating searches.
- **Truthful application forms:** Wellfound questions are answered from your profile (links, salary, notice, experience, work authorization) and the AI. Text boxes never get a bare "Yes", and claims you can't back up are never made.
- **Title-based role filters:** a job counts only if its *title* is one of your roles (e.g. Wellfound `WF_TITLE_KEYWORDS`, Remote Radar `RR_TITLE_KEYWORDS`), with seniority and non-engineering titles excluded when you target ≤3 years.
- **Kubernetes mode (`--k8s`):** on LinkedIn, Naukri and Remote Radar it switches to Kubernetes searches and a strict Kubernetes-role filter, and adds an "immediate joiner" line to emails. Off unless you pass the flag.
- **Native auto-apply with status tracking:** `applied`, `external_ats`, `ineligible`, `not_available`, `already_applied`, `failed` (retry with `--retry-failed`). Naukri detects its real daily-limit notice and stops cleanly.
- **Deliverability:** RFC-compliant multipart emails, spam-word checks, DNS MX verification and human-like send delays. The duplicate guard is enforced inside the mailer and refuses to send if the send history can't be checked.
- **Company Intel:** builds research profiles from open, official sources only. Emails are only those companies publish; nothing is guessed.
- **Production-ready:** pinned dependencies, 771 tests, ruff + mypy, a multi-stage non-root Docker image with Xvfb, a Compose stack with authenticated MongoDB, and SHA-pinned GitHub Actions with gitleaks, Trivy, SBOM, provenance and cosign signing.

---

## 📂 Project Structure

```
├── main.py                     # `python main.py ...` = `job-applier ...` (3-line shim)
├── engine/                     # Shared product code (never imports personal/)
│   ├── cli.py                  # The `job-applier` command: one parser for every platform, then routing
│   ├── core/                   # config.py (Config: root .env < profile.env < shell), assembled from settings/
│   │                           # (candidate, targeting, ai); paths.py (data folder), log.py (secrets masked)
│   ├── ai/                     # router (provider chain), providers/ (bedrock, gemini, claude, openai_api, grok,
│   │                           # ollama, assisted + clipboard), email_writer + email_templates + spam_check,
│   │                           # guardrails, form_answers (application questions), relevance filters
│   ├── mail/                   # smtp_handler (MIME, signature, resume), sent_registry (global "already emailed"
│   │                           # guard), email_verifier (syntax + DNS MX)
│   ├── research/               # Company Intel: sources, website resolver, extractors, enrichers, outreach
│   └── discovery/              # Remote Radar: public job-board feeds, filters, CSV export
├── personal/                   # Bots that log in with your own accounts: your use only, never packaged
│   ├── linkedin/               # Hiring-post scraper, email extractor, sessions, MongoDB, the email pipeline
│   ├── wellfound/              # Apollo-data scraper, auto-apply, role_filter.py, sessions
│   └── naukri/                 # Scraper, auto-apply + screening-form solver, sessions
├── scripts/                    # linkedin_login.py, naukri_login.py, wellfound_login.py (save a login session)
├── tests/                      # 771 hermetic tests (MongoDB-backed ones use a throwaway DB)
│
├── requirements.txt            # Pinned runtime deps (Playwright version = Docker base image)
├── requirements-dev.txt        # pytest, ruff, mypy
├── pyproject.toml              # Package metadata, `job-applier` command, ruff, mypy & pytest config
├── .env.example                # Every setting, documented
├── Dockerfile  compose.yaml  docker/entrypoint.sh  .dockerignore
├── .github/workflows/          # ci.yml (lint/test/scan/build) · release.yml (GHCR + signing)
├── .github/dependabot.yml
│
│   Your data (gitignored; in this folder or in JOB_APPLIER_HOME):
├── .env                        # You create it: copy of .env.example
├── profiles/
│   ├── _template/profile.env.example   # Copy to profiles/<name>/profile.env (the template is tracked)
│   └── <name>/profile.env              # You create these: one per person / job track
├── assets/                     # You add your resume here (the folder itself is in the repo)
├── session/                    # Created by the first saved login: LinkedIn (per profile), naukri/, wellfound/
├── exports/                    # Created by the first run that exports (CSV/JSON)
└── logs/                       # Created by the first run: one log file per run, secrets masked
```

---

## 🛠️ Prerequisites

1. **Python 3.12+**
2. **MongoDB:** local at `mongodb://localhost:27017` (e.g. `docker run -d --name mongodb -p 27017:27017 mongo:9.0`), MongoDB Atlas, or the bundled `compose.yaml`. Databases and collections are created automatically.
3. **Playwright Chromium:** `python -m playwright install chromium`. Rerun it whenever the Playwright version in `requirements.txt` changes.
4. **AI provider (at least one):**
   - **Google Gemini:** API key from [Google AI Studio](https://aistudio.google.com/).
   - **AWS Bedrock:** a Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`) with model access.
   - **GroqCloud / xAI:** a Groq key (`gsk_...`) or an xAI Grok key.
   - **Claude / ChatGPT:** an Anthropic (`ANTHROPIC_API_KEY`) or OpenAI (`OPENAI_API_KEY`) key, switched on with `ENABLE_CLAUDE` / `ENABLE_OPENAI`.
   - **Ollama:** a local instance, e.g. `ollama run gemma3:27b`.
   - **No key at all:** assisted mode uses your ChatGPT / Claude / Gemini account by copy-paste (see [No API key? Start here](#-no-api-key-start-here)).
5. **Gmail SMTP App Password:** a 16-character App Password from [Google App Passwords](https://myaccount.google.com/apppasswords).
6. *(Optional)* **Docker** for the containerised setup.

---

## ⚡ Quickstart

### 1. Installation

```powershell
git clone https://github.com/sidharthhhh/job_applier.git
cd job_applier

python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Windows (PowerShell)
# source .venv/bin/activate           # Linux / macOS

pip install -e .                      # pinned requirements + the `job-applier` command
python -m playwright install chromium
```

`job-applier` is the same command as `python main.py`: every example in this README works with either (`job-applier --wellfound --profile myname --status`). Already have a checkout? Run `pip install -e .` once after pulling. Your settings and data (`.env`, `profiles/`, sessions, `exports/`, `assets/`) are read from this folder, whatever folder you run the command from. To keep them somewhere else, set `JOB_APPLIER_HOME` in your shell (e.g. `$env:JOB_APPLIER_HOME="D:/job-data"`); relative paths such as `RESUME_PATH=assets/resume.pdf` then mean inside that folder.

### 2. Configure

```powershell
copy .env.example .env                                     # shared settings: AI keys, MongoDB, defaults
mkdir profiles\myname
copy profiles\_template\profile.env.example profiles\myname\profile.env   # your identity, roles, SMTP, screening answers
copy C:\path\to\your_resume.pdf assets\resume.pdf          # RESUME_PATH=assets/resume.pdf (each profile can name its own file)
```
Run every command with `--profile myname`. If you leave out `--profile`, the root `.env` is used as the default profile.

In your profile, set at least `YOUR_NAME`, `YOUR_ROLE` (your job titles, e.g. `Data Analyst | Support Specialist`), `SMTP_EMAIL` and `SMTP_PASSWORD`. Search terms and filters for every platform are derived from `YOUR_ROLE`. Naukri auto-apply also needs the screening answers (see [Candidate Profile Setup](#-candidate-profile-setup)); everything else in the template is optional.

**No other folders to create.** `session/` (saved logins), `logs/` and `exports/` are created automatically the first time a login is saved or a run writes output, and MongoDB creates its databases on first use.

### 3. First run (safe)

```powershell
python main.py --profile myname --test-smtp     # check your Gmail login works
python main.py --profile myname --dry-run       # LinkedIn preview: nothing is sent
```

---

## 👤 Candidate Profile Setup

Each profile under `profiles/<name>/profile.env` is one complete candidate setup (start from `profiles/_template/profile.env.example`):

```env
# ── Identity, pitch & resume (used in every email and form) ──
YOUR_NAME=Candidate Name
YOUR_ROLE=DevOps & Cloud Engineer
YOUR_EXPERIENCE=2 years
YOUR_SKILLS=Kubernetes, Docker, AWS, Terraform, CI/CD, GitHub Actions, Prometheus, Grafana, Python, Linux
YOUR_VALUE_PROPOSITION=One or two sentences on what you've built and run
YOUR_MOBILE=+91 XXXXXXXXXX
YOUR_LINKEDIN=https://www.linkedin.com/in/profile/
YOUR_GITHUB=https://github.com/you
YOUR_PORTFOLIO=https://you.dev
# optional links typed into application forms that ask for them (blank = left empty, never faked):
# YOUR_TWITTER, YOUR_GITLAB, YOUR_LEETCODE, YOUR_HACKERRANK, YOUR_STACKOVERFLOW, YOUR_KAGGLE, YOUR_BLOG,
# YOUR_DRIBBBLE, YOUR_BEHANCE, YOUR_YOUTUBE, YOUR_RESUME_URL, YOUR_OTHER_LINKS="Codeforces=https://…"
YOUR_NOTICE_PERIOD=Immediate joiner   # added to emails only with --k8s
RESUME_PATH=assets/resume.pdf

# ── What to target (per platform) ─────────────────────────
MAX_TARGET_EXPERIENCE=3
TARGET_ROLE_KEYWORDS=devops,sre,kubernetes,terraform,aws,platform engineer    # LinkedIn/Naukri relevance
EXCLUDE_TITLE_KEYWORDS=director,vp,principal,head of,chief
LINKEDIN_SEARCH_QUERIES="#devops #hiring,hiring \"DevOps Engineer\" email"
WELLFOUND_ROLE_SLUGS=devops-engineer,site-reliability-engineer,platform-engineer
WF_TITLE_KEYWORDS=devops,sre,site reliability,platform engineer,cloud engineer   # Wellfound: title must match
NAUKRI_KEYWORDS=devops engineer,aws devops engineer,site reliability engineer,terraform,grafana
# RR_TITLE_KEYWORDS=devops,sre,platform,cloud     # Remote Radar title filter (left out → your YOUR_ROLE titles)
# RR_BOARD_CATEGORIES=remotive:devops,remoteok:devops,wwr:remote-devops-sysadmin-jobs   # board categories

# ── Database & outbound email ─────────────────────────────
MONGO_DB=job_applier_candidate        # profiles of the SAME person should share one DB (no duplicate applies/emails)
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

# ── Application forms (Wellfound & other ATS) — all optional ──
WORK_AUTHORIZED_COUNTRIES=India      # "authorized to work in X?" / "need sponsorship?" are answered truthfully
EXPECTED_SALARY=                     # e.g. USD 25-35k/year for international roles (default: EXPECTED_CTC)
YOUR_COUNTRY=                        # default: inferred from your location or a +91 number
YOUR_TIMEZONE=                       # default: IST (UTC+5:30) for India
```

Every Naukri screening answer (CTC, notice days, experience per skill, contacts, location) is derived from these fields and `YOUR_*`. Nothing personal is hardcoded in the code. Skills in `YOUR_SKILLS`, words from `YOUR_ROLE` (e.g. DevOps, Cloud, Platform, MLOps) and `CORE_SKILLS` get your full experience years. Other skills get `OTHER_SKILL_YEARS`. Unknown numeric/ID fields (pincode, PAN, dates) are left blank rather than guessed. Optional `screening_qa.json` at the project root can override specific questions (`{"keyword_qa_rules": [{"keywords": ["bond"], "answer": "No"}]}`).

**Two tracks, one person:** create one profile per job track and point both at the same `MONGO_DB`. For example, `sidharth` (DevOps/Cloud) and `sidharth_fullstack` (backend/Node.js/system design) each get their own role, skills, pitch and targets. Application history, email cooldowns and the no-repeat guard are shared, so no company or recruiter is contacted twice. Saved logins (`session/<profile>/cookies.json`, `session/naukri/naukri_cookies_<profile>.json`) can be copied between them.

**Adding a new person:** copy `profiles/_template`, fill in `YOUR_ROLE`, `TARGET_ROLE_KEYWORDS`, the identity fields and logins. The rules that keep people apart:

| Rule | What it means |
|---|---|
| **The root `.env` belongs to the default person only** | A named profile never inherits identity, contact details, SMTP/Naukri/Wellfound logins, or search keywords from the root `.env`. If your profile leaves `YOUR_MOBILE` out, it stays empty; it never becomes someone else's number. Shared infrastructure (MongoDB URI, AI keys) still comes from the root. |
| **Own database by default** | Without `MONGO_DB`, a profile uses `job_applier_<profile>`, so its send history, applications and outreach are its own. Only point profiles of the **same person** at one database. |
| **Defaults follow your role** | Nothing about any field is built in. If a profile doesn't set `TARGET_ROLE_KEYWORDS`, `LINKEDIN_SEARCH_QUERIES`, `NAUKRI_KEYWORDS`, `RR_*`, `CI_*` or `WELLFOUND_ROLE_SLUGS`, they're derived from its own `YOUR_ROLE` (and `TARGET_ROLE_KEYWORDS`). This applies to the default person too. For example, "Business & Data Analyst \| Customer Operations & Support Specialist" searches business analyst, data analyst, support specialist, customer support… Exclusion lists (`RR_EXCLUDE_TITLE_KEYWORDS`) and board categories (`RR_BOARD_CATEGORIES`) are empty unless the profile answers them (see the questions in `profiles/_template/profile.env.example`). Words of your own titles are never filtered out: a support profile keeps "Customer Support" jobs, a team lead keeps "Lead" titles. |
| **Shared company data is re-checked per profile** | Company Intel records can be shared by two tracks of one person. Matching jobs are re-matched with the **sending** profile's keywords, and the AI's "why you fit" line is used only by the profile it was written for. |
| **AI guardrails use your profile** | Secrets checked are the active profile's; Naukri answers may contain only that profile's own contact details; fallback templates use that profile's role and skills. |

---

## 🤖 AI Provider & Fallback Setup

Six providers are supported: **AWS Bedrock, Gemini, Claude (Anthropic), ChatGPT (OpenAI), Grok/Groq, and Ollama**. Every AI call (emails, Naukri answers, Wellfound notes, Company Intel summaries and outreach) tries them in order; the first answer that passes the guardrails is used, and if none answers, your profile templates are used.

**Switch each provider on or off** in `.env`:

| Provider | Switch | Default | Needs |
|---|---|---|---|
| Bedrock | `ENABLE_BEDROCK` | on | `AWS_BEARER_TOKEN_BEDROCK` |
| Gemini | `ENABLE_GEMINI` | on | `GEMINI_API_KEY` |
| **Claude** | `ENABLE_CLAUDE` | **off** | `ANTHROPIC_API_KEY` (model `CLAUDE_MODEL`, default `claude-opus-5-5`) |
| **ChatGPT** | `ENABLE_OPENAI` | **off** | `OPENAI_API_KEY` (model `OPENAI_MODEL`, default `gpt-4.1-mini`) |
| Grok / Groq | `ENABLE_GROK` | on | `GROK_API_KEY` |
| Ollama | `ENABLE_OLLAMA` | on | a running Ollama (`OLLAMA_BASE_URL`) |

A provider that's switched on but has no key is skipped. **Order:** `AI_PROVIDER` first, then `AI_FALLBACK_PROVIDER`, then any provider you switched on with `ENABLE_<NAME>=true`, then Grok and Ollama, the same as before. **With no switches set, the order is exactly what it was before Claude/ChatGPT were added.** A test checks this against the old code for 240 setting combinations.

**Pick providers for one run** with `--ai` (exact order; listing a provider turns it on for that run):

```bash
python main.py --profile sidharth --ai claude,openai                     # LinkedIn: Claude, then ChatGPT
python main.py --naukri --profile sidharth --ai chatgpt,gemini           # aliases: chatgpt=openai, anthropic=claude
python main.py --company-intel --outreach --dry-run --ai claude          # Claude only (then templates)
```

The same can be fixed for every run with `AI_PROVIDERS=claude,openai,gemini` in `.env`. Each run prints the active chain and every provider's on/off and key status (keys are never printed).

**Claude notes:** it uses the official `anthropic` SDK. `CLAUDE_EFFORT` (`low` by default) sets how much it thinks, and `low` keeps short emails fast and cheap. On models that support it, a request declined by Claude's safety checks is retried on a fallback Claude model automatically; if it's still declined, the next provider in the chain is used. **ChatGPT notes:** `gpt-5*` / `o*` reasoning models are handled automatically (no temperature, extra room for reasoning tokens).

```env
# Primary Provider: bedrock | gemini | claude | openai | grok | ollama
AI_PROVIDER=bedrock

# Automatic Fallback if primary fails or runs out of quota
AI_FALLBACK_PROVIDER=gemini

# ── On/off switches ───────────────────────────────────────
ENABLE_CLAUDE=true
ENABLE_OPENAI=true

# ── Claude & ChatGPT ──────────────────────────────────────
ANTHROPIC_API_KEY=sk-ant-...
CLAUDE_MODEL=claude-opus-5-5
CLAUDE_EFFORT=low
OPENAI_API_KEY=sk-...
OPENAI_MODEL=gpt-4.1-mini

# ── Gemini Configuration ──────────────────────────────────
GEMINI_API_KEY=AIzaSy...
GEMINI_MODEL=gemini-2.5-flash

# ── Groq / xAI Grok Configuration ────────────────────────
# GroqCloud and xAI both work: the provider is detected from the key itself.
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

## 🆓 No API key? Start here

You don't need a paid AI API. Pick one:

| Option | Cost | Setup |
|---|---|---|
| **Gemini free key** (recommended) | Free (daily limits) | https://aistudio.google.com/apikey → `GEMINI_API_KEY=...` and `AI_PROVIDER=gemini`. Takes 2 minutes, no card needed. |
| **Groq free key** | Free (rate limits) | https://console.groq.com/keys → `GROK_API_KEY=gsk_...` |
| **Ollama** (offline) | Free | Install from https://ollama.com, then `ollama pull gemma3:12b` (needs ~8–16 GB RAM) |
| **Assisted mode** | Your existing ChatGPT / Claude / Gemini account | `--ai assisted` (see below) |

If no AI is available, the run prints these options once and uses your profile templates.

### 🤝 Assisted mode: use your ChatGPT / Claude / Gemini account (copy-paste)

The app builds each prompt from your profile and the job or company research in MongoDB, **copies it to your clipboard and opens the chat site**. **You** paste it, send it and copy the answer. The app reads the answer back, cleans it, checks it with the same guardrails as every other AI provider, and continues.

```bash
# one email at a time (press Enter after copying each answer)
python main.py --remote-radar --profile sidharth --ai assisted --dry-run
python main.py --profile sidharth --ai gemini,assisted                   # LinkedIn: free Gemini API first, you only when it fails
python main.py --naukri --profile sidharth --ai assisted --assisted-site claude

# Company Intel outreach in batches: ONE paste for up to 10 companies
python main.py --company-intel --profile sidharth --outreach --assisted-batch export --limit 10
#   → paste the copied pack into a NEW chat, send, copy the whole JSON answer, then:
python main.py --company-intel --profile sidharth --outreach --assisted-batch import             # reads the clipboard
python main.py --company-intel --profile sidharth --outreach --assisted-batch import --answers answer.json
python main.py --company-intel --profile sidharth --outreach --review      # approve / edit / reject them
python main.py --company-intel --profile sidharth --outreach --send        # send ONLY the approved ones
```

While waiting for an answer, you can press **Enter** (read the clipboard), **p** (paste the answer into the terminal and finish with `END`), **s** (skip; the next provider or template is used) or **q** (stop assisted mode for this run).

| Rule | Why |
|---|---|
| The app **never** types into, clicks on or reads the chat websites. You do that. | Automating ChatGPT, Claude or Gemini breaks their terms and could get your account banned. |
| Used only for emails and outreach drafts (`ASSISTED_FOR`), never for Naukri screening answers or Wellfound intro notes | Those happen inside a live apply with a timeout. |
| Needs a person at the keyboard: switched off in Docker, cron, Task Scheduler and other automated runs | Nobody is there to paste. |
| Every answer goes through the guardrails, and outreach drafts through `validate_draft` again before sending | Text pasted from a chat is just as untrusted as API output. |
| Batch import accepts only companies from the exported pack, never already-emailed ones, and only for the profile that exported it (packs expire after 7 days) | A pasted answer can never add or repeat a recipient. |
| Recipient addresses and your email and phone number are never put in prompts | Privacy: prompts are saved in your chat history. |

Settings (`.env` or `profile.env`): `ENABLE_ASSISTED`, `ASSISTED_SITE=chatgpt|claude|gemini`, `ASSISTED_FOR=email,outreach`, `ASSISTED_INPUT=clipboard|paste|file`, `ASSISTED_AUTO_ACCEPT`, `ASSISTED_MAX_PER_RUN`, `ASSISTED_BATCH_SIZE`, `ASSISTED_OPEN_BROWSER`. Prompt and answer files go to `exports/assisted/` (git-ignored).

---

## 🔑 One-Time Login Session Setup

Saved session cookies allow the automator to run completely headlessly without re-prompting for logins or 2FA. Every login is saved under `session/` (created by the first login you save), one set per profile. To log a profile out, delete its files there; run the login script again to save a fresh login.

### LinkedIn Session
```powershell
# For default profile:
python scripts/linkedin_login.py

# For a specific profile:
python scripts/linkedin_login.py --profile devops
```
*Saved to `session/cookies.json` (default profile) or `session/<profile>/`, together with that profile's browser data (`chrome_profile/`).*

### Wellfound Session
```powershell
# For default profile:
python scripts/wellfound_login.py

# For a specific profile:
python scripts/wellfound_login.py --profile devops
```
*A browser will open. Log in to your account, verify the feed loads, then press **Enter** in your terminal. Cookies are saved to `session/wellfound/wf_cookies_<profile>.json`.*

### Naukri Session
```powershell
python scripts/naukri_login.py                     # default profile
python scripts/naukri_login.py --profile devops    # specific profile
```
*A visible Chrome opens on the Naukri login page. Log in (OTP if asked); cookies are saved automatically to `session/naukri/naukri_cookies_<profile>.json`.*

Remote Radar and Company Intel need no login (public job APIs and websites).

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
docker run -d --name mongodb -p 27017:27017 mongo:9.0   # first time only
docker update --restart unless-stopped mongodb          # optional: auto-start with Docker

# 3. See every available flag
job-applier --help                      # = python main.py --help (every platform's flags)
python -m personal.wellfound.main --help   # one platform's flags only
python -m personal.naukri.main --help
python -m engine.discovery.main --help
python -m engine.research.main --help
```

**One entry point, one platform per run:** `python main.py` = LinkedIn, `--wellfound`, `--naukri`, `--remote-radar`. `--profile`, `--dry-run`, `--k8s`, `--limit` and similar flags work with every platform that supports them.

**Shared rules across platforms**
- LinkedIn, Naukri and Remote Radar emails use the same AI writer and signature, and say where the job was seen (LinkedIn, Naukri.com, Remotive...).
- **No repeat emails, ever:** an address emailed once by *any* platform or profile (LinkedIn, Wellfound, Naukri, Remote Radar; `sidharth` and `sidharth_fullstack` share the history) is never emailed again. The check happens in the mailer itself against every platform's send history, plus a global `email_send_ledger`, case-insensitive. If MongoDB is unreachable, nothing is sent. To allow a follow-up after N days, set `EMAIL_RECONTACT_DAYS=N` (default `0` = never).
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
| LinkedIn — DB stats (queries searched, posts, pending, sent today) and exit | `python main.py --profile devops --status` |
| LinkedIn — search every query again (ignore "already searched") | `python main.py --profile devops --rescrape` |
| Any platform — pick the AI for this run | `python main.py --profile devops --ai claude,openai` |
| Any platform — no API key: copy-paste with your ChatGPT/Claude/Gemini | `python main.py --profile devops --ai assisted --dry-run` |
| Outreach in batches with your chat app (export ➜ paste ➜ import) | `python main.py --company-intel --profile devops --outreach --assisted-batch export` |
| **LinkedIn — Kubernetes roles only** ☸️ | `python main.py --profile devops --k8s` |
| LinkedIn — Kubernetes only, preview | `python main.py --profile devops --k8s --dry-run` |
| LinkedIn — Kubernetes only, backlog | `python main.py --profile devops --k8s --email-only` |
| LinkedIn — Kubernetes only, scrape & save | `python main.py --profile devops --k8s --scrape-only` |
| **Wellfound** — full run (scrape ➜ apply ➜ cold email) | `python main.py --wellfound --profile devops` |
| Wellfound — apply to saved jobs only | `python main.py --wellfound --profile devops --apply-only` |
| Wellfound — queue / DB stats | `python main.py --wellfound --profile devops --status` |
| **Naukri** — full run (scrape ➜ auto-apply ➜ recruiter email) | `python main.py --naukri --profile devops` |
| Naukri — preview (no applying, no sending) | `python main.py --naukri --profile devops --dry-run` |
| Naukri — Kubernetes roles only ☸️ | `python main.py --naukri --profile devops --k8s` |
| Naukri — apply to saved jobs only | `python main.py --naukri --profile devops --apply-only --limit 20` |
| Naukri — scrape & save only | `python main.py --naukri --profile devops --scrape-only` |
| Naukri — DB stats | `python main.py --naukri --profile devops --status` |
| **Remote Radar** — fetch worldwide remote/contract ➜ CSV ➜ cold email | `python main.py --remote-radar --profile devops` |
| Remote Radar — preview | `python main.py --remote-radar --profile devops --dry-run` |
| Remote Radar — Kubernetes only ☸️ | `python main.py --remote-radar --profile devops --k8s` |
| Save LinkedIn login session | `python scripts/linkedin_login.py --profile devops` |
| Save Wellfound login session | `python scripts/wellfound_login.py --profile devops` |
| **Company Intel**: founders, socials, public emails, funding, open jobs of YC infra startups | `python main.py --company-intel --profile devops` |
| Company Intel AI outreach: draft ➜ review ➜ send approved | `--company-intel --profile devops --outreach`, then `--outreach --review`, then `--outreach --send` |
| Company Intel for specific companies | `python main.py --company-intel --domain posthog.com --domain supabase.com` |
| Save Naukri login session | `python scripts/naukri_login.py --profile devops` |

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

#### Stop anytime & resume (no repeated searches)
A full run searches every query in `LINKEDIN_SEARCH_QUERIES` (often 50–75 hashtags and phrases), which takes a while. It's safe to stop at any time:

| What | How |
|---|---|
| **Saved after every query** | Each query's posts are saved, filtered and mined for emails **immediately** (MongoDB `scraped_posts` + `extracted_emails`). Stopping with Ctrl+C or closing the window loses at most the query in progress. The run prints how much is already saved. |
| **No repeated searches** | A finished query is recorded **per profile and per mode** (normal / `--k8s`) in `scrape_query_state` (when it finished, posts found, times searched), so two tracks sharing a database (e.g. `sidharth` and `sidharth_fullstack`) each still run their own searches and filters. On restart, queries finished in the last `LINKEDIN_QUERY_COOLDOWN_HOURS` (default **12**) are skipped instantly, so the run resumes where it stopped. Interrupted queries are searched again; queries that found nothing count as done. |
| **Search everything again** | `--rescrape` for one run, or `LINKEDIN_QUERY_COOLDOWN_HOURS=0` to always search everything. |
| **See progress** | `--status` shows e.g. `Queries searched: 40/75 in the last 12h`. |
| **Lower RAM** | While reading search results, images and videos from LinkedIn's media servers aren't downloaded (`LINKEDIN_BLOCK_MEDIA=true`, default). This uses Chrome's own blocklist, so the browser cache keeps working and LinkedIn's data requests are never touched. Post text and emails are unaffected; login and security-check pages still load images. If LinkedIn ever shows extra checks, set it to `false`. |

```powershell
python main.py --profile devops --scrape-only      # stop it whenever you like…
python main.py --profile devops --scrape-only      # …and run again: continues with the remaining queries
python main.py --profile devops --status           # how many queries are done
python main.py --profile devops --rescrape         # fresh search of every query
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
| `--status`, `--stats` | Show LinkedIn DB stats (queries searched, posts, pending, sent today, replies) and exit. Never starts a run |
| `--rescrape` | Search every query again, including ones finished within `LINKEDIN_QUERY_COOLDOWN_HOURS` |
| `--kubernetes`, `--k8s` | Kubernetes roles only (queries, filter, backlog, availability line) |
| `--ai <list>` | AI providers for this run, in order (`bedrock`, `gemini`, `claude`, `openai`/`chatgpt`, `grok`, `ollama`, `assisted`) |
| `--assisted-site <site>` | Assisted mode: open `chatgpt`, `claude` or `gemini` |
| `--wellfound` | Run the Wellfound automator instead (same as `python main.py --wellfound`) |
| `--naukri` | Run the Naukri automator instead (see section 3) |
| `--remote-radar`, `--remote` | Run the Global Remote/Contract Radar instead (see section 4) |

`--scrape-only`, `--email-only` and `--scrape` can't be combined with each other. `--k8s` and `--dry-run` combine with any of them. The browser's visibility for LinkedIn comes from `HEADLESS` in `.env`.

---

### 2. Wellfound Automator (`personal/wellfound/main.py`)

You can also run it from the root: `python main.py --wellfound ...` (or `python main.py --apply-only ...`) passes the Wellfound flags through.

#### Full Scrape & Apply Pipeline
Scrapes fresh listings, saves to MongoDB, applies to matches, and cold-emails recruiters:
```powershell
python main.py --wellfound --profile devops
```

#### Only your roles are scraped and applied to
Nothing about any field is built in. Each profile answers a few questions in its `profile.env`; unanswered ones use the defaults below.

| Question | Setting | Default |
|---|---|---|
| Which job titles can you do? | `WF_TITLE_KEYWORDS` | words from `WELLFOUND_ROLE_SLUGS` (`devops-engineer` → "devops") |
| Also apply to **any** software/tech job? | `WF_ANY_TECH_JOB` | `no` |
| Co-founder / founding-team posts? | `WF_COFOUNDER_JOBS` | `no` |
| Equity-only or unpaid posts (no salary)? | `WF_EQUITY_ONLY_JOBS` | `no` |
| Volunteer posts? | `WF_VOLUNTEER_JOBS` | `no` |
| Internships (incl. trainee / apprentice)? | `WF_INTERNSHIPS` | `no` |
| Contract / freelance jobs? | `WF_CONTRACT_JOBS` | `yes` |
| Never apply to titles with these words | `EXCLUDE_TITLE_KEYWORDS` / `WF_EXCLUDE_TITLE_KEYWORDS` | your list |
| Most years a job may ask for | `MAX_TARGET_EXPERIENCE` | 3 |

Examples:
- **DevOps engineer:** `WF_TITLE_KEYWORDS=devops,sre,site reliability,cloud engineer,infrastructure engineer,platform engineer,software engineer` and `WF_ANY_TECH_JOB=no`. Cloud, DevOps, SRE, infra and software-engineer jobs only.
- **Software developer:** `WF_ANY_TECH_JOB=yes`. Every software/tech title counts: engineer, developer, programmer, architect, SRE, DevOps. Hardware, mechanical/electrical and sales-engineering titles ("Mechanical Engineer", "Sales Engineer", "Engineer II, Thermal Design") stay out. Add more such words with `WF_TECH_EXCEPT`. A title you list yourself in `WF_TITLE_KEYWORDS` always counts.

**Saved while scraping (broad):** a job is saved when it's one of your roles, judged by its **title** (words in the description don't count):
1. The title contains one of your `WF_TITLE_KEYWORDS` as whole words, or it's a tech title and `WF_ANY_TECH_JOB=yes`.
2. The title is for a **role you search for**. The role is read from the title's main part, ignoring what follows a comma, dash or bracket ("Implementation Engineer, Customer Support" → engineer; "Software Engineer – AI Agents" → engineer). Your roles are the role words your own search terms end on: `WF_TITLE_KEYWORDS`, role pages, `YOUR_ROLE` and `TARGET_ROLE_KEYWORDS`.
   - DevOps profile (`devops-engineer`, `site-reliability-engineer`…): engineer → "DevOps Recruiter" and "Cloud Infrastructure Evangelist" are skipped.
   - Customer-success / analyst profile (`customer success manager`, `support specialist`, `business analyst`): manager, specialist, analyst → "Implementation Engineer, Customer Support" and "Security Operations Engineer" are skipped.
   - A recruiter whose search is `technical recruiter` gets "DevOps Recruiter". The same title is judged only by whose search it is.
   - A title that names no role word ("DevOps", "SRE") is judged by step 1 alone. If your search names no role at all, this step is skipped.

**Applied to (strict):** a saved job is applied to only when it also fits all your answers:
1. **Kind of post:** co-founder, equity-only/unpaid, volunteer, internship or contract, each allowed only if you answered yes. The kind comes from Wellfound's own job type (`cofounder`, `internship`, `contract`), the title ("Equity Only", "Volunteer", "Intern"), the pay (only an equity % and no salary = equity-only) and clear description phrases ("equity-only role", "unpaid internship", "no salary").
2. **No excluded word:** your own exclusions, plus seniority words (senior/staff/lead/principal/head/director/manager/architect) when you target ≤3 years. "Junior"/"Associate" overrides seniority. Words that are part of **your own** titles are never excluded, so a Customer Success profile can target "Customer Success Manager".
3. Minimum experience is ≤ `MAX_TARGET_EXPERIENCE`, and the job is remote if `WELLFOUND_LOCATION=remote`.

Every skipped job shows a reason that names the answer to change, e.g. `co-founder post (WF_COFOUNDER_JOBS=no)`. Change an answer and the next `--apply-only` run (or `WF_SCRAPE_MODE=false`) uses it on every job already saved, with no re-scrape. A full run applies to the jobs it just scraped.

**Scraping is personalised too, not just applying.** With `--profile <name>`:
- **Which pages:** the profile's `WELLFOUND_ROLE_SLUGS`. Without them, pages are built from its own search: its `YOUR_ROLE` titles first, then the job titles in `TARGET_ROLE_KEYWORDS` ("site reliability engineer" → `site-reliability-engineer`). Skills such as "kubernetes" or "excel" aren't titles, so they don't become pages. At most `WF_MAX_ROLE_PAGES` (default 12) pages are searched. Location works as before (`WELLFOUND_LOCATION`).
- **What's kept:** the broad check runs **while scraping**. Each startup's other openings (sales, design…) shown on the page are dropped on the spot. Every page is still read, so none of your jobs are missed. The run ends with "N/M listings are your roles — saved; K fit all your answers" and the top reasons the rest were skipped.
- **Who it was for:** saved jobs are tagged with the profile (`scraped_for`), which helps when profiles share a database (e.g. `sidharth` and `sidharth_fullstack`). `--status` shows how many were scraped for this profile.
- Without `--profile`, the root `.env` search is used, and the run says so.

Saved jobs include each company's Wellfound slug and one-line pitch (`company_slug`, `company_concept`), which Company Intel uses. `--status` shows your desired titles, the roles you search for, your answers and how many backlog jobs match. `--all-roles` bypasses the filter.
```env
# profiles/<name>/profile.env
WELLFOUND_ROLE_SLUGS=devops-engineer,site-reliability-engineer,cloud-engineer,platform-engineer,software-engineer
WF_TITLE_KEYWORDS=devops,sre,site reliability,platform engineer,cloud engineer,infrastructure engineer,software engineer
WF_ANY_TECH_JOB=no          # yes = every software/tech job counts too
WF_COFOUNDER_JOBS=no
WF_EQUITY_ONLY_JOBS=no
WF_VOLUNTEER_JOBS=no
WF_INTERNSHIPS=no
WF_CONTRACT_JOBS=yes
# WF_TECH_EXCEPT=support    # more titles that don't count as tech (added to the defaults)
# WF_MAX_ROLE_PAGES=12      # cap on role pages built from your search when WELLFOUND_ROLE_SLUGS is empty
```

#### How application questions are answered
Many companies add their own questions to the apply form. Each question is read together with its options, then answered in this order:

| Step | Questions | Answer |
|---|---|---|
| 1. **Profile facts** | phone, email, name, location, time zone, salary (current and expected), notice period / start date, years of experience (total or per skill), education, "how did you hear about us" | From your profile. Skills in `YOUR_SKILLS` get your full years; other skills get `OTHER_SKILL_YEARS`. |
| 2. **Links** | LinkedIn, GitHub, portfolio/website, X/Twitter, GitLab, LeetCode, HackerRank, Stack Overflow, Kaggle, blog, Dribbble, Behance, YouTube, resume link, "any other links" | From your profile (`YOUR_LINKEDIN`, `YOUR_TWITTER`, …). A link you haven't set is **left blank**, never faked. A portfolio question falls back to GitHub, then LinkedIn. |
| 3. **Yes/No facts** | work authorization, visa sponsorship, relocation, 18+, background check, consent, "worked here before", "N+ years of X" | Decided truthfully. "Authorized to work in the **US**?" → **No** unless the US is in `WORK_AUTHORIZED_COUNTRIES`; "5+ years of Kubernetes?" compares with your real years. |
| 4. **Diversity (EEO)** | gender, race/ethnicity, veteran, disability, pronouns | "Prefer not to say" when offered, otherwise left blank |
| 5. **Everything else** | open questions, project descriptions, tool checklists, preferences | The AI writes them in **one request per form**, using your profile and the job description. Option answers must be one of the offered options. Checklists tick **only** skills you have. Long answers are written for that company and checked by the guardrails. The intro note goes only into note / cover-letter / "why us" boxes. |
| 6. **Fallback** | anything the AI couldn't answer safely | A sensible general answer: never a bare "Yes" in a text box. A yes/no question that can't be decided truthfully is left unanswered rather than guessed. |

Searchable dropdowns (e.g. location pickers) are left to the site's default. `--dry-run` prints every question with its answer and where it came from (`[rule]`, `[ai]`, `[fallback]`, `[missing]`), so you can check real forms before anything is submitted.

#### Scrape Fresh Jobs Only
```powershell
python main.py --wellfound --profile devops --scrape-only
```

#### Direct Backlog Apply (Skip Scraping)
```powershell
python main.py --wellfound --profile devops --apply-only               # up to daily limit (default 40)
python main.py --wellfound --profile devops --apply-only --limit 15    # custom batch size
python main.py --wellfound --profile devops --apply-only --no-email    # apply, no cold emails
python main.py --wellfound --profile devops --apply-only --all-roles   # ignore keyword filter
python main.py --wellfound --profile devops --apply-only --headed      # watch the browser
```

#### Dry-Run Application Preview
```powershell
python main.py --wellfound --profile devops --apply-only --dry-run --limit 3
```

#### Re-attempt Failed Applications
Failed jobs and jobs without an apply button are skipped by default:
```powershell
python main.py --wellfound --profile devops --apply-only --retry-failed
```

#### Cooldown Override
```powershell
python main.py --wellfound --profile devops --apply-only --cooldown 14
```

#### Database & Queue Status
```powershell
python main.py --wellfound --profile devops --status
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

Searches Naukri with `NAUKRI_KEYWORDS` (left out → your `YOUR_ROLE` titles), keeps jobs matching your keywords, seniority and `NAUKRI_MAX_TARGET_EXPERIENCE`, then:
1. Applies natively (1-click apply, then answers the screening chatbot/questionnaire **from your profile fields**).
2. Saves recruiter emails found on job pages/descriptions.
3. Verifies them via MX records, then drafts with your AI chain (Bedrock → Gemini → Grok) and sends with your resume attached.

Requires a saved Naukri session (`python scripts/naukri_login.py --profile devops`). The browser runs **visible** by default because Naukri blocks headless browsers.

**How many jobs:** every keyword in `NAUKRI_KEYWORDS` is a separate search. `NAUKRI_PAGES_PER_SEARCH` sets how many result pages each search reads, and `NAUKRI_MAX_POSTS_PER_KEYWORD` caps jobs **per keyword** (each keyword gets its own budget). `NAUKRI_FRESHNESS_DAYS` sets how recent jobs must be. A wide setup (~28 keywords × 5 pages × 30 days) collects many more jobs but takes 20–30 minutes to scrape. Applying is still capped by `NAUKRI_MAX_APPLIES_PER_DAY` and by Naukri's own daily limit.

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

Pulls roles in your field from public remote-job APIs (`RR_SOURCES`: Himalayas, Remotive, Jobicy, RemoteOK, HN "Who is hiring", WeWorkRemotely, Working Nomads, Arbeitnow). It keeps worldwide-eligible roles that match your keywords and experience (contract/freelance first) and exports all links to `exports/remote_contract_jobs.csv` (`exports/remote_contract_jobs_k8s.csv` with `--k8s`). Then it cold-emails any founder/recruiter emails found, after MX verification. No login needed.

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
python main.py --remote-radar --profile devops --status            # saved jobs, found emails, sends (fetches and sends nothing)
```

Jobs restricted to a region (US-only, EU-only…) and senior/staff/lead titles are filtered out when `RR_MAX_TARGET_EXPERIENCE <= 3` (a word of your own titles never counts as senior: a "Team Lead" profile keeps lead roles). Nothing about any field is built in: every list below is your profile's answer, and when left out it comes from your `YOUR_ROLE` titles (and `TARGET_ROLE_KEYWORDS`). A job must have one of your titles in its **title** (`RR_TITLE_KEYWORDS`) and one of `RR_TARGET_ROLE_KEYWORDS` in its title or description. `RR_EXCLUDE_TITLE_KEYWORDS` rejects titles, unless they also have a word of `RR_EXCLUDE_UNLESS` (e.g. a DevOps profile rejects "machine learning" unless "platform", so "Machine Learning Platform Engineer" stays). Boards with categories are queried with yours (`RR_BOARD_CATEGORIES`, e.g. `remotive:devops,jobicy-industry:devops,remoteok:kubernetes,wwr:remote-devops-sysadmin-jobs`; prefixes `remotive:`, `jobicy-industry:`, `jobicy:`, `remoteok:`, `wwr:`). Without them, each board gives its latest listings in every field and the title filter keeps yours. Manager-level titles and country locks written in the title ("Remote, UK", "Eligible in Bulgaria") are skipped. Sales, legal and support titles are skipped too, unless they share a word with your own titles (a support specialist keeps "Customer Support" jobs). A `--k8s` run is a narrower view: it never deletes the jobs your normal runs saved.

`--sources` limits a run to specific boards (`himalayas, remotive, jobicy, remoteok, hn_hiring, weworkremotely, workingnomads, arbeitnow`) and exports to `exports/remote_contract_jobs_<sources>.csv`. Boards with search (Himalayas) are queried with `RR_SEARCH_KEYWORDS` (default: your `YOUR_ROLE` titles; `--k8s` uses `RR_KUBERNETES_SEARCH_KEYWORDS`). Himalayas jobs count only if open worldwide or to India.

> **Applying on Himalayas:** Himalayas has no single native form, because its Apply button goes to each company's own site (Greenhouse, Lever, Workday...), and its pages block bots (Cloudflare). Remote Radar finds and filters the jobs, gives you the apply links (console + CSV), and emails any recruiter addresses it finds. You submit the application on the company site.

---

### 5. Company Intel (`--company-intel`)

Researches startups for outreach. **Where companies come from** (`--source`):

| `--source` | Companies | Notes |
|---|---|---|
| `yc` (default) | Hiring YC startups matching your field | YC open dataset (yc-oss) |
| `wellfound` | Startups from the jobs your **Wellfound automator already scraped** (~730 companies) | No extra Wellfound requests. Adds team size, pay, pitch and Wellfound link |
| `boards` | Companies hiring on **Himalayas, WeWorkRemotely, Remotive, Jobicy, RemoteOK, Working Nomads, Arbeitnow, HN "Who is hiring"** | Live via Remote Radar's fetchers. `--sources himalayas,weworkremotely` picks boards |
| `all` | All of the above, **merged**: one profile per company with every source and job | |
| `--domain` / `--domains-file` | Exactly the companies you name | |

For `wellfound` / `boards`, only companies with at least one job matching **your** roles are kept, ranked by number of matching openings. Boards list company *names*, so the website is found automatically:
1. an apply link on the company's own site
2. Clearbit's public company autocomplete
3. Wikidata

Every candidate is **verified** (the homepage must mention the company by name) and cached. Companies whose website can't be found still appear in the export with their listed jobs.

For each company it collects:

| Data | Source |
|---|---|
| Name, description, YC batch/stage, team size, regions, founding date, location | YC open dataset ([yc-oss](https://github.com/yc-oss/api), updated daily) + the site's own schema.org data |
| **Founders** + their **LinkedIn / X / GitHub** | Wikidata (CC0 open data, reliable) · the site's schema.org `founder` data (reliable) · team/about pages (best-effort) |
| **Public emails** (careers@, founders@, hello@…) | Only addresses the company publishes itself: website, schema.org, GitHub org. **Nothing is guessed.** Each is tagged role/personal/external with an MX (mail server) check |
| Company socials | LinkedIn, X, GitHub, Instagram, YouTube, Facebook, Crunchbase, Wellfound links on the site |
| **Open jobs** (filtered to your roles) | Official public job-board APIs: Greenhouse, Lever, Ashby (found from the careers page, or by trying the company's name) |
| **Company profile**: tagline, overview, industries, stage, team size, HQ, founded | Homepage meta/Open Graph tags + schema.org + YC dataset |
| **Products**: names, descriptions, key features | Product/features/platform pages (headings) + schema.org `Product`/`SoftwareApplication` |
| **Pricing**: free tier, trial, open source, usage-based, plan names, price points, "contact sales" | The pricing page |
| Product, pricing, docs and customers page links | Discovered on the site |
| Open-source projects (stars, language) | GitHub public API (the org's most-starred repos) |
| **Recent updates**: the company's latest blog / changelog posts (last 12 months) | The company's own RSS/Atom feed, found the way browsers find it (the feed its homepage advertises, then a few common locations). robots.txt respected. Turn off with `CI_USE_FEEDS=false` |
| **Launches & founders in their own words**: Launch HN / Show HN posts and stories about the company | Hacker News official public search API. A Launch HN post is usually the founders introducing themselves and their product ("Hi HN, we're Priya and Rahul…"). Only posts linking to or naming the company's own domain are kept. Turn off with `CI_USE_HN=false` |
| **AI summary**: one-liner, overview, products + key features, target customers, use cases, business & pricing model, tech keywords, and **how your profile fits** | Your AI chain (Bedrock → Gemini → Grok), told to use **only** the crawled material and leave unknowns empty. Turn off with `--no-ai` |
| Funding / valuation | Funding the company mentions itself ("raised $20M Series A") + market cap from Wikidata (public companies). *There is no free source for private-startup valuations.* |

Polite by design: obeys `robots.txt`, 1 request/second per site, at most 8 pages per site, identifies itself, and works in parallel across companies. Results are saved to MongoDB (`company_profiles`, one document per domain; website lookups are cached in `company_domain_cache`, and misses are retried after 3 days) and exported to `exports/company_intel_*.csv` (opens in Excel; includes `tagline`, `overview`, `products`, `key_features`, `pricing_model`, `plans`, `price_points`, `open_source`, `target_customers`, `use_cases`, `tech_keywords`, `candidate_fit`) + `.json` (full detail).

```powershell
python main.py --company-intel --profile sidharth                          # 25 hiring YC infra/DevOps startups (remote/India)
python main.py --company-intel --profile sidharth --source wellfound      # startups from your scraped Wellfound jobs
python main.py --company-intel --profile sidharth --source boards         # companies hiring on Himalayas, WWR, Remotive…
python main.py --company-intel --profile sidharth --source boards --sources himalayas,weworkremotely
python main.py --company-intel --profile sidharth --source all --limit 100  # everything, merged per company
python main.py --company-intel --profile sidharth --limit 100              # more companies
python main.py --company-intel --profile sidharth --keywords devops,kubernetes,observability --regions Remote,India
python main.py --company-intel --profile sidharth --all-companies          # include YC companies not currently hiring
python main.py --company-intel --domain posthog.com --domain supabase.com  # specific companies
python main.py --company-intel --domains-file companies.txt                # your own list (one domain per line)
python main.py --company-intel --profile sidharth --refresh                # re-research ones done in the last 14 days
python main.py --company-intel --profile sidharth --no-ai                  # skip the AI company & product summary
python main.py --company-intel --status                                    # stored counts
python main.py --company-intel --export-only                               # export everything stored
```

Settings (optional, in your profile env): `CI_SOURCE` (yc/wellfound/boards/all), `CI_BOARDS`, `CI_BOARD_SEARCH_KEYWORDS` (default: `RR_SEARCH_KEYWORDS`), `CI_BOARD_CATEGORIES` (default: `RR_BOARD_CATEGORIES`), `CI_COMPANY_KEYWORDS` (default: none, so any startup), `CI_REGIONS`, `CI_LIMIT`, `CI_JOB_KEYWORDS`, `CI_MAX_TEAM_SIZE`, `CI_WORKERS`, `CI_MAX_PAGES_PER_SITE`, `CI_REFRESH_DAYS`, `CI_USE_WIKIDATA`, `CI_USE_GITHUB`, `CI_USE_FEEDS`, `CI_USE_HN`, `CI_AI_SUMMARY` (default `true`), and `GITHUB_TOKEN`. **Set a `GITHUB_TOKEN`** (a free personal access token with no scopes is enough): without it GitHub allows only 60 requests per hour, and with 2 per company (org + repos) the open-source/email lookups stop after ~30 companies.

#### ✉️ AI outreach to founders & companies (`--outreach`)
Drafts emails to the companies you've researched: **one personalised email per company, never repeated**, written by your AI chain from the company's products, vision, recent updates and founders **and** your profile (role, experience, skills, `YOUR_PROJECTS`).

**Nothing is ever sent without your review.** It works in three steps:
1. **`--outreach`** drafts and saves (nothing is sent, with or without `--dry-run`).
2. **`--outreach --review`** shows each draft in full: **a**pprove, **e**dit (opens in your text editor: Notepad on Windows, `$EDITOR` elsewhere; the edited text is re-checked), **r**eject (not drafted again unless `--redraft`), **s**kip, or **q**uit.
3. **`--outreach --send`** sends **only** approved drafts.

A draft changed after approval, approved more than 14 days ago, or no longer passing the safety checks goes back to the review queue instead of being sent. Drafting skips companies that are waiting for review, approved or rejected, so each run drafts new ones. Your other profile (e.g. `sidharth_fullstack`) never overwrites a draft that is waiting for your review. If `EDITOR` is VS Code, Cursor or Sublime, it is told to wait for you to close the file. Drafts imported from `--assisted-batch` need review too.

```powershell
python main.py --company-intel --profile sidharth --outreach --limit 5             # 1. AI drafts (nothing is sent)
python main.py --company-intel --profile sidharth --outreach --review             # 2. approve / edit / reject each draft
python main.py --company-intel --profile sidharth --outreach --redraft            # rewrite drafts (incl. rejected ones)
```

| Stage | What happens |
|---|---|
| **Pick the recipient** | A **founder's own address** (e.g. `priya@`, `priya.sharma@`, `psharma@`, matched to a known founder) gets a personal "Hi Priya" email. Otherwise the company's hiring inbox (`careers@`, `jobs@`, `hiring@`…), then `founders@`/`ceo@`, then `hello@`/`team@`/`contact@`. **Never**: support, sales, press, security, legal, billing, noreply, or a personal address that isn't a known founder. Only the company's own domain, and only addresses that pass the MX check. |
| **No duplicates** | One email per company, ever (`company_outreach` collection). A company is skipped if **any** of its addresses was already emailed by any platform or profile. Before sending, each company is **atomically claimed** in MongoDB, so two runs in parallel (e.g. both profiles) can't email the same company. Bounced addresses and recently failed drafts aren't retried, and the mailer's global guard blocks repeats as a last line of defence. |
| **What the AI is given** | The company's research: what they build (AI summary, or the researched description), vision, products and features, customers, tech, open-source projects, YC batch and stage, founded year, location and space, and the **founders' names and roles** (only from reliable sources, plus the founder being emailed). Your profile: role, experience, skills, highlights, `YOUR_PROJECTS` and how you work with AI (`YOUR_AI_WORKFLOW`). No founder biographies are stored, so none are invented. |
| **AI draft** | 140–200 words in 4 short paragraphs, sincere and first-person, from someone who wants to join:<br>(1) a specific observation about their product or vision; for a founder, connected to what they set out to build.<br>(2) Your matching skills and projects, plus the open role if it fits your role (no internships or mismatches), and how you use AI tools to work faster and better.<br>(3) **One concrete, modest idea** of how you could help make something better (reliability, delivery speed, automation, developer experience), offered, never as criticism.<br>(4) That you want to contribute, learn and grow with their team, a low-pressure ask, and resume attached.<br>Founder emails ask for a 15-minute chat; company emails ask about a role. The AI may only use facts from the research (never company facts from its own memory), writes in its own words, and never mentions funding or company numbers. |
| **Safety gates** | Website text, in both the AI summary and the outreach draft, is fenced off as untrusted data and the AI is told to ignore instructions inside it; known injection phrases are removed first. Drafts are rejected for placeholders, links, emails or phone numbers, AI self-talk, exclamation marks, spam words, a missing company name or a wrong greeting. The AI gets **one** corrective redraft; otherwise the company is **skipped, never sent a template**. Funding numbers are never given to the AI. An opt-out line is always added. Greeting names for a `founders@` inbox come only from reliable sources (Wikidata or the site's own data). Saved dry-run drafts are reused **only by the same profile**, for at most 14 days, and are re-checked before sending. |
| **Sending** (`--send`, approved drafts only) | One at a time, with a **random 35–60 s gap** (never below 30 s), through the shared mailer (SMTP login check, header-injection guard, resume attached, signature). Stops at the daily cap shared by all platforms (`MAX_EMAILS_PER_DAY`). Every draft and send is recorded, so a stopped run resumes where it left off. |

Fill **`YOUR_PROJECTS`** in your profile for much more specific emails, e.g. `K8s autoscaler: cut EKS cost 30% with Karpenter; CI/CD revamp: GitHub Actions + ArgoCD, deploys 10x faster`. Without it, drafts rely on your skills and `YOUR_VALUE_PROPOSITION`. `YOUR_AI_WORKFLOW` describes how you use AI at work (default: coding assistants, LLM APIs and agents to research, build, automate and debug faster, with careful review); set it to `none` to leave it out. Most companies only have a short researched description; re-run research with `--refresh` (with a working AI provider) to give them full AI summaries and richer emails. Settings: `CI_OUTREACH_MAX_PER_RUN`, `CI_OUTREACH_DELAY_MIN/MAX`, `CI_OUTREACH_AI_CONCURRENCY`, `CI_OUTREACH_TARGET` (auto/founder/company), `CI_OUTREACH_REQUIRE_RELEVANT_JOB`, `CI_OUTREACH_RECONTACT_DAYS`.

> Use the contacts responsibly: personalised, relevant outreach only. Respect each site's terms and data-protection laws (GDPR/DPDP). Outreach sends one email per company and includes an opt-out line; honour replies asking you to stop.

---

### 6. Login Session Tools

```powershell
python scripts/linkedin_login.py                          # LinkedIn, default profile
python scripts/linkedin_login.py --profile devops         # LinkedIn, named profile
python scripts/wellfound_login.py                  # Wellfound, default profile
python scripts/wellfound_login.py --profile devops # Wellfound, named profile
python scripts/naukri_login.py                     # Naukri, default profile
python scripts/naukri_login.py --profile devops    # Naukri, named profile
```

---

### 7. Recommended Daily Routine

```powershell
docker start mongodb
.venv\Scripts\activate

# LinkedIn — Kubernetes roles, immediate joiner
python main.py --profile devops --status            # queries already searched today, pending emails
python main.py --profile devops --k8s --dry-run     # check previews
python main.py --profile devops --k8s               # send (stop anytime; re-running resumes)

# Wellfound — applications
python main.py --wellfound --profile devops --status
python main.py --wellfound --profile devops --apply-only --limit 20

# Naukri — applications (Kubernetes roles)
python main.py --naukri --profile devops --k8s --dry-run
python main.py --naukri --profile devops --k8s --limit 20

# Remote Radar — worldwide remote / contract
python main.py --remote-radar --profile devops --dry-run
python main.py --remote-radar --profile devops

# Recruiter emails still waiting (never-emailed only; repeats are blocked automatically)
python main.py --profile devops --email-only

# Company research for outreach (weekly)
python main.py --company-intel --profile devops --source all --limit 50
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
| Login sessions | `./session` (LinkedIn), `./session/wellfound`, `./session/naukri` |
| Output | `./exports` (Remote Radar CSVs) |

### One-time setup
```powershell
# 1. Database credentials go in .env (already added for you; alphanumeric only)
#    MONGO_ROOT_USERNAME=jobapplier
#    MONGO_ROOT_PASSWORD=<long random string>

# 2. Log in on your PC (needs a visible browser / OTP — cannot be done inside Docker)
python scripts/linkedin_login.py --profile sidharth
python scripts/naukri_login.py --profile sidharth
python scripts/wellfound_login.py --profile sidharth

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
docker compose run --rm app python -m personal.naukri.main --profile sidharth --status  # any command
```
Every flag from the CLI guide above works after `docker compose run --rm app`.

### Behaviour in Docker
- `NON_INTERACTIVE=true`: if a login session has expired, the run **stops with a clear message** instead of waiting for a manual login. Re-run the login command on your PC (step 2), then run again.
- LinkedIn uses a separate Linux browser profile (`chrome-profiles` volume), seeded from your `session/<profile>/cookies.json`. Your Windows Chrome profile is never touched.
- Docker's own logs rotate (10 MB × 5); each run's log file also lands in `./logs`. Memory is capped at 3 GB and CPU at 2 cores. `/dev/shm` is 1 GB for Chromium.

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
| **CI** (`.github/workflows/ci.yml`) | Push to `feature/**`, `fix/**`, PRs to `main`, manual | 1. **gitleaks** secret scan of the full history<br>2. **ruff** lint + **mypy** type check + smoke test of every entry point + **pytest** (with a throwaway MongoDB service for the duplicate-email guard) on Python 3.12 & 3.13<br>3. **hadolint** Dockerfile lint<br>4. Image build (BuildKit + GitHub cache) + smoke tests: CLI starts, runs as non-root, Chromium launches headless & headed, **no secrets/personal files in the image**<br>5. **Trivy** CVE scan, uploaded to GitHub Security. Fails on fixable CRITICAL vulnerabilities. |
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
pip install -e .
ruff check .
mypy
pytest
```

> `playwright` in `requirements.txt` is the single source of truth for the Docker base image: CI/CD passes it as `--build-arg PLAYWRIGHT_VERSION`, so Dependabot bumps just work. For local builds keep the Dockerfile default `ARG PLAYWRIGHT_VERSION` in sync. If it lags, the build stops with a clear message.

---

## 🛡️ Anti-Detection & Reliability Architecture

1. **React Modal Overlay Bypass**: Dispatches synthetic DOM events (`MouseEvent`, `dispatchEvent`) directly to bypass modal backdrop interceptors on Wellfound.
2. **React Controlled Input State**: Uses native prototype property setters (`HTMLTextAreaElement.prototype.value`) alongside `input` and `change` events so React form state synchronizes accurately.
3. **Apollo Cache Extraction**: Scrapes Wellfound's embedded `__NEXT_DATA__` JSON directly, bypassing CSS obfuscation, infinite scroll locks, and DOM parsing instability.
4. **Stealth Browser Context**: Automatically removes `navigator.webdriver`, configures realistic viewport dimensions, headers, and persistent cookies.
5. **Terminal Status State Machine**: Ensures unavailable, external, or restricted jobs are permanently flagged to avoid queue loops.
6. **Per-query checkpoints (LinkedIn)**: Results are saved after every search query, and finished queries are recorded in `scrape_query_state`. Interrupted runs lose at most one query, and restarts never repeat a recent search.
7. **Lean browser while scraping**: Images and videos are skipped only while reading search results (`LINKEDIN_BLOCK_MEDIA`), and only one query's posts are held in memory at a time.
8. **Form-safe answering**: Application forms are read as structured questions and filled by option index, so answers can't land in the wrong field, and leftover markers are cleared before each pass.

---

## 🔒 Security & Best Practices

- **Zero Accidental Leaks**: Profile files (`profiles/*`), credentials (`.env`), session cookies (`*cookies*.json`), and resumes (`assets/*.pdf`) are protected by `.gitignore`.
- **Safe Outbound Limits**: Default caps (`WF_MAX_APPLIES_PER_DAY=40`, `NAUKRI_MAX_APPLIES_PER_DAY=40`, `MAX_EMAILS_PER_DAY`) prevent account restrictions or spam flagging.
- **No Repeat Emails**: `engine/mail/sent_registry.py` checks every platform's and profile's send history (plus a global ledger) before each email. If MongoDB is unreachable, nothing is sent.
- **Logs Without Secrets**: each run writes `logs/<date>_<time>_<platform>_<profile>.log` (timestamps, levels, crash tracebacks; kept `LOG_KEEP_DAYS=14`). Your configured passwords, API keys and tokens, key-shaped strings and Mongo URI passwords are replaced with `[redacted]` on the console and in the file. `LOG_LEVEL=WARNING` shows only problems; `LOG_TO_FILE=false` keeps everything on the console. Log files contain job and email details, so they are gitignored and kept out of the Docker image.
- **Secrets Stay Local**: `.env`, profiles, resumes, cookies and exports are gitignored *and* excluded from the Docker image. CI runs a gitleaks secret scan on every push.
- **AI Guardrails** (`engine/ai/guardrails.py`, used by every AI feature): job posts, job descriptions, Naukri screening questions and company websites are treated as untrusted. Known prompt-injection phrases are removed, the text is fenced off as data, and the model is told never to follow instructions inside it. Before anything is sent or typed into a form, AI output is checked for secrets (your configured passwords/API keys or key-shaped strings), unfilled placeholders like `[Recruiter Name]`, AI self-talk, echoed injections, unexpected links/emails/phone numbers, and length. Rejected emails and intro notes fall back to your profile template; rejected Naukri answers fall back to your profile facts. The mailer also refuses to send any email that contains a secret.
- **Polite Research**: Company Intel respects robots.txt, rate-limits per site and only collects contact details companies publish themselves.
- **Compliance**: Adhere to the Terms of Service of respective platforms and email regulations (CAN-SPAM, GDPR).

---

## 📄 License & Ownership

**Copyright © 2026 Sidharth Shukla** ([@sidharthhhh](https://github.com/sidharthhhh)). Licensed under the [MIT License](LICENSE).

Built and maintained by Sidharth Shukla: the multi-platform automator (LinkedIn, Wellfound, Naukri, Remote Radar), Kubernetes mode, profile-driven screening, the Docker production image and the CI/CD pipeline.
The original LinkedIn automator is © 2026 Abhishek Kumar and is used under the MIT License.

You may use, modify and distribute this software. Any copy must keep the copyright notice above and the `LICENSE` file.
