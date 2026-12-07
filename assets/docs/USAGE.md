[⬅ Back to README](../../README.md) · [All guides](README.md)

# Usage & command cheat sheet

Everyday commands for every platform, the rules they share, and a daily routine.

> Replace `devops` in the examples below with your own profile folder name under `profiles/`.
> Leave out `--profile` to use the root `.env` (the default profile).

## Before every run

```shell
# 1. Activate the project environment (in every new terminal, from the project folder)
source .venv/bin/activate           # macOS / Linux
.\.venv\Scripts\Activate.ps1        # Windows (PowerShell)

# 2. Make sure MongoDB is running (otherwise you get "ServerSelectionTimeoutError ... localhost:27017")
docker start mongodb                # the container from Getting started, step 3

# 3. See every available flag
job-applier --help                      # = python main.py --help (every platform's flags)
python -m personal.wellfound.main --help   # one platform's flags only
python -m personal.naukri.main --help
python -m engine.discovery.main --help
python -m engine.research.main --help
```

**One entry point, one platform per run:** `python main.py` = LinkedIn, `--wellfound`, `--naukri`, `--remote-radar`, `--company-intel`. `--profile`, `--dry-run`, `--k8s`, `--limit` and similar flags work with every platform that supports them.

## 🤝 Rules every platform shares

- LinkedIn, Naukri and Remote Radar emails use the same AI writer and signature, and say where the job was seen (LinkedIn, Naukri.com, Remotive...).
- **No repeat emails, ever:** an address emailed once by *any* platform or profile (LinkedIn, Wellfound, Naukri, Remote Radar; `myname` and `myname_fullstack` share the history) is never emailed again. The check happens in the mailer itself against every platform's send history, plus a global `email_send_ledger`, case-insensitive. If MongoDB is unreachable, nothing is sent. To allow a follow-up after N days, set `EMAIL_RECONTACT_DAYS=N` (default `0` = never).
- **Do-not-contact list:** `--do-not-contact jane@acme.com` (or `acme.com` for the whole company) makes every platform's mailer refuse that address for good. `--do-not-contact-list` shows the list and `--allow-contact` removes an entry. See [Do-not-contact list](COMPANY_INTEL.md#-do-not-contact-list).
- LinkedIn, Naukri and Remote Radar count `MAX_EMAILS_PER_DAY` per platform per day, across runs (Wellfound caps each run). `--limit` only lowers it for one run.
- `--k8s` is always opt-in. Without it, nothing Kubernetes-specific (queries, strict filter, "immediate joiner" line) is applied.
- Output is UTF-8 on every system, so `python main.py ... > run.log` works on Windows too.

## ⚡ Command cheat sheet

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


## 🔑 Login session tools

```shell
python scripts/linkedin_login.py                          # LinkedIn, default profile
python scripts/linkedin_login.py --profile devops         # LinkedIn, named profile
python scripts/wellfound_login.py                  # Wellfound, default profile
python scripts/wellfound_login.py --profile devops # Wellfound, named profile
python scripts/naukri_login.py                     # Naukri, default profile
python scripts/naukri_login.py --profile devops    # Naukri, named profile
```


## 📅 Recommended daily routine

```shell
# first: activate .venv and start MongoDB (see "Before every run")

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
