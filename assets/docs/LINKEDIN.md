[⬅ Back to README](../../README.md) · [All guides](README.md)

# LinkedIn Automator (`main.py`)

## Full Pipeline (Scrape ➜ Email)
Scrapes recruiter posts matching `LINKEDIN_SEARCH_QUERIES`, keeps relevant ones (keywords + experience), extracts emails, drafts with AI, and sends cold emails with your resume attached:
```shell
python main.py                      # default profile (root .env)
python main.py --profile devops     # named profile
```
After a [Tech Trends](TECH_TRENDS.md) run (`--tech-trends`, up to 7 days old), the scrape also searches `#hiring #<trend>` for the top 3 skill trends (`TRENDS_LINKEDIN_QUERIES`), after your own queries. The log line `🔥 Tech Trends adds` shows them; `TRENDS_FOR_LINKEDIN=false` turns this off.

## Dry Run (Recommended First)
Runs scraping, filtering, email verification, and AI drafting, then prints previews. **No emails are sent and nothing is marked as sent:**
```shell
python main.py --profile devops --dry-run
python main.py --profile devops --email-only --dry-run   # preview the saved backlog
```

## Scrape Only
Scrapes LinkedIn and saves posts + extracted emails to MongoDB as `pending`. Skips AI and SMTP, so SMTP credentials are not required:
```shell
python main.py --profile devops --scrape-only
```

## Backlog Email Mode
No browser. Sends to unsent `pending` emails already in MongoDB (respects `EMAIL_COOLDOWN_DAYS` and `MAX_EMAILS_PER_DAY`):
```shell
python main.py --profile devops --email-only
```

## Force Scrape
Overrides `SCRAPE_MODE=false` in your env for this run:
```shell
python main.py --profile devops --scrape
```

## Test SMTP Connection
Checks your SMTP login and exits:
```shell
python main.py --profile devops --test-smtp
```

## Stop anytime & resume (no repeated searches)
A full run searches every query in `LINKEDIN_SEARCH_QUERIES` (often 50–75 hashtags and phrases), which takes a while. It's safe to stop at any time:

| What | How |
|---|---|
| **Saved after every query** | Each query's posts are saved, filtered and mined for emails **immediately** (MongoDB `scraped_posts` + `extracted_emails`). Stopping with Ctrl+C or closing the window loses at most the query in progress. The run prints how much is already saved, and no emails are written or sent after a stop. |
| **No repeated searches** | A finished query is recorded **per profile and per mode** (normal / `--k8s`) in `scrape_query_state` (when it finished, posts found, times searched), so two tracks sharing a database (e.g. `myname` and `myname_fullstack`) each still run their own searches and filters. On restart, queries finished in the last `LINKEDIN_QUERY_COOLDOWN_HOURS` (default **12**) are skipped instantly, so the run resumes where it stopped. Interrupted queries are searched again; queries that found nothing count as done. |
| **Only new posts** (on by default) | Each query searches only the period since **its own** last finished search: past 24 hours after a daily run, past week after a few days, and your `LINKEDIN_SCRAPE_DAYS` the first time or after a long break. It never goes wider than your setting, and LinkedIn's steps always round up, so nothing in between is missed. Posts you already saved are skipped while scrolling and don't take one of the query's `MAX_POSTS_PER_SEARCH` places. A few newly loaded batches with only such posts end the query (3 when sorted newest first, the default; 5 with `LINKEDIN_SORT=relevance`). A profile or `--k8s` mode sharing the database still reads posts only the other one saw, with its own filters. Posts saved before this feature are read once more, on the first run, so it can record who saw them. `LINKEDIN_INCREMENTAL=false` turns it off. |
| **Search everything again** | `--rescrape` for one run: every query, your full date window, and posts you have are read again. Or `LINKEDIN_QUERY_COOLDOWN_HOURS=0` to always search every query. |
| **See progress** | `--status` shows e.g. `Queries searched: 40/75 in the last 12h`. |
| **Lower RAM** | While reading search results, images and videos from LinkedIn's media servers aren't downloaded (`LINKEDIN_BLOCK_MEDIA=true`, default). This uses Chrome's own blocklist, so the browser cache keeps working and LinkedIn's data requests are never touched. Post text and emails are unaffected; login and security-check pages still load images. If LinkedIn ever shows extra checks, set it to `false`. |
| **How it scrolls** | Like scrolling by hand: the mouse wheel over the results, down to the bottom of the loaded posts, where LinkedIn loads the next batch. This also works when the results scroll in their own panel. It clicks **Show more results** when LinkedIn shows that button, then waits for the new posts (up to 2.5 × `SCROLL_PAUSE_TIME`, 5–12 s). A query ends at `MAX_POSTS_PER_SEARCH`, when nothing more loads twice in a row, or after batches with no new posts. |

```shell
python main.py --profile devops --scrape-only      # stop it whenever you like…
python main.py --profile devops --scrape-only      # …and run again: continues with the remaining queries
python main.py --profile devops --status           # how many queries are done
python main.py --profile devops --rescrape         # every query again, top 10 posts of each (--rescrape 5 = top 5)
```

## 🎯 Sharper search (opt-in)
Searches open on LinkedIn's **Latest** sort (newest posts first) by default, then scroll from the top. The other settings below are **off by default**.

| Setting | What it does |
|---|---|
| `LINKEDIN_SMART_QUERY=true` | Narrows each query with LinkedIn's Boolean search (`AND`, `OR`, `NOT`, brackets): leaves out senior posts you don't qualify for (`senior`), "open to work" posts from job seekers (`seekers`), and requires a hiring word (`hiring`). `all` also requires a "send your resume / CV" phrase (`email`). Or pick parts: `LINKEDIN_SMART_QUERY=seekers,hiring` |
| `LINKEDIN_SORT=relevance` | LinkedIn's own ranking instead of newest posts first (the default, `latest`) |
| `LINKEDIN_SCRAPE_DAYS=1` | Only posts from the past 24 hours (good for a daily run) |
| `LINKEDIN_CONTENT_TYPE=jobs` | Only posts LinkedIn tags as job posts. This can miss plain "we're hiring" posts, so compare with `--query-report` |

How the narrowing stays safe:
- A query you already wrote with `AND` / `OR` / `NOT` or brackets is searched exactly as written.
- Seniority follows `MAX_TARGET_EXPERIENCE`: up to 3 years leaves out senior, lead, principal, staff, head of, director, VP and architect posts. 4–5 years leaves out only principal, staff, head of, director and VP. Above 5 years nothing is left out. Words in your own titles (`YOUR_ROLE`) or in the query itself are never left out, so a Team Lead profile still finds "team lead" posts.
- `hiring` and `email` are added only when the query doesn't already say it (`hiring "DevOps Engineer" email` stays as it is).
- Queries are kept under LinkedIn's length limit by dropping the email phrases first, then the last exclusions.

**Check before you turn it on:** `--preview-search` prints, for every query, what will be searched and the URL. Nothing is opened or scraped. Paste a URL into your browser while signed in to LinkedIn and look at the results.
```shell
python main.py --profile devops --preview-search
```

**See which queries pay off:** `--query-report` lists, per query, the posts found, how many fit you (the same filter the email flow uses), how many had an email, the new emails saved, sent and replied, plus a verdict (`good`, `weak`, `no emails`, or `not enough data yet` under 20 posts). It changes nothing and writes `exports/linkedin_queries[_<profile>].csv`. Posts saved before this report existed don't record their query, so the numbers fill in from your next runs. Run it after a few runs with and without the settings, and drop the weak queries.
```shell
python main.py --profile devops --query-report
```

## 🧹 Remove repeat copies of posts (`--dedupe-posts`)
Before the duplicate check was fixed, a post without a link (most posts in LinkedIn's current layout) was saved again whenever its age label had changed ("15m •" → "16m •"). This removes those copies:
```shell
python main.py --profile devops --dedupe-posts --dry-run   # count only
python main.py --profile devops --dedupe-posts             # clean up
```
- Per post the oldest copy is kept. It gets every profile that saw a copy, plus the query that found it and a link if only a copy had them.
- Every stored fingerprint is brought up to date, so the duplicate check also recognises posts saved before the fix.
- The removed copies are written to `exports/duplicate_posts_backup_<database>_<time>.json` first, and the run is logged in `logs/`.
- Only saved posts change: emails, sent history and replies are untouched. A database shared by several profiles is cleaned once for all of them. Run it while no LinkedIn run is going.

## ☸️ Kubernetes-Only Mode (`--kubernetes` / `--k8s`)
Targets **only Kubernetes roles**. Everything below is active **only when you pass the flag**. Without it, the normal pipeline runs unchanged.

| What changes | With `--k8s` |
|---|---|
| Search queries | Replaced with precise K8s queries: exact titles (Kubernetes Engineer / Administrator, DevOps / SRE / Platform / Cloud Engineer + Kubernetes, EKS / AKS / GKE, OpenShift) + a contact phrase (`email`, `send resume`), plus "immediate joiner" searches and `#kubernetes`/`#k8s`/`#cka` hashtags |
| Relevance filter | Post must mention Kubernetes (kubernetes, k8s, EKS/AKS/GKE, OpenShift, Helm charts, CKA, …) **and** be hiring for a DevOps / SRE / Platform / Cloud / K8s role. A "Java Developer, Kubernetes is a plus" post is rejected |
| `--email-only` backlog | Only pending emails from Kubernetes posts are sent |
| Availability | If `YOUR_NOTICE_PERIOD` is set (e.g. `Immediate joiner`), each email states it in one sentence and the signature gets an `Availability:` line |
| Experience / seniority | Still enforced (`MAX_TARGET_EXPERIENCE`, `EXCLUDE_TITLE_KEYWORDS`) |

```shell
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
| `--rescrape` | Search every query again, including ones finished within `LINKEDIN_QUERY_COOLDOWN_HOURS`, over your full `LINKEDIN_SCRAPE_DAYS` and including posts you already have |
| `--preview-search` | Print what each query searches and its URL with your settings, then exit. Opens no browser |
| `--query-report` | Per-query scorecard (posts, fit, emails, sent, replied, verdict) + CSV, then exit. Read-only |
| `--dedupe-posts` | Remove repeat copies of the same post from the database (backup first). With `--dry-run`: count only |
| `--kubernetes`, `--k8s` | Kubernetes roles only (queries, filter, backlog, availability line) |
| `--ai <list>` | AI providers for this run, in order (`bedrock`, `gemini`, `claude`, `openai`/`chatgpt`, `grok`, `ollama`, `assisted`) |
| `--assisted-site <site>` | Assisted mode: open `chatgpt`, `claude` or `gemini` |
| `--wellfound` | Run the Wellfound automator instead (same as `python main.py --wellfound`) |
| `--naukri` | Run the Naukri automator instead (see section 3) |
| `--remote-radar`, `--remote` | Run the Global Remote/Contract Radar instead (see section 4) |

`--scrape-only`, `--email-only` and `--scrape` can't be combined with each other. `--k8s` and `--dry-run` combine with any of them. The browser's visibility for LinkedIn comes from `HEADLESS` in `.env`.
