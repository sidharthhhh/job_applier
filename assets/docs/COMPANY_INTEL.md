[⬅ Back to README](../../README.md) · [All guides](README.md)

# Company Intel (`--company-intel`)

Researches startups for outreach. **Where companies come from** (`--source`):

| `--source` | Companies | Notes |
|---|---|---|
| `yc` (default) | Hiring YC startups matching your field | YC open dataset (yc-oss) |
| `wellfound` | Startups from the jobs your **Wellfound automator already scraped** (~730 companies) | No extra Wellfound requests. Adds team size, pay, pitch and Wellfound link |
| `boards` | Companies hiring on **Himalayas, WeWorkRemotely, Remotive, Jobicy, RemoteOK, Working Nomads, Arbeitnow, HN "Who is hiring"** | Live via Remote Radar's fetchers. `--sources himalayas,weworkremotely` picks boards |
| `hn` | Companies posting in Hacker News' monthly **"Ask HN: Who is hiring?"** threads (the last `CI_HN_MONTHS`, default 2) | Official HN Search API (Algolia), never the HN website. See [HN "Who is hiring?"](#hn-who-is-hiring---source-hn) below |
| `remoteintech` | ~870 remote-friendly tech companies from [Remote In Tech](https://remoteintech.company/companies/) | One public page. Filtered by `CI_REGIONS`: worldwide companies plus your regions (India counts as Asia) |
| `oss` | ~1,200 commercial open-source companies from [Awesome-OSS-Companies](https://github.com/Chinstrap-Community/Awesome-OSS-Companies) | One file. Filtered by `CI_COMPANY_KEYWORDS` when set. Its data licence is non-commercial (CC BY-NC 4.0): fine for your own job search, don't republish the list |
| `techstars` | ~2,800 Techstars portfolio companies from the company sitemap of [Techstars' job board](https://jobs.techstars.com/jobs) | Names only; websites are found like board names below |
| `trends` | Companies behind the news of your last [Tech Trends](TECH_TRENDS.md) run: funding headlines, Launch HN / Show HN launches, fast-growing open-source orgs | Run `--tech-trends` first (used up to `TRENDS_MAX_AGE_DAYS`, default 7, old). Each company keeps why it was picked (`raised $3B — techcrunch_ai`) |
| `mnc` | Large companies and well-known product companies hiring in India, each with its job board (Workday, SmartRecruiters, Greenhouse, Lever, Ashby). The built-in list is [`engine/research/data/mnc_india.txt`](../../engine/research/data/mnc_india.txt); `CI_MNC_FILE` uses your own | Not part of `all` (big companies, many jobs each). See [Large companies](#large-companies---source-mnc) below |
| `all` | All of the above except `mnc`, **merged**: one profile per company with every source and job. With `hn` in the mix, the `boards` pass skips `hn_hiring` (the same threads, read more thinly) | |
| `--domain` / `--domains-file` | Exactly the companies you name | |

For `wellfound` / `boards` / `hn`, only companies with at least one job matching **your** roles are kept, ranked by number of matching openings. The lists (`remoteintech`, `oss`, `techstars`) say who exists, not who is hiring: research checks each company's own job board, and companies with open roles for you come first in the export and outreach. Boards and Techstars list company *names*, so the website is found automatically:
1. an apply link on the company's own site
2. Wikidata (open data)
3. a web search, if you set up a search key (see [Web search](#-web-search-optional-your-own-key))
4. Clearbit's public company autocomplete (unofficial, so it is tried last)

Search and Clearbit candidates are **verified** (the homepage must mention the company by name), and every result is cached. Companies whose website can't be found still appear in the export with their listed jobs.

#### Large companies (`--source mnc`)
Big companies rarely link their job board in a careers page's plain HTML, so each line of the list names the board directly:
```
Nvidia | nvidia.com | workday:nvidia:wd5:NVIDIAExternalCareerSite
Bosch  | bosch.com  | smartrecruiters:BoschGroup
Stripe | stripe.com | greenhouse:stripe
```
- **Workday** (`tenant.wdN.myworkdayjobs.com/Site` → `workday:tenant:wdN:Site`): the JSON the career site's own search page reads. The site's robots.txt is checked first. Only jobs in your countries are read, using the board's own location filter (`CI_JOB_COUNTRIES`, default: the countries in `CI_REGIONS`, so `India`). At most 200 jobs per board, newest first; if more are open, your job keywords are searched for instead. Titles that match your keywords get their job page read too (every location, posting date, years of experience).
- **SmartRecruiters** (`jobs.smartrecruiters.com/<Company>` → `smartrecruiters:<Company>`): the public Posting API, filtered by country; "Entry Level" postings count as 0 years.
- **Your own list:** same format, one company per line, in a file you point `CI_MNC_FILE` at. Find a company's board by opening one of its job ads: the address shows `myworkdayjobs.com`, `smartrecruiters.com`, `greenhouse.io`, `lever.co` or `ashbyhq.com`.
- Workday and SmartRecruiters links are now also read when a careers page or a post links them (any `--source`, and `--apply-links`).
- Every run writes **`company_intel_jobs_<source>_<time>.csv`** next to the company export: one row per role that fits you (company, title, locations, workplace, years asked, level, posted, board, apply link), newest first. Applying stays with you: Workday and most big boards need an account per company.

#### Apply on company career sites (`--ats-apply`)
```
python main.py --ats-apply --profile you --limit 3 --dry-run   # fill forms, send nothing: check the answers
python main.py --ats-apply --profile you --limit 5             # apply (all sources)
python main.py --ats-apply naukri --profile you                # only Naukri's "apply on company site" jobs (also: intel, links)
```
- **Which jobs:** the Greenhouse, Lever and Workday roles Company Intel saved (`intel`; any `--source`, e.g. `mnc`). Also Greenhouse / Lever links from your saved posts that `--apply-links` found open and fitting you (`links`), and Naukri's "Apply on company site" jobs (`naukri`; any career site, see [Naukri](NAUKRI.md)). Naukri titles get the strict role check: the title must name your role family. `ATS_TITLE_KEYWORDS` / `ATS_TITLE_EXCLUDE` narrow every source by title words. `ATS_BOARDS` switches boards off (`greenhouse,lever,workday,bamboohr,zoho,site`). Each one is checked again for this profile: your job keywords and experience, the role guardrail (your roles or similar ones), and your countries (`CI_JOB_COUNTRIES`: an office there, or remote open to it). Locations are placed from your country's city names, well-known cities worldwide (Toronto, Seattle, London, ...), US state codes ("Austin, TX") and words like "US Remote" or "Home based - APAC", plus the GeoNames city list if Company Intel downloaded it. A job whose location still can't be placed (e.g. "N/A") is skipped unless `ATS_UNKNOWN_LOCATION=true`. Newest first.
- **How:** the company's own public form, in a visible browser window. Answers come from your profile (name, email, phone, links, experience, notice period, pay, current company), then AI for the rest. Cover-letter boxes get a short note.
- **Marks and diversity questions:** 10th, 12th and degree marks come from `CLASS_10_RESULT`, `CLASS_12_RESULT` and `DEGREE_RESULT`, shaped to the box: a number box gets the number, a list the range that holds it. A percentage box never gets a CGPA number. Gender, ethnicity, disability and veteran questions are answered from `GENDER`, `ETHNICITY`, `DISABILITY` and `VETERAN` when you set them, else "prefer not to say". Sexual orientation and pronouns are never answered. Your resume is uploaded from `RESUME_PATH`.
- **Greenhouse forms are read from Greenhouse's own question list** (the job board's public API): the exact wording and options of every question, filled by the field's id. School, degree and discipline come from `UNIVERSITY`, `DEGREE`, `DISCIPLINE`; the phone's country from `YOUR_COUNTRY`.
- **Your own answers first:** `profiles/<you>/form_answers.txt`, one `question words | answer` per line (see [form_answers.txt.example](../../profiles/_template/form_answers.txt.example)). They're used before any rule or AI, on every platform's forms. AI answers to list questions are remembered for the run, so the same question on the next form costs no AI call. After each run, `exports/form_questions_<you>.csv` lists the questions the AI answered or nobody could: copy the ones you care about into your answers file.
- **Workday** (`*.myworkdayjobs.com`, e.g. 39 of the `mnc` companies): Apply, then "Use My Last Application", "Autofill with Resume" or "Apply Manually". It signs in with your saved account for that company's site, or creates one. Each step is filled (resume, My Information incl. `ADDRESS_LINE` / `CITY` / `STATE` / `POSTAL_CODE`, My Experience, questions, disclosures), then Save and Continue, and Submit on Review. A step it can't complete waits for you in the window and carries on once you press Save and Continue.
- **BambooHR** (`<company>.bamboohr.com/careers/<id>`): "Apply for This Job" opens the form. Name, email, phone, address, desired pay and links come from your profile, and the resume is attached and checked. The "Please leave this field blank" bot-trap box is locked so it stays empty. BambooHR forms carry a reCAPTCHA "I'm not a robot" box. You tick it in the window and the bot presses Submit Application right after, then checks it was sent. With nobody waiting, the filled tab is kept for the end of the run, and it is sent once you tick the box.
- **Zoho Recruit** (`<company>.zohorecruit.in/.com/.eu/jobs/Careers/<id>`): "I'm interested" opens the form on the same page. Experience goes in as years (`2`), current and expected salary in rupees (`9 LPA` → `900000`), and the mobile without +91 when the form shows the code. Picklists (city with its search box, notice period, …) are opened and picked from your profile. Home town and preferred location come from `CITY` and `PREFERRED_LOCATIONS`. The resume goes in the Resume box only: the "Autofill" upload, the Photo box and the skill tags are left alone. A privacy-consent box is ticked. Required picklists your profile can't answer are left for you, never guessed.
- A Naukri or company-page link that leads to a BambooHR or Zoho Recruit job is handed to these handlers too, and saved under both links.
- **Other company career sites** (best effort): it follows Apply buttons, signs in or signs up when asked, fills the application form and sends it when complete. Big portals vary a lot, so expect some 🙋 jobs to finish yourself.
  - **Handed to the real platform:** when a company page leads to Workday, Greenhouse or Lever (the page itself, or their form embedded in it), that platform's own handler finishes the job. A Greenhouse form embedded on a company site is read from Greenhouse's question list, like any Greenhouse job. The job is saved under both links, so it is never applied to twice.
  - **Forms in embedded frames:** job-platform widgets on a company page (Zoho Recruit, BambooHR, Freshteam…) are filled inside their frame.
  - **Submit and "was it sent?":** the Submit button is also found just outside the form (common on modern sites). An application counts as sent on a thank-you text, or when the site accepted the form and then the form went away, the page changed or the form was cleared. A form the site sends back with an error is reported with that error. A form is never sent twice: when the site shows nothing after Submit, the job is left for you to check.
  - Newsletter, job-alert and job-search boxes are never mistaken for the application form.
- **Which sites:** career platforms (Workday, Greenhouse, Lever, Zoho Recruit, Darwinbox, Keka, iCIMS, SuccessFactors, ...) and the company's own domain are applied on. Any other site (a staffing agency's portal, say) is not opened: it goes in the manual file for you to check. `ATS_TRUSTED_DOMAINS` adds sites you trust, `ATS_SKIP_DOMAINS` lists sites never to apply on, and `ATS_SITE_TRUST=all` applies on any site. A link you give with `--job-url` is always tried.
- **Accounts:** made with `CAREER_ACCOUNT_EMAIL` (default `SMTP_EMAIL`), each site with its own strong random password. Passwords are kept in Windows Credential Manager (Keychain on macOS, Secret Service on Linux) under "job-applier career site". `profiles/<you>/career_accounts.json` keeps only the site, email and status, and passwords from an older file are moved out of it. Without a credential store, or with `CAREER_PASSWORD_STORE=file`, they stay in that file (never committed, never logged). `python main.py --ats-accounts --profile you` lists the accounts, never the passwords.
- **Saved password first, else a reset:** a site with a saved password is signed in with it. When there is none (an account you made yourself) or it no longer works, it clicks "Forgot password", reads the reset email, sets a new unique password and saves it, then signs in. The password is saved before the site is changed, so it is never lost.
- **Verification emails:** when the account email is your `SMTP_EMAIL`, the link or code a site emails (verify or reset) is read from that mailbox with its app password. It is read-only (nothing marked read or deleted), only messages from after the request are read, and only links on the site's own domain are opened. Hidden bot-trap boxes on forms are never filled, and captchas are left to you.
- **One-time codes (OTP):** when a site emails a code while you sign in or apply (Greenhouse's security code included), it is read from the same mailbox and typed in, one character per box when the page splits it. This only happens when the code went to that mailbox. A code sent by SMS waits for you in the window. Postal, PIN, referral and promo code boxes are never taken for an OTP box.
- **Ads and pop-ups:** requests to ad networks are blocked, and tabs an ad opens are closed. Cookie banners get "Reject all" when offered, else "Accept". Newsletter, job-alert and offer pop-ups are closed. A pop-up with an application, sign-in, upload or security check in it is never touched.
- **No vague answers:** `ATS_STRICT_ANSWERS=true` (default) never sends a filler answer such as "N/A" or "Not specified". A required question with no real answer is left for you; "why do you want to join" boxes still get your short note. Job title and current employer questions are answered from your profile.
- **Manual file:** `exports/manual_apply_<you>.csv` lists every job that needs you, newest first: why (a question, a check, an account), the questions left and the link. It also lists this run's unknown sites. It is rebuilt every run.
- **Saved browser:** the bot keeps its own browser profile in `profiles/<you>/ats_browser` (never committed; `ATS_BROWSER_PROFILE` moves it, `ATS_SAVED_BROWSER=false` starts fresh every run). Security checks you passed and career-site logins are usually remembered between runs. It uses your installed Chrome when there is one, as a plain browser: nothing hides that it is automated or changes its fingerprint. Security checks ("confirm you're human") are always left to you: the window waits while you pass them.
- **Resume:** uploaded from `RESUME_PATH` once the page has finished loading, then checked: the form must show the file (tried up to 3 times). It is checked again just before sending, and a form without your resume is never sent (it waits for you, or is listed as 🙋).
- **Sent only when complete.** A required question your profile can't answer, a captcha or an SMS code is never worked around. Captchas are never solved by the bot or by AI. The window waits for you (`ATS_WAIT_FOR_YOU_SECONDS`, default 180): once you tick an "I'm not a robot" box on a filled form, the bot presses Submit itself. For anything else, you finish it and press Submit. Otherwise the job is listed at the end as 🙋 with its link, and isn't opened again.
- **Jobs that need you come last** (`ATS_HUMAN_LAST=true`): the run doesn't stop at them. Their tabs stay open, filled as far as the bot got, and the automatic jobs carry on. At the end each one is brought to the front with a sound, one at a time, so you finish them back-to-back (close a tab to skip it). A job behind a security check is opened again after you pass it, and the bot carries on by itself. At most `ATS_HUMAN_LAST_MAX` (10) are kept for the end; after that, they wait as before. A job is saved as 🙋 the moment it's left open, so a run you stop early (Ctrl+C, also during a Naukri run) never opens it again; it's in the manual file, and the end step saves what finally happened.
- **A security check gets one try:** each job waits for a "confirm you're human" page once. If it isn't passed in time, or it comes back, the job is left for you (🙋) and the next company opens in a new tab. That company's other jobs, and other jobs on the site that showed the check, are skipped for the rest of the run and tried again next run, so one site's check never holds up the run.
- **Saved for a closer look** (`ATS_SAVE_EVIDENCE=true`): for every job not applied, `exports/ats_debug/<you>/<time>_<company>_<status>/` gets a full-page screenshot, the page (and embedded frames), and `info.json` with the outcome, the questions left and what the page offered (forms, frames, buttons). Your answers aren't written to `info.json`, but the screenshot shows the form as filled, so these folders stay on your computer (`exports/` is never committed). The newest 60 are kept.
- **A closed tab doesn't stop the run:** if a site (or you) closes the bot's tab, the job is tried again in a new tab. Only closing the whole browser window stops the run.
- **Limits:** `ATS_MAX_APPLIES_PER_DAY` (default 15), `ATS_MAX_NEW_ACCOUNTS_PER_DAY` (default 10), `ATS_MAX_PER_COMPANY` (default 2 within 30 days, so one company doesn't get every role from you; the run's summary counts the roles held back as "at the company limit"), `--limit N` per run. `--dry-run` / `DRY_RUN` fills forms without sending and creates or resets no account (on Workday it stops at the sign-in). `ATS_HEADLESS=true` hides the window, but then nobody can finish a captcha.
- **Closed jobs:** saved job lists go stale. A Greenhouse job is checked with the public API before its page opens, and a job the API no longer has is marked 🚫 *closed* without opening it. Other jobs are closed when the page says so or sends you back to the company's job list. Closed jobs are saved and skipped next time. Run Company Intel again (e.g. `--source mnc`) to refresh the lists.
- **Record:** every outcome is saved in `ats_applications` (one per job per profile, so a job is never applied to twice) and exported to `exports/ats_apply_<profile>_<time>.csv`. A job applied to from an apply link is marked `applied` there too.

#### HN "Who is hiring?" (`--source hn`)

Each month's thread has a few hundred company posts written as `Company | Role | Location | …`. Each post is read for:

- **The company, its roles and where they are:** several roles in one post become separate jobs, including roles listed under the first line. Remote, hybrid or onsite comes from the post's first line.
- **Its website:** a link in the company part (`Acme (acme.dev)`), or a link whose host is the company's name (`careers.acme.dev` → `acme.dev`, `getacme.com`). About 6 in 10 posts give one, so fewer names need looking up.
- **Its job board:** a Greenhouse, Lever, Ashby, Workable… link in the post is read through that board's official API during research (`job_board_found_by` = `hn hiring post`).
- **The address it gives for applying:** used first for outreach, like before (posters promise to reply to applicants).

Skipped: job-seeker posts, posts marked filled, role titles posted in place of a company name, and posts not open to you. Without `--city`, a post is open to you when it is placed in a `CI_REGIONS` country or city (`India` covers Bengaluru, Pune, Delhi NCR…), or, when `CI_REGIONS` includes `Remote`, when it is remote and not limited to another region ("REMOTE (US only)" is skipped). With `--city`, a post must be in or near the city, elsewhere in its country, or remote and open to that country. A company that posts every month is read from its newest post only. The run makes 1 + `CI_HN_MONTHS` API requests.

For each company it collects:

| Data | Source |
|---|---|
| Name, description, YC batch/stage, team size, regions, founding date, location | YC open dataset ([yc-oss](https://github.com/yc-oss/api), updated daily) + the site's own schema.org data |
| **Founders** + their **LinkedIn / X / GitHub** | Wikidata (CC0 open data, reliable) · the site's schema.org `founder` data (reliable) · team/about pages (best-effort) |
| **Public emails** (careers@, founders@, hello@…) | Only addresses the company publishes itself: website, schema.org, its job listings. **Nothing is guessed.** Each is tagged role/personal/external with an MX (mail server) check; a domain whose MX record says it takes no mail ("Null MX") fails it. A GitHub org's public address is shown for context but **never emailed**: GitHub's terms forbid using it for unsolicited email |
| Company socials | LinkedIn, X, GitHub, Instagram, YouTube, Facebook, Crunchbase, Wellfound links on the site |
| **Open jobs** (filtered to your roles) | Official public job-board APIs and feeds: Greenhouse, Lever (including its EU boards), Ashby, Workable, Personio, Teamtailor, Pinpoint, Gem, Polymer and SmartRecruiters, plus Workday career sites (robots.txt-checked, your countries only). Without a known board, the schema.org `JobPosting` data on the careers page is used. Only job fields are kept, never the recruiter names some feeds include. Boards are found from the careers page, the `Hiring:` line of the site's `security.txt`, or by trying the company's name (a guessed board is accepted only when its company name matches). Ashby roles hidden from the public board are skipped, hybrid roles are not counted as remote, and pay ranges are kept when the board publishes them |
| **Company profile**: tagline, overview, industries, stage, team size, HQ, founded | Homepage meta/Open Graph tags + schema.org + YC dataset |
| **Products**: names, descriptions, key features | Product/features/platform pages (headings) + schema.org `Product`/`SoftwareApplication` |
| **Pricing**: free tier, trial, open source, usage-based, plan names, price points, "contact sales" | The pricing page |
| Product, pricing, docs and customers page links | Discovered on the site |
| Open-source projects (stars, language) | GitHub public API (the org's most-starred repos) |
| **Recent updates**: the company's latest blog / changelog posts (last 12 months) | The company's own RSS/Atom feed, found the way browsers find it (the feed its homepage advertises, then a few common locations). robots.txt respected. Turn off with `CI_USE_FEEDS=false` |
| **Launches & founders in their own words**: Launch HN / Show HN posts and stories about the company | Hacker News official public search API. A Launch HN post is usually the founders introducing themselves and their product ("Hi HN, we're Priya and Rahul…"). Only posts linking to or naming the company's own domain are kept. Turn off with `CI_USE_HN=false` |
| **AI summary**: one-liner, overview, products + key features, target customers, use cases, business & pricing model, tech keywords, and **how your profile fits** | Your AI chain (Bedrock → Gemini → Grok), told to use **only** the crawled material and leave unknowns empty. Turn off with `--no-ai` |
| Funding / valuation | Funding the company mentions itself ("raised $20M Series A") + market cap from Wikidata (public companies). *There is no free source for private-startup valuations.* |
| **Funding news** | Funding stories from the last 12 months, read once per run and matched to the company by name or domain. Sources: TechCrunch venture, YourStory funding and Crunchbase News; Inc42 and Entrackr news, keeping only headlines about a raise ("raises $5 Mn", "bags ₹40 Cr", "Series A"); and Inc42's weekly **Funding Galore** table, one item per funded company with amount, round and sector (investors are left out). A feed with nothing new for 4 months is named in the log, since its address has probably moved. Shown in the export only: funding is never given to the outreach AI. Turn off with `CI_USE_FUNDING_NEWS=false` |
| **Is it growing?** | Each run saves a dated snapshot of the company's open roles (`company_job_snapshots`, `company_jobs_seen`), so later runs show a trend such as "12 → 18 open roles since 2026-10-01 (7 new)". The data stays in your database. Turn off with `CI_TRACK_JOBS=false` |
| **Is it real?** | DNS: mail provider, services named in SPF (e.g. HubSpot, SendGrid), DMARC policy and verification records (`CI_USE_DNS`). Domain age from the registry's official RDAP lookup (`CI_USE_RDAP`; some country domains such as `.io` and `.de` have none). Optional Tranco top-1M rank (`CI_USE_TRANCO=true`: downloads the ~10 MB list once a day into `cache/` and reads it locally; the list is never republished). For a small startup a missing signal means little: presence is evidence, absence is neutral |
| **News** (optional) | Headlines from the last 3 months that name the company, from [GDELT](https://www.gdeltproject.org/) (free, keyless). About 20 seconds per company, so it is off unless you set `CI_USE_NEWS=true` |
| **Web mentions** (optional) | Press and blog pages from the last 12 months that name the company, from your own [web search](#-web-search-optional-your-own-key) key. Not with Brave, whose terms forbid keeping results |

Polite by design: obeys `robots.txt`, 1 request/second per site, at most 8 pages per site, identifies itself, and works in parallel across companies. Results are saved to MongoDB (`company_profiles`, one document per domain; website lookups are cached in `company_domain_cache`, and misses are retried after 3 days) and exported to `exports/company_intel_*.csv` (opens in Excel; includes `tagline`, `overview`, `products`, `key_features`, `pricing_model`, `plans`, `price_points`, `open_source`, `target_customers`, `use_cases`, `tech_keywords`, `candidate_fit`, `open_roles_trend`, `domain_age_years`, `mail_provider`, `dmarc`, `email_services`, `tranco_rank`, `funding_news`, `news`, `web_mentions`) + `.json` (full detail).

```shell
python main.py --company-intel --profile myname                          # 25 hiring YC infra/DevOps startups (remote/India)
python main.py --company-intel --profile myname --source wellfound      # startups from your scraped Wellfound jobs
python main.py --company-intel --profile myname --source boards         # companies hiring on Himalayas, WWR, Remotive…
python main.py --company-intel --profile myname --source boards --sources himalayas,weworkremotely
python main.py --company-intel --profile myname --source hn             # companies in HN "Who is hiring?" open to you
python main.py --company-intel --profile myname --source hn --city Bengaluru
python main.py --company-intel --profile myname --source remoteintech   # remote-friendly companies (Remote In Tech)
python main.py --company-intel --profile myname --source oss --keywords kubernetes   # open-source companies
python main.py --company-intel --profile myname --source techstars      # Techstars portfolio companies
python main.py --company-intel --profile myname --source trends         # companies behind trending news (after --tech-trends)
python main.py --company-intel --profile myname --source mnc --limit 100  # large companies hiring in India
python main.py --company-intel --profile myname --source all --limit 100  # everything, merged per company
python main.py --company-intel --profile myname --limit 100              # more companies
python main.py --company-intel --profile myname --keywords devops,kubernetes,observability --regions Remote,India
python main.py --company-intel --profile myname --all-companies          # include YC companies not currently hiring
python main.py --company-intel --domain posthog.com --domain supabase.com  # specific companies
python main.py --company-intel --domains-file companies.txt                # your own list (one domain per line)
python main.py --company-intel --profile myname --refresh                # re-research ones done in the last 14 days
python main.py --company-intel --profile myname --no-ai                  # skip the AI company & product summary
python main.py --company-intel --status                                    # stored counts
python main.py --company-intel --export-only                               # export everything stored
```

Settings (optional, in your profile env): `CI_SOURCE` (yc/wellfound/boards/hn/remoteintech/oss/techstars/vc/wikidata/mnc/all), `CI_MNC_FILE`, `CI_JOB_COUNTRIES`, `CI_BOARDS`, `CI_HN_MONTHS` (1–6, default 2), `CI_BOARD_SEARCH_KEYWORDS` (default: `RR_SEARCH_KEYWORDS`), `CI_BOARD_CATEGORIES` (default: `RR_BOARD_CATEGORIES`), `CI_COMPANY_KEYWORDS` (default: none, so any startup), `CI_REGIONS`, `CI_LIMIT`, `CI_JOB_KEYWORDS`, `CI_MAX_TEAM_SIZE`, `CI_WORKERS`, `CI_MAX_PAGES_PER_SITE`, `CI_REFRESH_DAYS`, `CI_USE_WIKIDATA`, `CI_USE_GITHUB`, `CI_USE_FEEDS`, `CI_USE_HN`, `CI_USE_DNS`, `CI_USE_RDAP`, `CI_USE_FUNDING_NEWS`, `CI_TRACK_JOBS`, `CI_AI_SUMMARY` (default `true`), `CI_USE_NEWS`, `CI_USE_TRANCO` (default `false`), the [web search](#-web-search-optional-your-own-key) settings, and `GITHUB_TOKEN`. **Set a `GITHUB_TOKEN`** (a free personal access token with no scopes is enough): without it GitHub allows only 60 requests per hour, and with 2 per company (org + repos) the open-source/email lookups stop after ~30 companies.

## 🎯 Fit score (why this company ranks here)

Each researched company gets a **0-100 fit score** (`strong` 65+, `good` 30+, else `weak`) and plain-words reasons, e.g. *3 open roles match your titles (SRE, DevOps); uses your skills: kubernetes, terraform; based in Bengaluru (yc)*. It uses only what research already found plus your profile (`YOUR_ROLE`, `YOUR_SKILLS`, `CI_COMPANY_KEYWORDS`, your city): no AI and no extra requests.

| Signal | Up to |
|---|---|
| Open roles matching your titles | 35 |
| Your skills in what they build or hire for | 30 |
| In your city (with `--city`) | 15 |
| Public email / founders named | 10 |
| Your company keywords | 10 |
| Hiring more than before, team size you can reach | 5 + 5 |

Exports and `--outreach` put the best fit first. `--min-fit 40` leaves weaker companies out of the export (they stay in the database). List your real skills in `YOUR_SKILLS`: the score can only match what you tell it.
## 🚀 First run

```bash
python main.py --company-intel --setup                       # what works, what is missing, how to fix it
python main.py --company-intel --limit 5 --no-ai             # a small first run
```

No MongoDB? Research, export and `--city` still work: results are kept in one local file (`CI_STORAGE=local` forces it, `CI_STORAGE=mongo` requires MongoDB). Emailing (`--outreach`) and follow-ups need MongoDB, because its record of who you already emailed must be reliable.

## 📍 Startups in one city (`--city`)

```bash
python main.py --company-intel --profile you --city Bengaluru --source all
python main.py --company-intel --profile you --city Pune --city-mode jobs --include-remote
python main.py --company-intel --profile you --city Berlin --source wikidata
```

- **Built-in cities (~65):** Indian metros (Bengaluru, Delhi NCR, Mumbai, Pune, Hyderabad, Chennai…), the US (Bay Area, New York, Seattle, Austin, Boston, LA…), UK and Europe (London, Berlin, Paris, Amsterdam, Dublin…), and Singapore, Toronto, Dubai, Sydney and more. Anything else works through GeoNames.
- **One city per run.** Aliases and areas are understood: *Bangalore*, *BLR*, *Whitefield*, *Electronic City* are Bengaluru; Gurugram and Noida belong to *Delhi NCR*; Thane to *Mumbai*. Any other city comes from [GeoNames](https://www.geonames.org) (CC BY 4.0, cities over 15,000 people, plus India's PIN codes), downloaded once a month into `cache/`. `Hosur` is not Bengaluru and `Hyderabad, Pakistan` is not Hyderabad.
- **`--city-mode`:** `any` (default) = based there or hiring there (companies the sources already place in another city are skipped; use `jobs` to keep them), `hq` = based there, `jobs` = your roles are open there. `--include-remote` also counts remote roles open to your country.
- **Sources:** YC offices (the city replaces `CI_REGIONS`), `--source vc` (portfolio job boards on Getro: each company's city and website; at most `CI_VC_PAGES_PER_RUN` new pages per run, 1 page per second per board, cached 30 days) and `--source wikidata` (companies whose headquarters is the city). `--source all` adds both when a city is set.
- **Decision with evidence:** after research each company gets `city_match` = `yes` / `likely` (only the state is known) / `no`, with the reason in `city_evidence` (e.g. *based in Bengaluru (yc); 2 open roles in Bengaluru*). Only yes/likely are exported; the rest are saved in the database. `--outreach --city …` only drafts for those companies.
- **Set it per person:** `CI_CITY` in `profiles/<name>/profile.env` (a named profile never reads it from the shared `.env`).
- **Politeness:** robots.txt is obeyed (server error or unreachable = no crawling, 401/403/429 = the site is left alone for the run, `Crawl-delay` honoured). Consider-based boards (Peak XV, Lightspeed) can't be read without a browser session, so they are not used.

## 🔔 Follow-ups (no reply yet)

```bash
python main.py --company-intel --profile you --followups                 # who hasn't replied after 7 days
python main.py --company-intel --profile you --followups --followup-days 10
python main.py --company-intel --profile you --mark-replied acme.com     # they answered: stop reminding
python main.py --company-intel --profile you --followed-up acme.com      # you nudged them: restart the wait
python main.py --company-intel --profile you --stop-followup acme.com    # never remind me about this one
python main.py --company-intel --profile you --snooze acme.com --followup-days 14
```

`--followups` only lists and exports a CSV (with a short note you can paste on the original thread); it never sends or calls AI. At most 2 follow-ups per company, and anyone on your do-not-contact list is left out.

## 🔎 Web search (optional, your own key)

Company Intel works without any search key. With one, it can find more company websites and show recent press. Nothing is searched until you add a key to your `.env`.

| Provider | Key in `.env` | Free tier (December 2026) | Notes |
|---|---|---|---|
| [Exa](https://exa.ai/pricing) | `EXA_API_KEY` | $10 credit a month, no card | Has a "company" search, so it is tried first |
| [Tavily](https://docs.tavily.com/documentation/api-credits) | `TAVILY_API_KEY` | 1,000 credits a month, no card | Its [terms](https://www.tavily.com/terms) let it train on your queries (company names only, see below) |
| [Brave](https://api-dashboard.search.brave.com/documentation/pricing) | `BRAVE_SEARCH_API_KEY` | $5 credit a month, card required | Used **only to find websites**: its [terms](https://api-dashboard.search.brave.com/terms-of-service) forbid keeping search results, so no mentions are saved |
| [Serper](https://serper.dev/) | `SERPER_API_KEY` | 2,500 searches at signup | Resells Google results, so it is used **only** when you set `CI_SEARCH_PROVIDER=serper` |

With `CI_SEARCH_PROVIDER=auto` (the default), the first key found is used, in the order Exa, Tavily, Brave. Name a provider to pick it, or set `off` to switch search off while keeping your keys.

What each search is used for:
1. **Finding a website** when a board or list gives only a company name. Search comes after apply links and Wikidata, and before Clearbit. The homepage is still crawled and must name the company, and only that confirmed domain is cached.
2. **Web mentions:** pages from the last 12 months that name the company, on other sites (not its own site, LinkedIn, Crunchbase or other directories). They go in the export (`web_mentions`) and are never given to the outreach AI. Turn off with `CI_SEARCH_MENTIONS=false`.

Rules:
- **Only company names are searched**, never a person's name, an email address or your profile.
- **A fixed budget:** at most `CI_SEARCH_MAX_PER_RUN` searches per run (default 50), so a run can't use up your credits. The run log says how many were used.
- **Keys stay private:** each key is sent only to its own provider and is never logged or saved. Keep them in `.env`, which git ignores.

```dotenv
EXA_API_KEY=your-key            # or TAVILY_API_KEY / BRAVE_SEARCH_API_KEY / SERPER_API_KEY
CI_SEARCH_PROVIDER=auto         # auto | exa | tavily | brave | serper | off
CI_SEARCH_MAX_PER_RUN=50
CI_SEARCH_MENTIONS=true
```

## ✉️ AI outreach to founders & companies (`--outreach`)
Drafts emails to the companies you've researched: **one personalised email per company, never repeated**, written by your AI chain from the company's products, vision, recent updates and founders **and** your profile (role, experience, skills, `YOUR_PROJECTS`).

**Nothing is ever sent without your review.** It works in three steps:
1. **`--outreach`** drafts and saves (nothing is sent, with or without `--dry-run`).
2. **`--outreach --review`** shows each draft in full: **a**pprove, **e**dit (opens in your text editor: Notepad on Windows, `$EDITOR` elsewhere; the edited text is re-checked), **r**eject (not drafted again unless `--redraft`), **s**kip, or **q**uit.
3. **`--outreach --send`** sends **only** approved drafts.

A draft changed after approval, approved more than 14 days ago, or no longer passing the safety checks goes back to the review queue instead of being sent. Drafting skips companies that are waiting for review, approved or rejected, so each run drafts new ones. Your other profile (e.g. `myname_fullstack`) never overwrites a draft that is waiting for your review. If `EDITOR` is VS Code, Cursor or Sublime, it is told to wait for you to close the file. Drafts imported from `--assisted-batch` need review too.

```shell
python main.py --company-intel --profile myname --outreach --limit 5             # 1. AI drafts (nothing is sent)
python main.py --company-intel --profile myname --outreach --review             # 2. approve / edit / reject each draft
python main.py --company-intel --profile myname --outreach --redraft            # rewrite drafts (incl. rejected ones)
```

| Stage | What happens |
|---|---|
| **Pick the recipient** | An address the company **gave in a job listing** or in **its own post in this month's Hacker News "Who is hiring?" thread** comes first: it invites applications. Then a **founder's own address** (e.g. `priya@`, `priya.sharma@`, `psharma@`, matched to a known founder) gets a personal "Hi Priya" email. Otherwise `founders@`/`ceo@`, then the company's hiring inbox (`careers@`, `jobs@`, `hiring@`…), then `hello@`/`team@`/`contact@`. **Never**: support, sales, press, security, legal, billing, noreply, a personal address that isn't a known founder, an address seen only on GitHub, or anything on your [do-not-contact list](#-do-not-contact-list). Only the company's own domain, and only addresses that pass the MX check. |
| **No duplicates** | One email per company, ever (`company_outreach` collection). A company is skipped if **any** of its addresses was already emailed by any platform or profile. Before sending, each company is **atomically claimed** in MongoDB, so two runs in parallel (e.g. both profiles) can't email the same company. Bounced addresses and recently failed drafts aren't retried, and the mailer's global guard blocks repeats as a last line of defence. |
| **What the AI is given** | The company's research: what they build (AI summary, or the researched description), vision, products and features, customers, tech, open-source projects, YC batch and stage, founded year, location and space, and the **founders' names and roles** (only from reliable sources, plus the founder being emailed). Your profile: role, experience, skills, highlights, `YOUR_PROJECTS` and how you work with AI (`YOUR_AI_WORKFLOW`). No founder biographies are stored, so none are invented. |
| **AI draft** | 80–150 words in 4 short paragraphs of one or two sentences, sincere and first-person, from someone who wants to join:<br>(1) a specific observation about their product or vision; for a founder, connected to what they set out to build.<br>(2) Your matching skills and projects, plus the open role if it fits your role (no internships or mismatches), and how you use AI tools to work faster and better.<br>(3) **One concrete, modest idea** of how you could help make something better (reliability, delivery speed, automation, developer experience), offered, never as criticism.<br>(4) That you want to contribute, learn and grow with their team, a low-pressure ask, and resume attached.<br>Founder emails ask for a 15-minute chat; company emails ask about a role. The AI may only use facts from the research (never company facts from its own memory), writes in its own words, and never mentions funding or company numbers. |
| **Safety gates** | Website text, in both the AI summary and the outreach draft, is fenced off as untrusted data and the AI is told to ignore instructions inside it; known injection phrases are removed first. Drafts are rejected for placeholders, links, emails or phone numbers, AI self-talk, exclamation marks, spam words, a subject that pretends to be a reply or forward (`Re:`, `Fwd:`), a body outside 60–220 words, a missing company name or a wrong greeting. The AI gets **one** corrective redraft; otherwise the company is **skipped, never sent a template**. Funding numbers are never given to the AI. Every email ends with **where the address was found** ("I found this address on your careers page.", with no link) and an opt-out line. Greeting names for a `founders@` inbox come only from reliable sources (Wikidata or the site's own data). Saved dry-run drafts are reused **only by the same profile**, for at most 14 days, and are re-checked before sending. |
| **Sending** (`--send`, approved drafts only) | Just before sending, an address found on a web page is looked up on that page again: if the company has removed it, the email is not sent. Then one at a time, with a **random 35–60 s gap** (never below 30 s), through the shared mailer (SMTP login check, header-injection guard, resume attached, signature). Stops at the daily cap shared by all platforms (`MAX_EMAILS_PER_DAY`). Every draft and send is recorded, so a stopped run resumes where it left off. |

Fill **`YOUR_PROJECTS`** in your profile for much more specific emails, e.g. `K8s autoscaler: cut EKS cost 30% with Karpenter; CI/CD revamp: GitHub Actions + ArgoCD, deploys 10x faster`. Without it, drafts rely on your skills and `YOUR_VALUE_PROPOSITION`. `YOUR_AI_WORKFLOW` describes how you use AI at work (default: coding assistants, LLM APIs and agents to research, build, automate and debug faster, with careful review); set it to `none` to leave it out. Most companies only have a short researched description; re-run research with `--refresh` (with a working AI provider) to give them full AI summaries and richer emails. Settings: `CI_OUTREACH_MAX_PER_RUN`, `CI_OUTREACH_DELAY_MIN/MAX`, `CI_OUTREACH_AI_CONCURRENCY`, `CI_OUTREACH_TARGET` (auto/founder/company), `CI_OUTREACH_REQUIRE_RELEVANT_JOB`, `CI_OUTREACH_RECONTACT_DAYS`.

### ⛔ Do-not-contact list

When someone replies "please don't email me again", add them; every platform's mailer (LinkedIn, Naukri, Wellfound, Remote Radar, Company Intel) then refuses that address for good. A domain blocks every address at that company, subdomains included.

```shell
job-applier --profile myname --do-not-contact jane@acme.com      # one person
job-applier --profile myname --do-not-contact acme.com           # the whole company
job-applier --profile myname --do-not-contact-list               # show the list
job-applier --profile myname --allow-contact acme.com            # remove an entry
```

The list is kept in the profile's database (`do_not_contact` collection), next to its send history.

> Use the contacts responsibly: personalised, relevant outreach only. Respect each site's terms and data-protection laws (GDPR/DPDP). Outreach sends one email per company and says where the address was found, with an opt-out line; honour replies asking you to stop by adding them to the do-not-contact list.
