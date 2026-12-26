[⬅ Back to README](../../README.md) · [All guides](README.md)

# Architecture

How the pieces fit together, where the code lives, and how runs stay reliable.

## 📌 How it fits together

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
- **Production-ready:** pinned dependencies, 770+ tests, ruff + mypy, a multi-stage non-root Docker image with Xvfb, a Compose stack with authenticated MongoDB, and SHA-pinned GitHub Actions with gitleaks, Trivy, SBOM, provenance and cosign signing.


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
│   ├── forms/                  # Reads and fills an application form in the browser (any site): scripts.py
│   │                           # (page scripts: questions, dropdowns, uploads, buttons), filler.py (fill_form)
│   ├── mail/                   # smtp_handler (MIME, signature, resume), sent_registry (global "already emailed"
│   │                           # guard), email_verifier (syntax + DNS MX)
│   ├── research/               # Company Intel: sources, website resolver, extractors, enrichers, outreach
│   ├── radar/                  # X Radar: searches, prefilter, AI analysis, contacts / links, company + why, scores,
│   │                           # hand-offs (email drafts, --apply-links, Company Intel), engage (replies + checks),
│   │                           # digest (sections, trends, CSV / HTML)
│   │                           # (strict hiring class, code-side checks, labelled posts for --eval-analysis)
│   ├── browser/                # Shared by the logged-in bots (LinkedIn, X): persistent Chrome profile,
│   │                           # navigation that survives slow pages, human pauses, banners
│   ├── discovery/              # Remote Radar: public job-board feeds, filters, CSV export
│   ├── referrals/              # Referral Radar: people from your LinkedIn export, your own list, saved hiring
│   │                           # posts and your GitHub network, joined; company-name matching, title seniority /
│   │                           # field, scoring, drafted asks and 2nd-degree intros, store + CSV (nothing
│   │                           # scraped or sent)
│   └── trends/                 # Tech Trends: public sources (HN, GitHub, dev.to, Lobsters, RSS), trend ranking,
│                               # companies behind the news, report; feeds X Radar, LinkedIn and Company Intel.
│                               # x_patterns + x_report: X Trends' engagement patterns (no browsing here)
├── personal/                   # Bots that log in with your own accounts: your use only, never packaged
│   ├── linkedin/               # Hiring-post scraper, email extractor, sessions, MongoDB, the email pipeline
│   ├── wellfound/              # Apollo-data scraper, auto-apply, role_filter.py, sessions
│   ├── naukri/                 # Scraper, auto-apply + screening-form solver, sessions
│   └── x/                      # X Radar: login on a separate X account, search and profile readers (Latest /
│                               # People tabs, caps, stops at any check), commenter (posts approved replies),
│                               # engage.py (--x-engage), views.py (digest, entity, export, forget), x_* collections,
│                               # trends.py (--x-trends: Top search with each post's numbers → trend_items)
├── scripts/                    # linkedin_login.py, naukri_login.py, wellfound_login.py, x_login.py (save a login session),
│                               # dev_setup.py (a safe sandbox for contributors)
├── tests/                      # hermetic tests (MongoDB-backed ones use a throwaway DB)
├── assets/docs/                # These guides; assets/DEVELOPER_VISION.md is the project's story
├── README.md                   # The front page: what it does, quick start, links to the guides
├── CONTRIBUTING.md             # Dev sandbox, ground rules, checks, fork → pull request workflow
│
├── requirements.txt            # Pinned runtime deps (Playwright version = Docker base image)
├── requirements-dev.txt        # pytest, ruff, mypy
├── pyproject.toml              # Package metadata, `job-applier` command, ruff, mypy & pytest config
├── .env.example                # Every setting, documented
├── Dockerfile  compose.yaml  docker/entrypoint.sh  .dockerignore
├── .github/workflows/          # ci.yml (lint/test/scan/build) · release.yml (GHCR + signing)
├── .github/dependabot.yml
├── .github/rulesets/           # Branch and tag protection (imported once in the GitHub settings)
├── .github/ISSUE_TEMPLATE/  PULL_REQUEST_TEMPLATE.md  CODEOWNERS  SECURITY.md  CODE_OF_CONDUCT.md
├── .editorconfig               # Same indentation, charset and final newline in every editor
│
│   Your data (gitignored; in this folder or in JOB_APPLIER_HOME):
├── .env                        # You create it: copy of .env.example
├── profiles/
│   ├── _template/profile.env.example   # Copy to profiles/<name>/profile.env (the template is tracked)
│   └── <name>/profile.env              # You create these: one per person / job track
├── assets/resume.pdf           # You add your resume (each profile's RESUME_PATH can name its own)
├── session/                    # Created by the first saved login: LinkedIn (per profile), naukri/, wellfound/
├── exports/                    # Created by the first run that exports (CSV/JSON)
└── logs/                       # Created by the first run: one log file per run, secrets masked
```


## 🛡️ Anti-Detection & Reliability Architecture

1. **React Modal Overlay Bypass**: Dispatches synthetic DOM events (`MouseEvent`, `dispatchEvent`) directly to bypass modal backdrop interceptors on Wellfound.
2. **React Controlled Input State**: Uses native prototype property setters (`HTMLTextAreaElement.prototype.value`) alongside `input` and `change` events so React form state synchronizes accurately.
3. **Apollo Cache Extraction**: Scrapes Wellfound's embedded `__NEXT_DATA__` JSON directly, bypassing CSS obfuscation, infinite scroll locks, and DOM parsing instability.
4. **Stealth Browser Context**: Automatically removes `navigator.webdriver`, configures realistic viewport dimensions, headers, and persistent cookies.
5. **Terminal Status State Machine**: Ensures unavailable, external, or restricted jobs are permanently flagged to avoid queue loops.
6. **Per-query checkpoints (LinkedIn)**: Results are saved after every search query, and finished queries are recorded in `scrape_query_state`. Interrupted runs lose at most one query, and restarts never repeat a recent search.
7. **Lean browser while scraping**: Images and videos are skipped only while reading search results (`LINKEDIN_BLOCK_MEDIA`), and only one query's posts are held in memory at a time.
8. **Form-safe answering**: Application forms are read as structured questions and filled by option index, so answers can't land in the wrong field, and leftover markers are cleared before each pass.
