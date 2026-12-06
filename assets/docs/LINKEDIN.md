[⬅ Back to README](../../README.md) · [All guides](README.md)

# LinkedIn Automator (`main.py`)

## Full Pipeline (Scrape ➜ Email)
Scrapes recruiter posts matching `LINKEDIN_SEARCH_QUERIES`, keeps relevant ones (keywords + experience), extracts emails, drafts with AI, and sends cold emails with your resume attached:
```powershell
python main.py                      # default profile (root .env)
python main.py --profile devops     # named profile
```

## Dry Run (Recommended First)
Runs scraping, filtering, email verification, and AI drafting, then prints previews. **No emails are sent and nothing is marked as sent:**
```powershell
python main.py --profile devops --dry-run
python main.py --profile devops --email-only --dry-run   # preview the saved backlog
```

## Scrape Only
Scrapes LinkedIn and saves posts + extracted emails to MongoDB as `pending`. Skips AI and SMTP, so SMTP credentials are not required:
```powershell
python main.py --profile devops --scrape-only
```

## Backlog Email Mode
No browser. Sends to unsent `pending` emails already in MongoDB (respects `EMAIL_COOLDOWN_DAYS` and `MAX_EMAILS_PER_DAY`):
```powershell
python main.py --profile devops --email-only
```

## Force Scrape
Overrides `SCRAPE_MODE=false` in your env for this run:
```powershell
python main.py --profile devops --scrape
```

## Test SMTP Connection
Checks your SMTP login and exits:
```powershell
python main.py --profile devops --test-smtp
```

## Stop anytime & resume (no repeated searches)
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

## ☸️ Kubernetes-Only Mode (`--kubernetes` / `--k8s`)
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

## LinkedIn CLI Flags Reference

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
