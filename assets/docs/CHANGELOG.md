[⬅ Back to README](../../README.md) · [All guides](README.md)

# What's new

Recent features and fixes that change behaviour.

## 🆕 New platforms & features

- **LinkedIn: latest posts first (default):** every search now opens on LinkedIn's **Latest** sort, so the newest hiring posts come first and the scraper scrolls down from there. Together with "only new posts", a query ends after 3 loaded batches that bring only posts you already have, since everything further down is older. Each query's log line shows the order (`| newest first`). `LINKEDIN_SORT=relevance` in your `profile.env` switches back to LinkedIn's own ranking. See [Sharper search](LINKEDIN.md#-sharper-search-opt-in).
- **LinkedIn: only new posts (on by default):** each query now searches only the period since its own last search. That is the past 24 hours after a daily run and the past week after a few days; it never goes wider than `LINKEDIN_SCRAPE_DAYS`. Posts you already saved are skipped while scrolling, so they no longer take the query's 50 places, and a few loaded batches with only such posts end the query. Runs are shorter, find more new posts and do less on your LinkedIn account. A profile sharing the database still reads posts only the other one saw. `--rescrape` (once) or `LINKEDIN_INCREMENTAL=false` searches the full window as before. See [Stop anytime & resume](LINKEDIN.md#stop-anytime--resume-no-repeated-searches).
- **LinkedIn duplicate check fixed:** most posts have no link in LinkedIn's current layout, and their text starts with an age label that changes every minute ("15m •" → "16m •"), so the same post was saved again on later runs (about a third of saved posts were repeat copies). Posts are now recognised by their whole text without the age label, "Edited", connection degree and reaction / member counts. The old check compared only the first 250 characters, which in the current layout is mostly the header, and sometimes treated two posts with different recruiters' emails as one. `--dedupe-posts` removes the copies already saved (backup first, `--dry-run` to count). See [Remove repeat copies](LINKEDIN.md#-remove-repeat-copies-of-posts---dedupe-posts).
- **Sharper LinkedIn search (opt-in, off by default):**
  - `LINKEDIN_SMART_QUERY=true` narrows each query with LinkedIn's Boolean search. It leaves out senior posts above your `MAX_TARGET_EXPERIENCE` (never your own titles) and "open to work" posts, and requires a hiring word; `all` also requires a "send your resume" phrase. Queries you wrote with `AND`/`OR`/`NOT` are never changed.
  - `LINKEDIN_SCRAPE_DAYS=1` (past 24 hours) and `LINKEDIN_CONTENT_TYPE=jobs` (only posts tagged as job posts). `LINKEDIN_SORT=relevance` switches back to LinkedIn's own ranking (newest first is the default, see below).
  - `--preview-search` prints each query's search and URL so you can check them in your browser first. `--query-report` scores every query (posts, fit, emails, sent, replied) and writes `exports/linkedin_queries.csv`.
  - Each saved post and email now records the query that found it. See [Sharper search](LINKEDIN.md#-sharper-search-opt-in).
- **Apply links from LinkedIn posts (`--apply-links`):** posts that give a job-board link, a Google Form or a careers page instead of an email now count too. Links in your saved, relevant posts are collected and labelled. Job-board links are read from the company's public feed (title, location, work mode, still open, fits you), and short links are followed except LinkedIn's own `lnkd.in`. The result is a ranked CSV. `--open` opens the top 10; `--applied URL` / `--skip-link URL` remove links from the list. The LinkedIn run itself is unchanged. See [Apply links](USAGE.md#-apply-links-from-your-linkedin-posts).
- **Drafts first, for every platform:** `--gmail-drafts` (or `EMAIL_DELIVERY=drafts`) saves each email to your Gmail Drafts instead of sending it. Edit or delete them in Gmail, then `--send-drafts` sends the rest as you left them, with every usual check. `--drafts` shows the queue and records the drafts you sent or deleted yourself. Needs IMAP turned on in Gmail (same app password). See [Drafts first](USAGE.md#-drafts-first-review-in-gmail-then-send).
- **Fit score:** every company gets a 0-100 score for how well it fits you, with the reasons (`fit_score`, `fit_level`, `fit_reasons` in the export). It counts open roles matching your titles, your skills found in what they build or hire for, your fields, your city, a public email or named founders, growing hiring, and a team size you can reach. Exports and outreach now list the best fit first; `--min-fit 40` leaves weaker ones out of the export.
- **Follow-up tracking:** `--followups` lists sent emails with no reply after 7 days (CSV with a paste-ready note); `--mark-replied`, `--followed-up`, `--stop-followup` and `--snooze` record what you did. Nothing is sent automatically; max 2 follow-ups per company.
- **Company Intel by city (`--city Bengaluru`):** startups based or hiring in one city, for any city worldwide.
  - Bengaluru/Bangalore/BLR, Whitefield, Gurugram→Delhi NCR and other areas of the 15 built-in Indian metros are understood; other cities come from GeoNames.
  - New sources: `--source vc` (Accel, Antler, 3one4 portfolio boards) and `--source wikidata` (companies headquartered in the city).
  - Every ATS job keeps all its locations and work mode; the export gains `hq_city`, `city_match`, `city_evidence`, `job_locations`, `workplace_mix`.
  - robots.txt is now read the standard way: a server error means stay away, 401/403/429 stop the whole site for the run, and `Crawl-delay` is honoured.
- **Safer Company Intel outreach:**
  - An address the company gave in a job listing is emailed first, since it invites applications.
  - A GitHub org's public address is shown for context but never emailed, because GitHub's terms forbid it.
  - Every email ends with where the address was found ("I found this address on your careers page.").
  - Just before sending, an address found on a web page is looked up on that page again, and the email is not sent if the address is gone.
  - Drafts aim for 80–150 words, and subjects that pretend to be a reply or forward (`Re:`, `Fwd:`) are rejected.
- **Do-not-contact list for every platform:** `--do-not-contact jane@acme.com` (or `acme.com`) makes every mailer refuse that address for good. `--do-not-contact-list` shows the list and `--allow-contact` removes an entry. See [Do-not-contact list](COMPANY_INTEL.md#-do-not-contact-list).
- **More job boards in Company Intel:** Workable, Lever's EU boards, Personio, Teamtailor, Pinpoint, Gem and Polymer are read through their public feeds. A careers page's own schema.org job data is used when no board is found, and a site's `security.txt` `Hiring:` line can lead to its careers page.
- **More companies to research:** `--source remoteintech` (Remote In Tech's ~870 remote-friendly companies), `--source oss` (~1,200 commercial open-source companies) and `--source techstars` (Techstars' ~2,800 portfolio companies). `all` includes them. Each company still goes through the job-board check.
- **Company signals in the Company Intel export:**
  - Hiring trend from dated job snapshots ("12 → 18 open roles since …").
  - Funding news from five startup-funding feeds.
  - DNS profile (mail provider, services, DMARC) and domain age.
  - Optional GDELT news (`CI_USE_NEWS=true`) and Tranco rank (`CI_USE_TRANCO=true`).

  See the [Company Intel guide](COMPANY_INTEL.md).
- **Web search with your own key (optional):** add an Exa, Tavily or Brave key (Serper only if you choose it) and Company Intel uses it to find websites for companies known only by name, and to list press mentions from the last 12 months in the export (`web_mentions`). Only company names are searched, a run makes at most 50 searches (`CI_SEARCH_MAX_PER_RUN`), keys are never logged, and Brave results are never kept. Without a key nothing changes. See [Web search](COMPANY_INTEL.md#-web-search-optional-your-own-key).
- **Hacker News "Who is hiring?":** an address in a company's own post is treated as an invitation and emailed first, and the email says it was found there.

- **Setup for Windows, macOS and Linux:** [Getting started](GETTING_STARTED.md) now walks through installing Python, Git, Docker and Chrome on each system, then MongoDB (Docker, native or Atlas), your settings, a first safe run and your logins, with a troubleshooting table per system. The MongoDB Docker command now keeps data in a named volume, restarts with Docker and listens on `127.0.0.1` only.
- **`.env.example` is field-neutral:** search queries, keywords and Wellfound role pages are examples you switch on, so a fresh `.env` searches for your `YOUR_ROLE` titles instead of DevOps ones. Your existing `.env` is not changed. The profile template's resume path is now `assets/resume.pdf`, matching the setup guide, and `EMAIL_RECONTACT_DAYS` plus the Company Intel source switches are documented.
- **Ready for contributors:** a [Contributing guide](../../CONTRIBUTING.md), a code of conduct, a security policy, issue and pull-request templates, and `python scripts/dev_setup.py`, which creates a safe sandbox: a `.env` in preview mode (`DRY_RUN=true`) and a fake `dev` profile with its own database, so nothing real is sent. CI now runs on every pull request, and `.github/rulesets/` holds the branch and tag protection rules.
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
  - Saved jobs remember which profile's search found them (`scraped_for`). See [Only your roles are scraped and applied to](WELLFOUND.md#only-your-roles-are-scraped-and-applied-to).
- **LinkedIn runs survive a stop and never repeat a search:**
  - Posts **and** emails are saved to MongoDB after **every** search query, so stopping mid-run (Ctrl+C or closing the window) loses at most the query in progress.
  - Finished queries are remembered in MongoDB (`scrape_query_state`), so a restart skips queries searched in the last `LINKEDIN_QUERY_COOLDOWN_HOURS` (default 12) and resumes where it stopped. `--rescrape` searches everything again, and `--status` shows the progress.
  - Images and videos are skipped while reading search results (`LINKEDIN_BLOCK_MEDIA=true`), which cuts browser RAM and bandwidth on long runs. Login and security pages still load normally. See [Stop anytime & resume](LINKEDIN.md#stop-anytime--resume-no-repeated-searches).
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
- **No API key? Assisted mode:** use your ChatGPT / Claude / Gemini account by copy-paste (`--ai assisted`), with one paste for up to 10 outreach emails (`--assisted-batch`). See [No API key? Start here](AI_PROVIDERS.md#-no-api-key-start-here).
- **Claude & ChatGPT** join Bedrock, Gemini, Grok and Ollama. Switch each provider on or off with `ENABLE_<NAME>`, or pick them per run with `--ai claude,openai`. See [AI Provider Setup](AI_PROVIDERS.md).
- **Multiple tracks per person:** e.g. `myname` (DevOps) and `myname_fullstack` (backend/Node.js/system design) sharing one history.
- **Docker + CI/CD:** non-root Playwright image with Xvfb, a Compose stack with authenticated MongoDB, and GitHub Actions for lint, type checks, 770+ tests, gitleaks, Trivy, a signed GHCR release, and Dependabot.
- **AI guardrails everywhere:** untrusted job/company text can't steer the AI, and unsafe AI output (secrets, placeholders, injected text, stray contact details) never reaches an email or an application form. See [Security](SECURITY_AND_PRIVACY.md).
- **MIT `LICENSE`** with ownership details.

## 🛠️ Fixes that change behaviour

- **LinkedIn scrolling reaches every batch:** expanded posts make each batch of results thousands of pixels tall, and the scraper scrolled only about one screen per round. It read every post on the page in the first round, so the next rounds found nothing new and the query stopped before LinkedIn loaded more (most queries ended at 10–20 posts). Now each round scrolls with the mouse wheel, like you do by hand, to the bottom of the loaded posts. It also scrolls a results panel with its own scrollbar, clicks **Show more results** when shown, and waits for the new posts instead of a fixed pause. On a test page built like LinkedIn's search, a query now gets all 50 posts instead of 10. See [How it scrolls](LINKEDIN.md#stop-anytime--resume-no-repeated-searches).
- **Closing the browser window stops the run cleanly:** instead of a crash, the run says what is already saved and stops without writing or sending emails. The query in progress is searched again next time.
- **MongoDB not running:** a plain message ("Can't reach MongoDB — is it running?") instead of a traceback.
- **Company Intel job matching follows your profile:** titles such as "Customer Success" or "Support Specialist" were always dropped as off-target. Now a title is off-target only when it isn't part of your own job keywords.
- **Ashby jobs:** roles hidden from the public board are skipped, and hybrid roles are no longer counted as remote. Pay ranges are kept.
- **Lever EU boards** (`jobs.eu.lever.co`) were read from the US API and came back empty. They now use the EU API.
- **Website lookup order:** Wikidata (open data) is tried before Clearbit's unofficial autocomplete.
- **Remote Radar, Himalayas search:** the second results page was a repeat of the first (`offset` is ignored). It now uses `page`.
- **MX check:** a domain whose MX record says it takes no mail ("Null MX") no longer passes.

- **No repeat emails, ever.** Previously Wellfound never marked leads as sent, and platforms didn't share their send history, so recruiters could be emailed again. Now one guard in the mailer checks every platform and profile, plus a global ledger. Stale "pending" leads were repaired. `EMAIL_RECONTACT_DAYS` re-enables follow-ups if you want them.
- **Wellfound applies only to your roles.** The old filter matched any keyword anywhere in the description and accepted ~42% of all jobs, including Sales, Support and Director posts. Now the job **title** decides (`WF_TITLE_KEYWORDS`), with seniority and non-engineering titles excluded, and scraping saves only matching jobs.
- **Remote Radar keeps only your titles:** a job's title must be one of yours, and country locks written in the title are respected. The built-in DevOps lists are gone: if you relied on them, put your lists in your profile (`RR_TITLE_KEYWORDS`, `RR_EXCLUDE_TITLE_KEYWORDS`, `RR_BOARD_CATEGORIES`; the DevOps example is in `.env.example`).
- **Naukri finds more jobs.** The cap now applies per keyword; it used to be one shared budget across all keywords.
- **Wellfound emails use the selected profile's** sender, name and pitch (they used to always use the default `.env`).
- **Playwright version has one source of truth** (`requirements.txt`); CI builds on the matching browser image.
