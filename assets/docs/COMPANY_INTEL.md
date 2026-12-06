[⬅ Back to README](../../README.md) · [All guides](README.md)

# Company Intel (`--company-intel`)

Researches startups for outreach. **Where companies come from** (`--source`):

| `--source` | Companies | Notes |
|---|---|---|
| `yc` (default) | Hiring YC startups matching your field | YC open dataset (yc-oss) |
| `wellfound` | Startups from the jobs your **Wellfound automator already scraped** (~730 companies) | No extra Wellfound requests. Adds team size, pay, pitch and Wellfound link |
| `boards` | Companies hiring on **Himalayas, WeWorkRemotely, Remotive, Jobicy, RemoteOK, Working Nomads, Arbeitnow, HN "Who is hiring"** | Live via Remote Radar's fetchers. `--sources himalayas,weworkremotely` picks boards |
| `all` | All of the above, **merged**: one profile per company with every source and job | |
| `--domain` / `--domains-file` | Exactly the companies you name | |

For `wellfound` / `boards`, only companies with at least one job matching **your** roles are kept, ranked by number of matching openings. Boards list company *names*, so the website is found automatically:
1. an apply link on the company's own site
2. Clearbit's public company autocomplete
3. Wikidata

Every candidate is **verified** (the homepage must mention the company by name) and cached. Companies whose website can't be found still appear in the export with their listed jobs.

For each company it collects:

| Data | Source |
|---|---|
| Name, description, YC batch/stage, team size, regions, founding date, location | YC open dataset ([yc-oss](https://github.com/yc-oss/api), updated daily) + the site's own schema.org data |
| **Founders** + their **LinkedIn / X / GitHub** | Wikidata (CC0 open data, reliable) · the site's schema.org `founder` data (reliable) · team/about pages (best-effort) |
| **Public emails** (careers@, founders@, hello@…) | Only addresses the company publishes itself: website, schema.org, GitHub org. **Nothing is guessed.** Each is tagged role/personal/external with an MX (mail server) check |
| Company socials | LinkedIn, X, GitHub, Instagram, YouTube, Facebook, Crunchbase, Wellfound links on the site |
| **Open jobs** (filtered to your roles) | Official public job-board APIs: Greenhouse, Lever, Ashby (found from the careers page, or by trying the company's name) |
| **Company profile**: tagline, overview, industries, stage, team size, HQ, founded | Homepage meta/Open Graph tags + schema.org + YC dataset |
| **Products**: names, descriptions, key features | Product/features/platform pages (headings) + schema.org `Product`/`SoftwareApplication` |
| **Pricing**: free tier, trial, open source, usage-based, plan names, price points, "contact sales" | The pricing page |
| Product, pricing, docs and customers page links | Discovered on the site |
| Open-source projects (stars, language) | GitHub public API (the org's most-starred repos) |
| **Recent updates**: the company's latest blog / changelog posts (last 12 months) | The company's own RSS/Atom feed, found the way browsers find it (the feed its homepage advertises, then a few common locations). robots.txt respected. Turn off with `CI_USE_FEEDS=false` |
| **Launches & founders in their own words**: Launch HN / Show HN posts and stories about the company | Hacker News official public search API. A Launch HN post is usually the founders introducing themselves and their product ("Hi HN, we're Priya and Rahul…"). Only posts linking to or naming the company's own domain are kept. Turn off with `CI_USE_HN=false` |
| **AI summary**: one-liner, overview, products + key features, target customers, use cases, business & pricing model, tech keywords, and **how your profile fits** | Your AI chain (Bedrock → Gemini → Grok), told to use **only** the crawled material and leave unknowns empty. Turn off with `--no-ai` |
| Funding / valuation | Funding the company mentions itself ("raised $20M Series A") + market cap from Wikidata (public companies). *There is no free source for private-startup valuations.* |

Polite by design: obeys `robots.txt`, 1 request/second per site, at most 8 pages per site, identifies itself, and works in parallel across companies. Results are saved to MongoDB (`company_profiles`, one document per domain; website lookups are cached in `company_domain_cache`, and misses are retried after 3 days) and exported to `exports/company_intel_*.csv` (opens in Excel; includes `tagline`, `overview`, `products`, `key_features`, `pricing_model`, `plans`, `price_points`, `open_source`, `target_customers`, `use_cases`, `tech_keywords`, `candidate_fit`) + `.json` (full detail).

```powershell
python main.py --company-intel --profile sidharth                          # 25 hiring YC infra/DevOps startups (remote/India)
python main.py --company-intel --profile sidharth --source wellfound      # startups from your scraped Wellfound jobs
python main.py --company-intel --profile sidharth --source boards         # companies hiring on Himalayas, WWR, Remotive…
python main.py --company-intel --profile sidharth --source boards --sources himalayas,weworkremotely
python main.py --company-intel --profile sidharth --source all --limit 100  # everything, merged per company
python main.py --company-intel --profile sidharth --limit 100              # more companies
python main.py --company-intel --profile sidharth --keywords devops,kubernetes,observability --regions Remote,India
python main.py --company-intel --profile sidharth --all-companies          # include YC companies not currently hiring
python main.py --company-intel --domain posthog.com --domain supabase.com  # specific companies
python main.py --company-intel --domains-file companies.txt                # your own list (one domain per line)
python main.py --company-intel --profile sidharth --refresh                # re-research ones done in the last 14 days
python main.py --company-intel --profile sidharth --no-ai                  # skip the AI company & product summary
python main.py --company-intel --status                                    # stored counts
python main.py --company-intel --export-only                               # export everything stored
```

Settings (optional, in your profile env): `CI_SOURCE` (yc/wellfound/boards/all), `CI_BOARDS`, `CI_BOARD_SEARCH_KEYWORDS` (default: `RR_SEARCH_KEYWORDS`), `CI_BOARD_CATEGORIES` (default: `RR_BOARD_CATEGORIES`), `CI_COMPANY_KEYWORDS` (default: none, so any startup), `CI_REGIONS`, `CI_LIMIT`, `CI_JOB_KEYWORDS`, `CI_MAX_TEAM_SIZE`, `CI_WORKERS`, `CI_MAX_PAGES_PER_SITE`, `CI_REFRESH_DAYS`, `CI_USE_WIKIDATA`, `CI_USE_GITHUB`, `CI_USE_FEEDS`, `CI_USE_HN`, `CI_AI_SUMMARY` (default `true`), and `GITHUB_TOKEN`. **Set a `GITHUB_TOKEN`** (a free personal access token with no scopes is enough): without it GitHub allows only 60 requests per hour, and with 2 per company (org + repos) the open-source/email lookups stop after ~30 companies.

## ✉️ AI outreach to founders & companies (`--outreach`)
Drafts emails to the companies you've researched: **one personalised email per company, never repeated**, written by your AI chain from the company's products, vision, recent updates and founders **and** your profile (role, experience, skills, `YOUR_PROJECTS`).

**Nothing is ever sent without your review.** It works in three steps:
1. **`--outreach`** drafts and saves (nothing is sent, with or without `--dry-run`).
2. **`--outreach --review`** shows each draft in full: **a**pprove, **e**dit (opens in your text editor: Notepad on Windows, `$EDITOR` elsewhere; the edited text is re-checked), **r**eject (not drafted again unless `--redraft`), **s**kip, or **q**uit.
3. **`--outreach --send`** sends **only** approved drafts.

A draft changed after approval, approved more than 14 days ago, or no longer passing the safety checks goes back to the review queue instead of being sent. Drafting skips companies that are waiting for review, approved or rejected, so each run drafts new ones. Your other profile (e.g. `sidharth_fullstack`) never overwrites a draft that is waiting for your review. If `EDITOR` is VS Code, Cursor or Sublime, it is told to wait for you to close the file. Drafts imported from `--assisted-batch` need review too.

```powershell
python main.py --company-intel --profile sidharth --outreach --limit 5             # 1. AI drafts (nothing is sent)
python main.py --company-intel --profile sidharth --outreach --review             # 2. approve / edit / reject each draft
python main.py --company-intel --profile sidharth --outreach --redraft            # rewrite drafts (incl. rejected ones)
```

| Stage | What happens |
|---|---|
| **Pick the recipient** | A **founder's own address** (e.g. `priya@`, `priya.sharma@`, `psharma@`, matched to a known founder) gets a personal "Hi Priya" email. Otherwise the company's hiring inbox (`careers@`, `jobs@`, `hiring@`…), then `founders@`/`ceo@`, then `hello@`/`team@`/`contact@`. **Never**: support, sales, press, security, legal, billing, noreply, or a personal address that isn't a known founder. Only the company's own domain, and only addresses that pass the MX check. |
| **No duplicates** | One email per company, ever (`company_outreach` collection). A company is skipped if **any** of its addresses was already emailed by any platform or profile. Before sending, each company is **atomically claimed** in MongoDB, so two runs in parallel (e.g. both profiles) can't email the same company. Bounced addresses and recently failed drafts aren't retried, and the mailer's global guard blocks repeats as a last line of defence. |
| **What the AI is given** | The company's research: what they build (AI summary, or the researched description), vision, products and features, customers, tech, open-source projects, YC batch and stage, founded year, location and space, and the **founders' names and roles** (only from reliable sources, plus the founder being emailed). Your profile: role, experience, skills, highlights, `YOUR_PROJECTS` and how you work with AI (`YOUR_AI_WORKFLOW`). No founder biographies are stored, so none are invented. |
| **AI draft** | 140–200 words in 4 short paragraphs, sincere and first-person, from someone who wants to join:<br>(1) a specific observation about their product or vision; for a founder, connected to what they set out to build.<br>(2) Your matching skills and projects, plus the open role if it fits your role (no internships or mismatches), and how you use AI tools to work faster and better.<br>(3) **One concrete, modest idea** of how you could help make something better (reliability, delivery speed, automation, developer experience), offered, never as criticism.<br>(4) That you want to contribute, learn and grow with their team, a low-pressure ask, and resume attached.<br>Founder emails ask for a 15-minute chat; company emails ask about a role. The AI may only use facts from the research (never company facts from its own memory), writes in its own words, and never mentions funding or company numbers. |
| **Safety gates** | Website text, in both the AI summary and the outreach draft, is fenced off as untrusted data and the AI is told to ignore instructions inside it; known injection phrases are removed first. Drafts are rejected for placeholders, links, emails or phone numbers, AI self-talk, exclamation marks, spam words, a missing company name or a wrong greeting. The AI gets **one** corrective redraft; otherwise the company is **skipped, never sent a template**. Funding numbers are never given to the AI. An opt-out line is always added. Greeting names for a `founders@` inbox come only from reliable sources (Wikidata or the site's own data). Saved dry-run drafts are reused **only by the same profile**, for at most 14 days, and are re-checked before sending. |
| **Sending** (`--send`, approved drafts only) | One at a time, with a **random 35–60 s gap** (never below 30 s), through the shared mailer (SMTP login check, header-injection guard, resume attached, signature). Stops at the daily cap shared by all platforms (`MAX_EMAILS_PER_DAY`). Every draft and send is recorded, so a stopped run resumes where it left off. |

Fill **`YOUR_PROJECTS`** in your profile for much more specific emails, e.g. `K8s autoscaler: cut EKS cost 30% with Karpenter; CI/CD revamp: GitHub Actions + ArgoCD, deploys 10x faster`. Without it, drafts rely on your skills and `YOUR_VALUE_PROPOSITION`. `YOUR_AI_WORKFLOW` describes how you use AI at work (default: coding assistants, LLM APIs and agents to research, build, automate and debug faster, with careful review); set it to `none` to leave it out. Most companies only have a short researched description; re-run research with `--refresh` (with a working AI provider) to give them full AI summaries and richer emails. Settings: `CI_OUTREACH_MAX_PER_RUN`, `CI_OUTREACH_DELAY_MIN/MAX`, `CI_OUTREACH_AI_CONCURRENCY`, `CI_OUTREACH_TARGET` (auto/founder/company), `CI_OUTREACH_REQUIRE_RELEVANT_JOB`, `CI_OUTREACH_RECONTACT_DAYS`.

> Use the contacts responsibly: personalised, relevant outreach only. Respect each site's terms and data-protection laws (GDPR/DPDP). Outreach sends one email per company and includes an opt-out line; honour replies asking you to stop.
