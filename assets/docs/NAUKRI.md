[⬅ Back to README](../../README.md) · [All guides](README.md)

# Naukri Automator (`--naukri`)

Searches Naukri with `NAUKRI_KEYWORDS` (left out → your `YOUR_ROLE` titles), keeps jobs matching your keywords, seniority and `NAUKRI_MAX_TARGET_EXPERIENCE`, then:
1. Applies natively (1-click apply, then answers the screening chatbot/questionnaire **from your profile fields**).
2. Saves recruiter emails found on job pages/descriptions.
3. Verifies them via MX records, then drafts with your AI chain (Bedrock → Gemini → Grok) and sends with your resume attached.

Requires a saved Naukri session (`python scripts/naukri_login.py --profile devops`). The browser runs **visible** by default because Naukri blocks headless browsers.

**Newest jobs first (default):** each search opens on Naukri's **Sort by: Date**, so the newest jobs are read first. Applying also goes newest first. Every job's posted label ("Just Now", "3 Days Ago") is turned into a posting time when its card is read, and the apply queue is ordered by it. Your daily quota goes to the freshest jobs, including saved jobs in `--apply-only` runs. The log shows each job's age (`[Apply] [1/20] DevOps Engineer @ Acme · posted 2 hours ago`). If Naukri ever shows a different sort on the results page, the log says so, and applying still goes newest first. `NAUKRI_SORT=relevance` in your `profile.env` switches back to Naukri's own ranking and the saved order.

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
| `--scrape-only` | Scrape & save relevant jobs only |
| `--email-only` | Only email pending recruiter emails in MongoDB |
| `--limit <N>`, `--max <N>` | Max applications this run. The 24h quota `NAUKRI_MAX_APPLIES_PER_DAY` still applies |
| `--no-email` | Skip recruiter cold emails |
| `--k8s`, `--kubernetes` | Search `NAUKRI_KUBERNETES_KEYWORDS` + strict Kubernetes role filter (also filters the email backlog) |
| `--status`, `--stats` | Show Naukri DB stats and exit |
| `--headed` | Visible browser (already the default) |

**Safety:** a real (non-dry-run) apply stops with a clear error if `CURRENT_CTC`, `EXPECTED_CTC`, `NOTICE_PERIOD`, `HIGHEST_QUALIFICATION` or `CURRENT_LOCATION` is empty. It also stops when Naukri reports the daily apply limit. Collections: `naukri_scraped_jobs`, `naukri_applied_jobs`, `naukri_extracted_emails`, `naukri_sent_emails`.
