[⬅ Back to README](../../README.md) · [All guides](README.md)

# Wellfound Automator (`personal/wellfound/main.py`)

You can also run it from the root: `python main.py --wellfound ...` (or `python main.py --apply-only ...`) passes the Wellfound flags through.

## Full Scrape & Apply Pipeline
Scrapes fresh listings, saves to MongoDB, applies to matches, and cold-emails recruiters:
```shell
python main.py --wellfound --profile devops
```

## Login (checked at the start of every run that applies)
A run that applies makes sure it is logged in to Wellfound **before** it scrapes or applies:
1. **Saved session:** the profile's cookies (`session/wellfound/wf_cookies_<profile>.json`) are checked on a Wellfound page. Logged in → the run goes on, and the cookies are saved again so they stay fresh.
2. **Your saved login details:** if the session is missing or expired, it logs in with `WELLFOUND_EMAIL` and `WELLFOUND_PASSWORD` from your `profile.env` (the root `.env` for the default person).
3. **You, in a visible window:** if that doesn't finish (a captcha, an email code, a wrong password, Google sign-in), a browser window opens on the login page with your details filled in, and a red banner says to log in there. Finish the login in that window. The run notices by itself and goes on, for up to 5 minutes. The session is saved, so the next runs start logged in.
4. **Otherwise the run stops** before scraping or applying, with what to do. This happens when the wait runs out, when you close the window, or when nobody can log in (`NON_INTERACTIVE=true`: Docker, cron). In those cases, log in on your PC first: `python scripts/wellfound_login.py --profile devops`.

A captcha is never solved or skipped for you: you solve it in the window. Each profile uses only its own saved session, never another person's. `--scrape-only` runs and `WF_AUTO_APPLY=false` runs don't need a login (role pages are public): they use your session or your saved details when they can, and otherwise go on logged out without waiting.

## Newest jobs first (default)
Applying goes newest first: the jobs posted most recently are applied to before older ones, so your per-run limit (`WF_MAX_APPLIES_PER_DAY` or `--limit`) goes to the freshest jobs. This also applies to saved jobs in `--apply-only` runs, and `--status` lists the next jobs in that order.

- Wellfound's role pages have no "newest first" option, so the scraper reads the same pages as before: the first 3 of each role page. A new job further down a role page is not seen. Each listing's go-live time (`liveStartAt` in Wellfound's page data) is saved with the job as `posted_at`.
- A job without a go-live time counts as posted when it was saved, since it can't be newer than that. Jobs saved before this change get their real date the next time a scrape sees them.
- The log shows each job's age: `[Apply] [1/20] DevOps Engineer @ Acme · posted 2 days ago`. After scraping it says how many listings had a date; if none did, it warns that Wellfound changed its page data.
- `WF_SORT=relevance` switches back to the old order: the order jobs were saved in, oldest first.

**Only the latest jobs are scraped (`WF_MAX_JOB_AGE_DAYS`, default 7).** Runs are shorter and see only fresh jobs:
- **Old listings:** a listing posted more than `WF_MAX_JOB_AGE_DAYS` days ago is dropped while scraping. Saved jobs that old aren't applied to either (`posted more than 7 days ago (WF_MAX_JOB_AGE_DAYS=7)`). A listing without a date is kept while scraping. A saved job without a date counts from when it was saved, so the backlog and `--apply-only` runs skip jobs saved more than `WF_MAX_JOB_AGE_DAYS` days ago (`saved more than 7 days ago (…)`).
- **Already saved:** jobs your profile saved on earlier runs are skipped. A job Wellfound re-posts with a newer date counts as new again.
- **Stopping early:** role pages can't be sorted by date, so the scraper stops a role's feed at a page with nothing new and recent. A page of old jobs stops it at once; a page of already-saved jobs gets one more page first. The log ends with what was skipped: `🆕 Latest only: 31 listings older than 7 days and 12 already saved were skipped; 9 feeds stopped early`.
- **Empty remote feed:** with a worldwide location, the extra remote page (`/role/l/remote/<role>`) is dropped for the rest of the run once it has come back empty twice. The worldwide feed already lists remote jobs.
- `WF_MAX_JOB_AGE_DAYS=0` allows any age. `--wellfound --rescrape` reads every page again, saved jobs included.

**Only the newest jobs, this run (`--latest [DAYS]`):**
```shell
python main.py --wellfound --profile devops --latest                # jobs posted in the last 24 hours
python main.py --wellfound --profile devops --latest 2              # the last 2 days (48 hours); any number 1-30
python main.py --wellfound --profile devops --latest 3 --apply-only # saved jobs posted in the last 3 days
python main.py --wellfound --profile devops --latest --status       # what would be applied to, with that window
```
- **One run's window instead of `WF_MAX_JOB_AGE_DAYS`** (which isn't changed): listings are dropped while scraping when their posting time (Wellfound's `liveStartAt`) is older than the window, to the hour, and a role's feed stops at a page of older jobs.
- **Applying:** only jobs posted inside the window, newest first (`posted more than 24 hours ago (--latest)` for the others). Like a normal run, a full `--latest` run applies to the new jobs it just found; window jobs an earlier run saved are applied to with `--latest --apply-only`. A job without a posting date counts from when it was saved, as above.
- Works with `--apply-only`, `--limit`, `--dry-run` and `--status`.

## Only your roles are scraped and applied to
Nothing about any field is built in. Each profile answers a few questions in its `profile.env`; unanswered ones use the defaults below.

| Question | Setting | Default |
|---|---|---|
| Which job titles can you do? | `WF_TITLE_KEYWORDS` | words from `WELLFOUND_ROLE_SLUGS` (`devops-engineer` → "devops") |
| Also apply to **any** software/tech job? | `WF_ANY_TECH_JOB` | `no` |
| Co-founder / founding-team posts? | `WF_COFOUNDER_JOBS` | `no` |
| Equity-only or unpaid posts (no salary)? | `WF_EQUITY_ONLY_JOBS` | `no` |
| Volunteer posts? | `WF_VOLUNTEER_JOBS` | `no` |
| Internships (incl. trainee / apprentice)? | `WF_INTERNSHIPS` | `no` |
| Contract / freelance jobs? | `WF_CONTRACT_JOBS` | `yes` |
| Never apply to titles with these words | `EXCLUDE_TITLE_KEYWORDS` / `WF_EXCLUDE_TITLE_KEYWORDS` | your list |
| Most years a job may ask for | `MAX_TARGET_EXPERIENCE` | 3 |

Examples:
- **DevOps engineer:** `WF_TITLE_KEYWORDS=devops,sre,site reliability,cloud engineer,infrastructure engineer,platform engineer,software engineer` and `WF_ANY_TECH_JOB=no`. Cloud, DevOps, SRE, infra and software-engineer jobs only.
- **Software developer:** `WF_ANY_TECH_JOB=yes`. Every software/tech title counts: engineer, developer, programmer, architect, SRE, DevOps. Hardware, mechanical/electrical and sales-engineering titles ("Mechanical Engineer", "Sales Engineer", "Engineer II, Thermal Design") stay out. Add more such words with `WF_TECH_EXCEPT`. A title you list yourself in `WF_TITLE_KEYWORDS` always counts.

**Saved while scraping (broad):** a job is saved when it's one of your roles, judged by its **title** (words in the description don't count):
1. The title contains one of your `WF_TITLE_KEYWORDS` as whole words, or it's a tech title and `WF_ANY_TECH_JOB=yes`.
2. The title is for a **role you search for**. The role is read from the title's main part, ignoring what follows a comma, dash or bracket ("Implementation Engineer, Customer Support" → engineer; "Software Engineer – AI Agents" → engineer). Your roles are the role words your own search terms end on: `WF_TITLE_KEYWORDS`, role pages, `YOUR_ROLE` and `TARGET_ROLE_KEYWORDS`.
   - DevOps profile (`devops-engineer`, `site-reliability-engineer`…): engineer → "DevOps Recruiter" and "Cloud Infrastructure Evangelist" are skipped.
   - Customer-success / analyst profile (`customer success manager`, `support specialist`, `business analyst`): manager, specialist, analyst → "Implementation Engineer, Customer Support" and "Security Operations Engineer" are skipped.
   - A recruiter whose search is `technical recruiter` gets "DevOps Recruiter". The same title is judged only by whose search it is.
   - A title that names no role word ("DevOps", "SRE") is judged by step 1 alone. If your search names no role at all, this step is skipped.

**Applied to (strict):** a saved job is applied to only when it also fits all your answers:
1. **Kind of post:** co-founder, equity-only/unpaid, volunteer, internship or contract, each allowed only if you answered yes. The kind comes from Wellfound's own job type (`cofounder`, `internship`, `contract`), the title ("Equity Only", "Volunteer", "Intern"), the pay (only an equity % and no salary = equity-only) and clear description phrases ("equity-only role", "unpaid internship", "no salary").
2. **No excluded word:** your own exclusions, plus seniority words (senior/staff/lead/principal/head/director/manager/architect) when you target ≤3 years. "Junior"/"Associate" overrides seniority. Words that are part of **your own** titles are never excluded, so a Customer Success profile can target "Customer Success Manager".
3. Minimum experience is ≤ `MAX_TARGET_EXPERIENCE`, and the job is remote if `WELLFOUND_LOCATION=remote`.

**Role guardrail (shared with LinkedIn):** before applying, and again before any recruiter email is sent (saved backlog included), the job title must be your role or a similar one. Your roles are `YOUR_ROLE`, `TARGET_ROLE_KEYWORDS`, `WF_TITLE_KEYWORDS` and `SIMILAR_ROLES`; similar means the same or a related role family (DevOps ~ SRE ~ Platform ~ Cloud ~ MLOps, Backend ~ Full Stack…). A generic title you listed, such as "Software Engineer", still counts, but not when the rest of the title names another family: for a DevOps profile, "Software Engineer, Frontend" and "Software Engineer (React)" are skipped, while "Software Engineer - Infrastructure" stays. Sales / HR / content titles never count. A title naming no family ("Founding Engineer") is left to the checks above, and `WF_ANY_TECH_JOB=yes` keeps every tech title. `ROLE_GUARDRAIL=false` turns it off. See [Role guardrail](LINKEDIN.md#role-guardrail-only-your-roles-or-similar-ones).

Every skipped job shows a reason that names the answer to change, e.g. `co-founder post (WF_COFOUNDER_JOBS=no)`. Change an answer and the next `--apply-only` run (or `WF_SCRAPE_MODE=false`) uses it on every job already saved, with no re-scrape. A full run applies to the jobs it just scraped.

**Scraping is personalised too, not just applying.** With `--profile <name>`:
- **Which pages:** the profile's `WELLFOUND_ROLE_SLUGS`. Without them, pages are built from its own search: its `YOUR_ROLE` titles first, then the job titles in `TARGET_ROLE_KEYWORDS` ("site reliability engineer" → `site-reliability-engineer`). Skills such as "kubernetes" or "excel" aren't titles, so they don't become pages. At most `WF_MAX_ROLE_PAGES` (default 12) pages are searched. Location works as before (`WELLFOUND_LOCATION`).
- **What's kept:** the broad check runs **while scraping**. Each startup's other openings (sales, design…) shown on the page are dropped on the spot. Every page is still read, so none of your jobs are missed. The run ends with "N/M listings are your roles — saved; K fit all your answers" and the top reasons the rest were skipped.
- **Who it was for:** saved jobs are tagged with the profile (`scraped_for`), which helps when profiles share a database (e.g. `myname` and `myname_fullstack`). `--status` shows how many were scraped for this profile.
- Without `--profile`, the root `.env` search is used, and the run says so.

Saved jobs include each company's Wellfound slug and one-line pitch (`company_slug`, `company_concept`), which Company Intel uses. `--status` shows your desired titles, the roles you search for, your answers and how many backlog jobs match. `--all-roles` bypasses the filter.
```env
# profiles/<name>/profile.env
WELLFOUND_ROLE_SLUGS=devops-engineer,site-reliability-engineer,cloud-engineer,platform-engineer,software-engineer
WF_TITLE_KEYWORDS=devops,sre,site reliability,platform engineer,cloud engineer,infrastructure engineer,software engineer
WF_ANY_TECH_JOB=no          # yes = every software/tech job counts too
WF_COFOUNDER_JOBS=no
WF_EQUITY_ONLY_JOBS=no
WF_VOLUNTEER_JOBS=no
WF_INTERNSHIPS=no
WF_CONTRACT_JOBS=yes
# WF_TECH_EXCEPT=support    # more titles that don't count as tech (added to the defaults)
# WF_MAX_ROLE_PAGES=12      # cap on role pages built from your search when WELLFOUND_ROLE_SLUGS is empty
```

## How application questions are answered
Many companies add their own questions to the apply form. Each question is read together with its options, then answered in this order. A question's text is the text right above its own box (or its own label), never a neighbouring question's, so a LinkedIn box gets your LinkedIn link even when the form has no proper labels.

| Step | Questions | Answer |
|---|---|---|
| 1. **Profile facts** | phone, email, name, location, time zone, salary (current and expected), notice period / start date, years of experience (total or per skill), education, "how did you hear about us" | From your profile. Skills in `YOUR_SKILLS` get your full years; other skills get `OTHER_SKILL_YEARS`. |
| 2. **Links** | LinkedIn, GitHub, portfolio/website, X/Twitter, GitLab, LeetCode, HackerRank, Stack Overflow, Kaggle, blog, Dribbble, Behance, YouTube, resume link, "any other links" | From your profile (`YOUR_LINKEDIN`, `YOUR_TWITTER`, …). A link you haven't set is **left blank**, never faked. A portfolio question falls back to GitHub, then LinkedIn. |
| 3. **Yes/No facts** | work authorization, visa sponsorship, relocation, 18+, background check, consent, "worked here before", "N+ years of X" | Decided truthfully. "Authorized to work in the **US**?" and "authorized in the US **without** sponsorship?" → **No** unless the US is in `WORK_AUTHORIZED_COUNTRIES`; "Will you need sponsorship?" → **Yes**. "5+ years of Kubernetes?" compares with your real years. |
| 4. **Diversity (EEO)** | gender, race/ethnicity, veteran, disability, pronouns | "Prefer not to say" when offered, otherwise left blank |
| 5. **Everything else** | open questions, project descriptions, tool checklists, preferences | The AI writes them in **one request per form**, using your profile and the job description. Option answers must be one of the offered options. Checklists tick **only** skills you have. Long answers are written for that company and checked by the guardrails. The intro note goes only into note / cover-letter / "why us" boxes. |
| 6. **Fallback** | anything the AI couldn't answer safely | A sensible general answer: never a bare "Yes" in a text box. A yes/no question that can't be decided truthfully is left unanswered rather than guessed. |

Searchable dropdowns are opened and answered like any other dropdown. A location or country picker whose list is empty or very long gets your `CURRENT_LOCATION` typed in (city, then region, then country), and the closest match is picked: "India" picks India, not "British Indian Ocean Territory". A choice that doesn't stick is logged as `[missing]`. Long lists (countries, cities) are cut to the 60 most likely options before they go to the AI. A start-date box gets today plus your notice period, a rich-text box is filled like a text box, and a resume / CV upload box gets your `RESUME_PATH` file. Any other required upload (cover letter, transcript) is left for you and named in the log. A form in steps is filled one step at a time ("Next", up to 4 steps). AI answers to option questions are remembered for the rest of the run, so the next company asking the same question costs no AI call. Questions about "this role" or "our office" are always asked fresh. `--dry-run` prints every question with its answer and where it came from (`[rule]`, `[ai]`, `[fallback]`, `[missing]`), so you can check real forms before anything is submitted. A question your profile has no answer for is left blank and the log names the setting to fill in, e.g. `Desired Salary* → — (set EXPECTED_SALARY in your profile)`. The AI intro note is only written when the form has a box for it.

## When an application doesn't go through
| What happened | What the run does |
|---|---|
| The job page reloads or redirects itself while it is being read ("Execution context was destroyed") | Waits for the page to settle and reads it again; if it keeps moving, the job is opened once more. If it still fails, the job is saved as `retry` and comes back in the next run, at most 3 runs, then it counts as failed. |
| Wellfound shows a captcha (bot check): on the job page, after clicking Apply, or after sending | Applying stops; nothing is saved for that job. Solve it in a window with `python scripts/wellfound_login.py --profile NAME`, then run again. The captcha is never bypassed. A job that was sent is checked on the next run ("Applied" on the page). |
| Wellfound logged you out during the run | Applying stops with a message; the next run checks the login at the start. |
| Wellfound says you have reached its application limit | Applying stops instead of failing every remaining job. Run again later. |
| The modal (or the Apply link itself) sends you to the company's own site | Saved as **External ATS** with the link when there is one. A relative link (`/jobs/…/apply`) is Wellfound's own page, not an outside site. |
| The form has steps, and one won't move on | The step's error messages are logged and the job is saved as **failed** with them (and a copy in `logs/wellfound_debug/`). |
| The modal is not a form the bot knows | Saved as **failed** with the start of what the modal says, and a copy of it (HTML + screenshot) goes to `logs/wellfound_debug/` on your computer (newest 30 kept), so the cause can be seen and fixed. |
| The send button starts disabled | The form is filled first; if the button is still disabled, the job is ineligible (Wellfound blocks your location or profile), or failed if a required question has no answer. |
| The form rejects the send | Its error messages are logged, anything still empty is answered, and it is sent once more, but only if something new went in (the same form would only be rejected again). If it still doesn't go, it is saved as failed with the form's own reason. |

## Scrape Fresh Jobs Only
```shell
python main.py --wellfound --profile devops --scrape-only
```

> **⚠️ Warning — `0 listings` on Wellfound role/location URLs (`/role/l/...`):**
> Wellfound uses `/role/l/<slug>/remote` for remote role feeds (and also indexes `/role/l/<slug>/<location>` alongside `/role/l/<location>/<slug>` for country/city pages). Currently, `_scrape_role_pages()` in `personal/wellfound/scraper/job_scraper.py` requests `/role/l/remote/<slug>` and `/role/l/<location>/<slug>`.
>
> If your scrape returns `0 listings` (or a 404/empty page) for `WELLFOUND_LOCATION=remote` or a specific location:
> 1. Open the logged `[WF Scraper] Page 1: ...` URL in your browser to see which path order Wellfound currently serves for that role/location.
> 2. If needed, flip the segment order in `_scrape_role_pages()` (`personal/wellfound/scraper/job_scraper.py`) to `/role/l/{slug}/remote` and `/role/l/{slug}/{loc}`, and update the expected `BASE` URLs in `tests/test_wellfound_recency.py` and `tests/test_wellfound_scrape_profile.py`.

## Direct Backlog Apply (Skip Scraping)
```shell
python main.py --wellfound --profile devops --apply-only               # up to daily limit (default 40)
python main.py --wellfound --profile devops --apply-only --limit 15    # custom batch size
python main.py --wellfound --profile devops --apply-only --no-email    # apply, no cold emails
python main.py --wellfound --profile devops --apply-only --all-roles   # ignore keyword filter
python main.py --wellfound --profile devops --apply-only --headed      # watch the browser
```

## Dry-Run Application Preview
```shell
python main.py --wellfound --profile devops --apply-only --dry-run --limit 3
```

## Re-attempt Failed Applications
Failed jobs and jobs without an apply button are skipped by default. `--retry-failed` tries failed jobs again, and also jobs an older version saved as "Submit button not found in modal" (that was the bot misreading the form, not the job). Jobs whose page only failed to load come back by themselves (see above):
```shell
python main.py --wellfound --profile devops --apply-only --retry-failed
```

## Cooldown Override
```shell
python main.py --wellfound --profile devops --apply-only --cooldown 14
```

## Database & Queue Status
```shell
python main.py --wellfound --profile devops --status
```

## Wellfound CLI Flags Reference

| CLI Option | Description | Example |
|---|---|---|
| `--profile <name>` | Select candidate profile (`profiles/<name>/profile.env`) | `--profile devops` |
| `--apply-only`, `--unapplied`, `--backlog-only` | Apply directly to unapplied MongoDB jobs (skips scraping) | `--apply-only` |
| `--scrape-only` | Scrape job listings into MongoDB without applying | `--scrape-only` |
| `--limit <N>`, `--max <N>` | Cap applications for this run (overrides `WF_MAX_APPLIES_PER_DAY`) | `--limit 20` |
| `--status`, `--stats` | Show backlog stats, breakdown, and next unapplied jobs | `--status` |
| `--dry-run` | Preview application note & form answers without submitting | `--dry-run` |
| `--retry-failed` | Re-attempt jobs previously marked as failed | `--retry-failed` |
| `--all-roles`, `--no-filter` | Skip the keyword filter and apply to all unapplied jobs | `--all-roles` |
| `--no-email` | Skip recruiter email extraction & cold emails | `--no-email` |
| `--cooldown <days>` | Override re-apply cooldown (`WF_APPLY_COOLDOWN_DAYS`) | `--cooldown 14` |
| `--headed`, `--no-headless` | Show the browser window | `--headed` |

> `--k8s` has no effect on Wellfound runs (it works for LinkedIn, Naukri and Remote Radar).
