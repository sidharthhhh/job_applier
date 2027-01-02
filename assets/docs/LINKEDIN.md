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

## 💬 Who replied to your emails
At the end of every run, however it ended, your mailbox is read for answers to the emails the bot sent. The summary box counts them next to the emails sent:
```text
║  Emails Sent Today      : 12                            ║
║  Total Sent             : 412                           ║
║  Replies Received       : 3 (1 new)                     ║
║  Reply Rate             : 0.7%                          ║
```
Under it, the people who replied are listed. Newest first, with their company (from the email address), the role from the post, how many days after your email they answered, and a line of what they wrote. A run that ends early (nothing new to send, daily limit) has no summary box, but still lists them:
```text
[Replies] 💬 3 replies in the last 60 days (1 new) · all time: 3 of 412 emails got a reply (0.7%)
  🆕 27 Dec  Asha <hr@acme.com> · acme · DevOps Engineer, 2 days later
        "Thanks for writing, could you share your notice period?"
        Post: https://www.linkedin.com/posts/...
```
```shell
python main.py --profile devops --check-replies    # only this: read the mailbox now, list who replied
python main.py --profile devops --status           # the latest replies already found (no mailbox read)
```

| What | How |
|---|---|
| **Which messages count** | A reply on the same thread as your email (also from a colleague or a personal address), a message from the address you emailed after you emailed it, or `Re: <your subject>` from the same company. A message from that address with a new subject (say, a mass mail) is listed with its subject, so you can judge it. Out-of-office and "we got your email" answers, no-reply senders and newsletters are listed apart and never counted. A delivery failure marks that email `bounced`. |
| **What's saved** | Each answer in MongoDB `email_responses`. A reply marks its email `replied` in `sent_emails`, so the reply rate in `--status` and `--query-report` is real. Every reply in the window goes to `exports/linkedin_replies[_<profile>].csv`. |
| **Read-only** | Folders are opened read-only (All Mail, or the inbox, plus Spam) and only headers are read, plus the body of a reply for its preview. Nothing is marked read, moved or deleted. A dry run saves nothing; its box shows `(+1 found, not saved)`. Dates are in your computer's time zone. Ctrl+C during the check skips only the check: the summary box still prints. |
| **Fast** | The first check reads the last `REPLY_CHECK_DAYS` days (60) of mail. Later checks read only what arrived since the last one. |
| **Setup** | The same Gmail app password as sending (`SMTP_EMAIL` / `SMTP_PASSWORD`), with IMAP on. A mailbox problem only prints a warning; the run itself is unaffected. `CHECK_REPLIES=false` turns it off. |

## Stop anytime & resume (no repeated searches)
A full run searches every query in `LINKEDIN_SEARCH_QUERIES` (often 50–75 hashtags and phrases), which takes a while. It's safe to stop at any time:

| What | How |
|---|---|
| **Saved after every query** | Each query's posts are saved, filtered and mined for emails **immediately** (MongoDB `scraped_posts` + `extracted_emails`). Stopping with Ctrl+C or closing the window loses at most the query in progress. The run prints how much is already saved, and no emails are written or sent after a stop. |
| **The leads CSV is saved after every query too** | `exports/linkedin_leads[_<profile>].csv` (job title, poster, emails, phones, job links) is updated after each query, not only at the end. A run that stops early (Ctrl+C, window closed, an error) keeps the leads it found, and the stop message says where they are. Leads from earlier runs stay in the file. If the file is open in Excel, the run says so once, keeps going, and writes it after the next query (the leads are in MongoDB either way). |
| **Emails from a stopped run are sent next time** | Emails a scraping run saves are marked as waiting to be sent by that profile and mode. A run you stopped before its send step leaves them waiting, so the next run sends them along with its own new ones (role guardrail, duplicate check and daily limit apply as usual). An unsent email found again in a new post is queued too. An email leaves the queue once it is sent, bounced, drafted, invalid, emailed already, or skipped by the role guardrail. Older saved emails stay for `--email-only`. `--status` shows how many are waiting. |
| **No repeated searches** | A finished query is recorded **per profile and per mode** (normal / `--k8s`) in `scrape_query_state` (when it finished, posts found, times searched), so two tracks sharing a database (e.g. `myname` and `myname_fullstack`) each still run their own searches and filters. On restart, queries finished in the last `LINKEDIN_QUERY_COOLDOWN_HOURS` (default **12**) are skipped instantly, so the run resumes where it stopped. Interrupted queries are searched again; queries that found nothing count as done. |
| **Only new posts** (on by default) | Each query searches only the period since **its own** last finished search: past 24 hours after a daily run, past week after a few days, and your `LINKEDIN_SCRAPE_DAYS` the first time or after a long break. It never goes wider than your setting, and LinkedIn's steps always round up, so nothing in between is missed. Posts you already saved are skipped while scrolling and don't take one of the query's `MAX_POSTS_PER_SEARCH` places. A few newly loaded batches with only such posts end the query (3 when sorted newest first, the default; 5 with `LINKEDIN_SORT=relevance`). A profile or `--k8s` mode sharing the database still reads posts only the other one saw, with its own filters. Posts saved before this feature are read once more, on the first run, so it can record who saw them. `LINKEDIN_INCREMENTAL=false` turns it off. |
| **Search everything again** | `--rescrape` for one run: every query, your full date window, and posts you have are read again. Or `LINKEDIN_QUERY_COOLDOWN_HOURS=0` to always search every query. |
| **See progress** | `--status` shows e.g. `Queries searched: 40/75 in the last 12h` and `Waiting to send: 29`. |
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
| | ⚠️ **Long searches can find nothing.** With `all`, a hashtag search grows to about 20 words and operators, and LinkedIn returned 0 posts for every search in a real run. Plain hashtags (`#devops #hiring`) work best. If you try it, use one part (`seekers`) and check `--query-report` |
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

## Role guardrail: only your roles, or similar ones
Before any email is drafted, each lead's post is checked again. A post that names the role it hires for ("Hiring a Frontend Developer…") is emailed only if that role is yours or a similar one. That holds even when it mentions one of your skills in passing ("Docker is a plus"), and it applies to your saved backlog (`--email-only`) too.
- **Your roles:** the titles in `YOUR_ROLE` and the job titles in `TARGET_ROLE_KEYWORDS`.
- **Similar:** the same role family or a related one, such as DevOps ~ SRE ~ Platform ~ Cloud ~ Infrastructure ~ MLOps, Backend ~ Full Stack ~ Frontend, or Data Engineer ~ ML ~ Data Analyst. A tech word in a title points to its family ("AWS Engineer" → DevOps/Cloud, "Python Developer" → Backend).
- **Never similar:** sales, marketing, HR / recruiting, content and accounting titles stay off-target even when they name a tech word ("AWS Sales Executive"), unless your own role has that word.
- A post hiring for several roles is emailed if one of them fits. A post that names no role title is left to the keyword check, as before.
- `SIMILAR_ROLES=backend,python developer` in `profile.env` adds roles you'd take; `ROLE_GUARDRAIL=false` turns the check off. The log shows each skipped lead and why.

When a post asks for more years than your `YOUR_EXPERIENCE` (its minimum is above yours, e.g. "3-5 years" with 2), the email adds one honest sentence: slightly less formal experience, strong hands-on potential. Inside the range ("1-3 years") or under a ceiling ("up to 4 years") it adds nothing. "Up to 4 years" is now read as a ceiling everywhere, so such posts are no longer rejected as needing 4+ years.

## 📇 A person's email from their profile (`--find-email`)
Give one LinkedIn profile (or a few, or a file of them); the bot opens each one in turn and keeps an email only where the person shows it. No LinkedIn API, no paid lookup service, nothing guessed.
```shell
python main.py --profile devops --find-email https://www.linkedin.com/in/jane-doe
python main.py --profile devops --find-email jane-doe john-smith        # several: one after another
python main.py --profile devops --find-email-file people.txt           # one link or name per line, # comments
python main.py --profile devops --find-email jane-doe --refresh        # look again, ignore the saved result
```
For each profile, in your logged-in bot's window, step by step, stopping once the person's own email is found:
1. **The profile:** name, headline, connection degree, current company, the About section (an email or phone written there, also as `name [at] site [dot] com`), and whether LinkedIn shows a **Message** button (you can message them without connecting) or **Connect**.
2. **Contact info.** LinkedIn shows the email here mostly to **1st-degree connections**, and only if they allow it. It also reads the phone, websites, X, WhatsApp and other links shown here.
3. **GitHub**, if they list one: the email they made public on GitHub (GitHub's public API, no key, no login).
4. **Their own website** (home, `/contact`, `/about`): only an email on the site's own domain or a personal webmail address.
5. **Their recent posts:** "send your CV to …", a phone number, a booking link.
6. **Their company**, for people with nothing public of their own. The company's LinkedIn page gives its website, and the bot keeps the company's `careers@` / `hr@` / `hello@` addresses and any address on it that carries the person's name. Each company page is read once a month, however many people work there.

Steps 3–6 are for people you aren't connected with. Phones, WhatsApp, X, booking pages and the like are kept exactly as written, never guessed, completed or contacted by the tool. Each result ends with **👉 Best way**: the most direct channel the person published (their own email, then a company address, a LinkedIn message, a booking page, phone / WhatsApp, X, then a connection request).

Each email is checked (syntax, a mail server for its domain, throwaway and system addresses), marked if it is on your do-not-contact list or already emailed, and saved in your database (`linkedin_email_lookups`) and `exports/linkedin_emails[_<profile>].csv`. Nothing is emailed.

- **One at a time, at a person's pace.** 20–60 s between profiles, at most 30 profiles opened a day (each can mean up to 3 LinkedIn pages: the profile, their posts and the company). A profile looked up in the last 30 days is answered from the database without opening it again.
- **Stops at any check.** A login, checkpoint or captcha page ends the run. What was found is kept and the rest waits for the next run. The bot never tries to get past one.
- **Safe website reads.** On LinkedIn only `https://www.linkedin.com/in/<name>/` pages (the profile, Contact info, recent activity) and `https://www.linkedin.com/company/<name>/about/` are opened. A website is read without your LinkedIn cookies, over http(s) on the standard ports, and only if it resolves to a public address (every redirect is checked again). It also has to allow it in robots.txt, be HTML, and be under 600 KB.
- **Shows what it could read.** Each profile logs `read: name ✓, degree 2nd, about ✓, contact info ✓ (2 links, 1 email)`, so you can tell "no email shown" from "the page wasn't read". A lookup that went wrong (no name, or Contact info didn't open) is tried again on the next run instead of being reused.
- **Emails and phones stay out of the log files.** The console shows them in full; `logs/` gets masked ones (`j***@acme.io`, `*********210`).

Settings in `profile.env`, all optional:
```env
LI_FIND_EMAIL_PER_DAY=30         # profiles opened a day (saved results don't count)
LI_FIND_EMAIL_GAP_MIN=20         # seconds between two profiles
LI_FIND_EMAIL_GAP_MAX=60
LI_FIND_EMAIL_CACHE_DAYS=30      # reuse a lookup this recent (0 = always open)
LI_FIND_EMAIL_WEBSITES=true      # false = never read the person's website
LI_FIND_EMAIL_GITHUB=true        # the public email on their GitHub
LI_FIND_EMAIL_POSTS=true         # their recent posts
LI_FIND_EMAIL_COMPANY=true       # their company's LinkedIn page and website
LI_FIND_EMAIL_PHONE_REGION=IN    # numbers written without +country code are read as this country's
LI_FIND_EMAIL_DEBUG=false        # true = save each page as the bot saw it to logs/find_email_debug/ (if LinkedIn's layout changed)
```
Use what you find the way the person meant it to be used, and follow LinkedIn's terms and email rules (CAN-SPAM, GDPR, India's DPDP Act).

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
| `--status`, `--stats` | Show LinkedIn DB stats (queries searched, posts, pending, sent today, replies, the latest people who replied) and exit. Never starts a run |
| `--check-replies` | Read your mailbox now and list who replied to your emails ([details](#-who-replied-to-your-emails)). Sends nothing; every run also does this at the end |
| `--rescrape` | Search every query again, including ones finished within `LINKEDIN_QUERY_COOLDOWN_HOURS`, over your full `LINKEDIN_SCRAPE_DAYS` and including posts you already have |
| `--preview-search` | Print what each query searches and its URL with your settings, then exit. Opens no browser |
| `--query-report` | Per-query scorecard (posts, fit, emails, sent, replied, verdict) + CSV, then exit. Read-only |
| `--dedupe-posts` | Remove repeat copies of the same post from the database (backup first). With `--dry-run`: count only |
| `--kubernetes`, `--k8s` | Kubernetes roles only (queries, filter, backlog, availability line) |
| `--find-email PROFILE [...]`, `--find-email-file FILE` | Look up the email each LinkedIn profile shows (Contact info, About, GitHub, their website, their posts, their company), plus phones and other ways to reach them, one at a time ([details](#-a-persons-email-from-their-profile---find-email)). `--refresh` looks again, `--limit N` takes the first N |
| `--ai <list>` | AI providers for this run, in order (`bedrock`, `gemini`, `claude`, `openai`/`chatgpt`, `grok`, `ollama`, `assisted`) |
| `--assisted-site <site>` | Assisted mode: open `chatgpt`, `claude` or `gemini` |
| `--wellfound` | Run the Wellfound automator instead (same as `python main.py --wellfound`) |
| `--naukri` | Run the Naukri automator instead (see section 3) |
| `--remote-radar`, `--remote` | Run the Global Remote/Contract Radar instead (see section 4) |

`--scrape-only`, `--email-only` and `--scrape` can't be combined with each other. `--k8s` and `--dry-run` combine with any of them. The browser's visibility for LinkedIn comes from `HEADLESS` in `.env`.
