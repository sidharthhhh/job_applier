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

## 🧵 Running several at once

Open a terminal per run and start them side by side: different profiles and different platforms run in parallel, with nothing to set up.
```shell
python main.py --profile myname                         # terminal 1: LinkedIn
python main.py --naukri --profile myname                # terminal 2: Naukri
python main.py --wellfound --profile myname_fullstack   # terminal 3: Wellfound, another profile
python main.py --remote-radar --profile friend          # terminal 4: another person
```
- **Which browser, and less RAM:** set `BROWSER=chrome` (default), `msedge`, `brave` or `chromium` (Playwright's own) in your `.env` or `profile.env`, or `--browser NAME` for one run. Every bot and login script follows it, and the log names the browser it opened. A browser that can't start falls back to Chromium; Brave is found where it's usually installed, or set `BROWSER_PATH`. Each browser keeps its own saved-login folder (Chrome keeps the existing ones), so log in once after switching. All four are built on Chromium and use about the same memory. What saves RAM: `BROWSER_LOW_MEMORY=true` (default) turns off extensions, sync, translate, updates and other background work in the bot's window, and `BROWSER_BLOCK_IMAGES=true` stops images and video on Naukri and Wellfound (LinkedIn and X already skip them). Leave images on if a site shows you an image check to solve; with them off the browser also skips its page cache, so a little more data is downloaded.
- **One run per platform and profile:** a second run of the *same* platform for the *same* profile waits for the first one to finish, then starts by itself (`⏳ ... is already running in another terminal`). It would otherwise share the same browser profile, saved login and apply queue. Ctrl+C cancels the wait. In Docker / cron (`NON_INTERACTIVE=true`) it exits instead, so scheduled runs never pile up. The lock is released when a run ends, crashes or its terminal is closed. The login scripts (`scripts/*_login.py`) wait the same way. `--status` never waits.
- **No email twice, even at the same moment:** before sending, a run claims the address in MongoDB (`email_send_claims`) and checks the send history again. A run in another terminal that reaches the same recruiter skips it. A claim left by a crashed run expires after 15 minutes.
- **No job applied to twice:** profiles that share a database (`myname` and `myname_fullstack`) see each other's applications. Just before each application, Naukri and Wellfound skip a job another run applied to since this run built its queue.
- **Separate files:** log files are named by platform, profile and time. Each named profile gets its own export (`exports/remote_contract_jobs_<profile>.csv`, `apply_links_<profile>.csv`, `linkedin_queries_<profile>.csv`).
- **LinkedIn leads CSV survives a stop:** `exports/linkedin_leads_<profile>.csv` is updated after every search, so a run you stop early (Ctrl+C, window closed, an error) keeps the job leads it found. If the file is open in Excel, the run warns once and writes it after the next search.

## 🔗 Apply links from your LinkedIn posts

Hiring posts often give a link instead of an email: a job on the company's job board, a Google Form, a careers page. `--apply-links` turns those into a checked to-do list. It reads the posts your LinkedIn runs already saved. The LinkedIn run itself is unchanged, and no browser or LinkedIn login is used.

```bash
python main.py --profile devops --apply-links              # collect + check 40 links + CSV
python main.py --profile devops --apply-links --open       # …and open the top 10 in your browser
python main.py --profile devops --applied https://boards.greenhouse.io/acme/jobs/4001   # done: leaves the list
python main.py --profile devops --skip-link https://forms.gle/AbC123                    # not interested
```

1. **Collect.** Every link in your saved posts that match your profile is collected, using the same relevance filter as the email flow. Each link is labelled by type: job board (Greenhouse, Lever, Ashby, Workable, Keka, Workday…), form (Google Forms, Typeform, Tally, Microsoft / Zoho forms), careers page, job portal (Naukri, Indeed, Wellfound…), LinkedIn job, short link, or document. Social and chat links are left out. Running it again only adds what is new.
2. **Check.** Up to `--limit N` links per run (default 40) are checked, several sites at a time, each robots.txt-checked and paced. Short links are followed to where they go. Job-board links are read from the company's public job feed: title, location, work mode, date, **still open?** and **fits you?** (your role keywords and experience). A link to a whole board, or a careers page that links one, lists the roles on it that fit you. Open jobs are checked again after a week, and closed ones leave the list.
3. **Export.** `exports/apply_links.csv` (`apply_links_<profile>.csv` for a named profile) lists open roles that fit you first, then the links the post itself calls apply links ("Apply here: …"). Each row has the post's words around the link and the post URL.

> **LinkedIn short links (`lnkd.in/…`):** LinkedIn rewrites most links in posts to `lnkd.in`, and its robots.txt forbids following them automatically. So they are never requested. They are listed with the post's words around them for you to open (`--open` opens the top ones). Other short links (bit.ly, rb.gy…) are followed when their site allows it.

Nothing is applied for you and no form is submitted: the list tells you where to apply.

## 📥 Drafts first: review in Gmail, then send

Add `--gmail-drafts` to any platform's run, or set `EMAIL_DELIVERY=drafts` in your `.env` or `profile.env` to make it the default. Every email the run would send is then saved to your mailbox's **Drafts** folder instead, ready to send, with your signature and resume attached. Nothing is sent.

```bash
python main.py --profile devops --gmail-drafts                  # LinkedIn run → emails land in Gmail → Drafts
python main.py --naukri --profile devops --gmail-drafts         # same for Naukri, Wellfound, Remote Radar
python main.py --company-intel --profile devops --outreach --send --gmail-drafts   # approved outreach → Drafts
```

1. **Review in Gmail.** Open Drafts. You can edit any email (text, subject, add a Cc), delete the ones you don't want, or press Send yourself.
2. **See the queue.** `python main.py --profile devops --drafts` lists what is still waiting. It also records the drafts you deleted, which are never drafted again, and the ones you sent from Gmail, which are never emailed again.
3. **Send the rest.** `python main.py --profile devops --send-drafts` sends every waiting draft **as it is now in Gmail, with your edits**. Each email gets the usual checks: duplicate history, do-not-contact list (Cc and Bcc included), secret scan, `MAX_EMAILS_PER_DAY` and a random gap between emails. Each sent draft is removed from Drafts, and Gmail keeps the email in Sent. Add `--limit 10` to send only some, or `--dry-run` to preview.

**Setup:** the same Gmail app password as for sending (`SMTP_EMAIL` / `SMTP_PASSWORD`), with IMAP turned on (Gmail → Settings → See all settings → Forwarding and POP/IMAP → **Enable IMAP**). Other providers work too: IMAP is found from `SMTP_HOST` (`smtp.x` → `imap.x`), or set `IMAP_HOST` / `IMAP_PORT`. It needs MongoDB (the queue is `email_draft_queue`).

Good to know:
- An address waiting in Drafts is skipped by every platform, including normal sending runs, so it is never drafted twice or sent around your back.
- A draft is matched to its queue entry by the recipient in **To**. If you change the To address in Gmail, the tool treats the draft as deleted and leaves it for you to send yourself.
- If two drafts are addressed to the same person, `--send-drafts` leaves both alone and tells you. Send or delete one in Gmail.

## ⚡ Command cheat sheet

| Goal | Command |
|---|---|
| **LinkedIn** — full run (scrape ➜ filter ➜ extract emails ➜ AI draft ➜ send) | `python main.py --profile devops` |
| LinkedIn — preview everything, send nothing | `python main.py --profile devops --dry-run` |
| LinkedIn — scrape & save emails only (no AI, no SMTP) | `python main.py --profile devops --scrape-only` |
| LinkedIn — send to saved backlog only (no browser) | `python main.py --profile devops --email-only` |
| LinkedIn — force scraping even if `SCRAPE_MODE=false` | `python main.py --profile devops --scrape` |
| LinkedIn — test SMTP login and exit | `python main.py --profile devops --test-smtp` |
| LinkedIn — DB stats (queries searched, posts, pending, sent today, latest replies) and exit | `python main.py --profile devops --status` |
| LinkedIn — who replied to your emails (reads your mailbox, sends nothing; every run also shows this at the end) | `python main.py --profile devops --check-replies` |
| X Radar — the one-week live trial scorecard before auto replies (reads the database only) | `python main.py --profile devops --x-radar --trial` |
| LinkedIn — search every query again, reading only the top 10 newest posts of each (`--rescrape 5` = top 5; default `LINKEDIN_RESCRAPE_MAX_POSTS`) | `python main.py --profile devops --rescrape` |
| LinkedIn — show what each query searches, with its URL (no browser) | `python main.py --profile devops --preview-search` |
| LinkedIn — which queries find posts that fit you and emails | `python main.py --profile devops --query-report` |
| LinkedIn — remove repeat copies of saved posts (backup first) | `python main.py --profile devops --dedupe-posts` (`--dry-run` to count) |
| LinkedIn — sharper search (opt-in) | `LINKEDIN_SMART_QUERY=true`, `LINKEDIN_SCRAPE_DAYS=1`; newest posts first is the default (`LINKEDIN_SORT=relevance` for LinkedIn's ranking) ([details](LINKEDIN.md#-sharper-search-opt-in)) |
| LinkedIn — apply links (job boards, forms, careers pages) from saved posts, checked ➜ CSV | `python main.py --profile devops --apply-links` (`--open`, `--applied URL`) |
| **Referral Radar**: import LinkedIn's export of your connections | `python main.py --import-connections Connections.csv --profile devops` |
| Referral Radar: people LinkedIn doesn't mark (alumni, ex-colleagues) | one per line in `profiles/devops/contacts.txt`: `name \| company \| colleague, Infosys` ([details](REFERRALS.md#your-own-list)) |
| Referral Radar: who to ask at companies hiring for you, with drafted messages ➜ CSV | `python main.py --referrals --profile devops` (`--dry-run`, `"Company"`, `--redraft`) |
| Referral Radar: companies where you know nobody → LinkedIn 2nd-degree searches; intro via a mutual | `python main.py --referrals --open --profile devops`, then `name \| company \| via Priya Sharma \| title` in your `contacts.txt` ([details](REFERRALS.md#3-2nd-degree-an-intro-through-someone-you-know)) |
| Referral Radar: the bot finds people at one company on LinkedIn, then drafts asks (one company per run, capped) | `python main.py --referrals --find-people "Razorpay" --profile devops` |
| Referral Radar: mark what happened / see the funnel | `python main.py --referrals --mark 12 sent --profile devops` · `--referrals --status` |
| LinkedIn — the email a person shows on their profile, one profile at a time | `python main.py --profile devops --find-email https://www.linkedin.com/in/jane-doe` (`--find-email-file people.txt`) ([details](LINKEDIN.md#-a-persons-email-from-their-profile---find-email)) |
| Any platform — save emails to Gmail Drafts instead of sending | add `--gmail-drafts` (or `EMAIL_DELIVERY=drafts`) |
| See the drafts waiting in Gmail | `python main.py --profile devops --drafts` |
| Send the waiting drafts as you edited them | `python main.py --profile devops --send-drafts` (`--limit 10`, `--dry-run`) |
| Any platform — pick the AI for this run | `python main.py --profile devops --ai claude,openai` |
| Any platform — no API key: copy-paste with your ChatGPT/Claude/Gemini | `python main.py --profile devops --ai assisted --dry-run` |
| Outreach in batches with your chat app (export ➜ paste ➜ import) | `python main.py --company-intel --profile devops --outreach --assisted-batch export` |
| **LinkedIn — Kubernetes roles only** ☸️ | `python main.py --profile devops --k8s` |
| LinkedIn — Kubernetes only, preview | `python main.py --profile devops --k8s --dry-run` |
| LinkedIn — Kubernetes only, backlog | `python main.py --profile devops --k8s --email-only` |
| LinkedIn — Kubernetes only, scrape & save | `python main.py --profile devops --k8s --scrape-only` |
| **Wellfound** — full run (scrape ➜ apply ➜ cold email) | `python main.py --wellfound --profile devops` |
| Wellfound — apply to saved jobs only | `python main.py --wellfound --profile devops --apply-only` |
| Wellfound — only jobs posted in the last 24 hours (or the last N days: `--latest 2`) | `python main.py --wellfound --profile devops --latest` |
| Wellfound — queue / DB stats | `python main.py --wellfound --profile devops --status` |
| **Naukri** — full run (scrape ➜ auto-apply ➜ recruiter email) | `python main.py --naukri --profile devops` |
| Naukri — preview (no applying, no sending) | `python main.py --naukri --profile devops --dry-run` |
| Naukri — Kubernetes roles only ☸️ | `python main.py --naukri --profile devops --k8s` |
| Naukri — apply to saved jobs only | `python main.py --naukri --profile devops --apply-only --limit 20` |
| Naukri — only jobs posted in the last 24 hours (or the last N days: `--latest 2`) | `python main.py --naukri --profile devops --latest` |
| Naukri — scrape & save only | `python main.py --naukri --profile devops --scrape-only` |
| Naukri — DB stats | `python main.py --naukri --profile devops --status` |
| **Remote Radar** — fetch worldwide remote/contract ➜ CSV ➜ cold email | `python main.py --remote-radar --profile devops` |
| Remote Radar — preview | `python main.py --remote-radar --profile devops --dry-run` |
| Remote Radar — Kubernetes only ☸️ | `python main.py --remote-radar --profile devops --k8s` |
| **X Radar** — hiring posts + people from X search (separate X account) | `python main.py --x-radar --profile devops` |
| X Radar — check the searches first (opens nothing) | `python main.py --x-radar --profile devops --preview-search` |
| **Tech Trends** — what tech talked about in the last 2 weeks ➜ report + extra X / LinkedIn searches | `python main.py --tech-trends --profile devops` |
| Tech Trends — the last run's trends (reads nothing) | `python main.py --tech-trends --profile devops --status` |
| **X Trends** — what goes viral on X: kinds of post, formats, topics, terms (separate X account) | `python main.py --x-trends --profile devops` |
| X Trends — about your own words | `python main.py --x-trends --profile devops --keywords "ai agents,rust"` |
| Save LinkedIn login session | `python scripts/linkedin_login.py --profile devops` |
| Save Wellfound login session | `python scripts/wellfound_login.py --profile devops` |
| Save X login session (a separate X account, for [X Radar](X.md)) | `python scripts/x_login.py --profile devops` |
| **Company Intel**: founders, socials, public emails, funding, open jobs of YC infra startups | `python main.py --company-intel --profile devops` |
| Company Intel AI outreach: draft ➜ review ➜ send approved | `--company-intel --profile devops --outreach`, then `--outreach --review`, then `--outreach --send` |
| Company Intel for specific companies | `python main.py --company-intel --domain posthog.com --domain supabase.com` |
| Company Intel for the companies behind trending news (run Tech Trends first) | `python main.py --company-intel --profile devops --source trends` |
| Save Naukri login session | `python scripts/naukri_login.py --profile devops` |
| **AI assistant** (optional, 🧪 under testing): ask Antigravity / Claude about all your saved data ([setup](MCP.md)) | the AI app starts `.venv\Scripts\python.exe mcp_server.py --profile devops` itself |

## 🔑 Login session tools

```shell
python scripts/linkedin_login.py                          # LinkedIn, default profile
python scripts/linkedin_login.py --profile devops         # LinkedIn, named profile
python scripts/wellfound_login.py                  # Wellfound, default profile
python scripts/wellfound_login.py --profile devops # Wellfound, named profile
python scripts/naukri_login.py                     # Naukri, default profile
python scripts/naukri_login.py --profile devops    # Naukri, named profile
python scripts/x_login.py --profile devops         # X (a separate X account), named profile; --check / --switch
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

# Referral Radar — who can refer you at the companies hiring for you (weekly, after the runs above)
python main.py --referrals --profile devops           # then send the asks you like and --mark them
```
