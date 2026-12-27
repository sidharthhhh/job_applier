[⬅ Back to README](../../README.md) · [All guides](README.md)

# Naukri Automator (`--naukri`)

Searches Naukri with `NAUKRI_KEYWORDS` (left out → your `YOUR_ROLE` titles), keeps jobs matching your keywords, seniority and `NAUKRI_MAX_TARGET_EXPERIENCE`, then:
1. Applies natively (1-click apply, then answers the screening chatbot/questionnaire **from your profile fields**).
2. Saves recruiter emails found on job pages/descriptions.
3. Verifies them via MX records, then drafts with your AI chain (Bedrock → Gemini → Grok) and sends with your resume attached.

Requires a saved Naukri session (`python scripts/naukri_login.py --profile devops`). The browser runs **visible** by default because Naukri blocks headless browsers.

**Newest jobs first (default):** each search opens on Naukri's **Sort by: Date**, so the newest jobs are read first. Applying also goes newest first. Every job's posted label ("Just Now", "3 Days Ago") is turned into a posting time when its card is read, and the apply queue is ordered by it. Your daily quota goes to the freshest jobs, including saved jobs in `--apply-only` runs. The log shows each job's age (`[Apply] [1/20] DevOps Engineer @ Acme · posted 2 hours ago`). If Naukri ever shows a different sort on the results page, the log says so, and applying still goes newest first. `NAUKRI_SORT=relevance` in your `profile.env` switches back to Naukri's own ranking and the saved order. How far back a search goes is `NAUKRI_FRESHNESS_DAYS` (e.g. `7`).

**Jobs to apply on the company site:** Naukri can't apply for you when a job says "Apply on company site" (logged as `External ATS`). The bot reads where that button leads: the link, or the tab it opens, which is closed straight away with nothing filled in. At the end of the run it lists every such job with the company's apply link and the Naukri page:
```
  🔗 APPLY ON THE COMPANY SITE YOURSELF (2)
   1. DevOps Engineer @ Acme · Pune · posted 2 days ago
      Company site : https://careers.acme.io/jobs/42
      Naukri page  : https://www.naukri.com/job-listings-...
```
Every company-site job saved so far, from all runs (newest first), is also written to `exports/naukri_external_apply[_<profile>].csv`. When the company link can't be read, the Naukri page's button still leads there.

**Apply on those company sites too:** `python main.py --ats-apply naukri --profile you` (add `--dry-run` first to see it fill without sending), or set `NAUKRI_APPLY_COMPANY_SITES=true` to start it automatically at the end of every Naukri run (`NAUKRI_COMPANY_SITES_LIMIT` caps it per run).
- **Which jobs:** company-site jobs whose link was read. The title must name your role family: the strict role guardrail, plus `ATS_TITLE_KEYWORDS` / `ATS_TITLE_EXCLUDE` if set. The job must also need no more than `MAX_TARGET_EXPERIENCE` years.
- **How:** Greenhouse / Lever forms directly; BambooHR and Zoho Recruit jobs by their own handlers. Workday and other career sites get an account when they ask for one, made with `CAREER_ACCOUNT_EMAIL` and a unique password per site. Verification emails are read from your mailbox. Passwords are kept in Windows Credential Manager. A site where the password is unknown or no longer works gets "Forgot password" and a new one. Only career platforms and the company's own domain are opened; other sites are listed for you. One-time codes the site emails you are read from your mailbox and typed in, and ads and pop-ups are closed. Marks (`CLASS_10_RESULT`, `CLASS_12_RESULT`, `DEGREE_RESULT`) and, when set, `GENDER` / `ETHNICITY` / `DISABILITY` answer those questions.
- **Left for you:** `exports/manual_apply_<you>.csv` lists every job that needs you (a question, a check, an unknown site) with why and its link.
- **Limits and logs:** the same limits, record and export as [Apply on Greenhouse / Lever / Workday](COMPANY_INTEL.md#apply-on-company-career-sites---ats-apply), with its own log file.
- **Old jobs:** jobs saved before the link capture existed (before Dec 20) have no company link, so they are not included.

**Only the newest jobs (`--latest [DAYS]`):**
```shell
python main.py --naukri --profile devops --latest                 # jobs posted in the last 24 hours
python main.py --naukri --profile devops --latest 2               # the last 2 days (48 hours); any number 1-30
python main.py --naukri --profile devops --latest --dry-run       # see which ones first
python main.py --naukri --profile devops --latest 3 --apply-only  # saved jobs posted in the last 3 days only
```
- **Searches:** Naukri's own "posted within" filter, newest first, for this run only. Naukri offers 1, 3, 7, 15 and 30 days, so the smallest that covers your window is used (`--latest 2` asks for 3 days), and each card is then checked against your exact window. `NAUKRI_FRESHNESS_DAYS` isn't used and isn't changed.
- **Every card is checked when it is read:** a job whose posted label is older than the window is left out. For `--latest`, "1 Day Ago" still counts and "2 Days Ago" doesn't; for `--latest 2`, "2 Days Ago" counts and "3 Days Ago" doesn't. A card without a readable label stays, because the search itself asked for that window; the log counts them, and warns if a whole page shows no posted dates (a sign Naukri changed its page). A results page with only older jobs ends that keyword early.
- **The log says why:** each page lists what it left out (`left out: 20 posted more than 24h ago, 3 need more than 3 yrs, 12 already found earlier in this run`), and the relevance step counts its reasons (`36 filtered out: 20 senior title, 12 not your role, 4 needs more experience`). Fresh jobs overlap a lot between similar keywords, so later searches often add few new ones.
- **Applying:** only the relevant jobs this run found. With `--apply-only`, a saved job needs a known posting time inside the window, counted from now; older ones wait for a normal run, nothing is deleted.
- **Company sites too:** with `NAUKRI_APPLY_COMPANY_SITES=true`, the company-site step at the end runs as `--ats-apply naukri --latest DAYS` with the same window.
- Works with `--location`, `--limit` and `--k8s`.

**One place per run (`--location`):**
```shell
python main.py --naukri --profile devops --location Pune
python main.py --naukri --profile devops --location "Bangalore, Hyderabad"
python main.py --naukri --profile devops --location remote --apply-only   # saved remote jobs only
```
- **Replaces your setting for this run:** `NAUKRI_LOCATIONS` isn't used and isn't changed.
- **Searches:** each search opens Naukri's page for that place (`devops-engineer-jobs-in-pune`), still newest first. `remote` (or `wfh`) uses Naukri's work-from-home filter.
- **Applying:** only jobs in one of those places are applied to, saved jobs in `--apply-only` runs included. A job in "Bengaluru, Hyderabad" counts for `--location bangalore`.
- **Other spellings count:** Bengaluru / Bangalore, Gurugram / Gurgaon, Mumbai / Navi Mumbai, and `Delhi NCR` covers Delhi, Gurugram, Noida, Faridabad and Ghaziabad. A job with no location shown is skipped.

**How many jobs:** every keyword in `NAUKRI_KEYWORDS` is a separate search. `NAUKRI_PAGES_PER_SEARCH` sets how many result pages each search reads, and `NAUKRI_MAX_POSTS_PER_KEYWORD` caps jobs **per keyword** (each keyword gets its own budget). `NAUKRI_FRESHNESS_DAYS` sets how recent jobs must be. A wide setup (~28 keywords × 5 pages × 30 days) collects many more jobs but takes 20–30 minutes to scrape. Applying is still capped by `NAUKRI_MAX_APPLIES_PER_DAY` and by Naukri's own daily limit.

```shell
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
| `--latest [DAYS]` | Only jobs posted in the last 24 hours this run, or the last DAYS days (1-30, e.g. `--latest 2`): Naukri's "posted within" search, newest first, every card's posted label checked; with `--apply-only`, saved jobs from that window |
| `--scrape-only` | Scrape & save relevant jobs only |
| `--email-only` | Only email pending recruiter emails in MongoDB |
| `--limit <N>`, `--max <N>` | Max applications this run. The 24h quota `NAUKRI_MAX_APPLIES_PER_DAY` still applies |
| `--no-email` | Skip recruiter cold emails |
| `--k8s`, `--kubernetes` | Search `NAUKRI_KUBERNETES_KEYWORDS` + strict Kubernetes role filter (also filters the email backlog) |
| `--status`, `--stats` | Show Naukri DB stats and exit |
| `--headed` | Visible browser (already the default) |

**Safety:** a real (non-dry-run) apply stops with a clear error if `CURRENT_CTC`, `EXPECTED_CTC`, `NOTICE_PERIOD`, `HIGHEST_QUALIFICATION` or `CURRENT_LOCATION` is empty. It also stops when Naukri reports the daily apply limit. Collections: `naukri_scraped_jobs`, `naukri_applied_jobs`, `naukri_extracted_emails`, `naukri_sent_emails`.
