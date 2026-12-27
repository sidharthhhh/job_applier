[⬅ Back to README](../../README.md) · [All guides](README.md)

# 🐦 X Radar

X Radar finds hiring posts, people and startups on X for your profile. Like the LinkedIn bot, it uses a logged-in browser on a separate X account, not the X API.

**X Trends** (`--x-trends`) is X's other use: what goes viral on X and what people engage with most. See [X Trends](#x-trends-what-goes-viral---x-trends).

**What a run does:** it searches X with queries built from your profile, drops the noise, and has the AI read each post. It then saves contacts, links and author profiles, finds the company behind each discovery and why it matters to you, and scores it into a bucket. The best ones go to email drafts, `--apply-links` and Company Intel. Apart from runs, `--x-engage` drafts useful replies for you to approve, and `--digest` writes a daily digest with the trends.

## Run it

```shell
python main.py --profile myname --x-radar --preview-search   # every search and its URL; opens nothing
python main.py --profile myname --x-radar                    # post searches + People searches, within the caps
python main.py --profile myname --x-radar --jobs             # only hiring searches
python main.py --profile myname --x-radar --people           # only People searches
python main.py --profile myname --x-radar --companies        # dedicated search for companies hiring
python main.py --profile myname --x-radar --ceo --cto        # dedicated search for CEOs, founders & CTOs
python main.py --profile myname --x-radar --product          # dedicated search for product launches & #buildinpublic
python main.py --profile myname --x-radar --location Bengaluru   # focus searches & scoring on a location
python main.py --profile myname --x-radar --raw              # zero-AI raw keyword/regex filtering, extraction & sorting
python main.py --profile myname --x-radar --rescrape         # search again now (ignores the 12 h cooldown), top 10 each
python main.py --profile myname --x-radar --status           # what's saved, today's caps, why posts were dropped
python main.py --profile myname --x-radar --scrape-only      # read and save only: no AI, profiles, link checks or company research
python main.py --profile myname --x-radar --reanalyse        # AI analysis again on saved posts, no browsing
python main.py --profile myname --x-radar --eval-analysis    # how well your AI does on 52 made-up posts
python main.py --profile myname --x-radar --list             # act_now discoveries, best first, with every reason
python main.py --profile myname --x-radar --list watch       # another bucket (worth_a_look, watch, archived, all)
python main.py --profile myname --x-radar --calibrate        # mark 20 discoveries 👍 / 👎; the weights follow you
python main.py --profile myname --x-radar --trial            # the one-week live trial scorecard (opens nothing)
python main.py --profile myname --x-radar --digest           # today's digest + trends: HTML and CSV in exports/
python main.py --profile myname --x-radar --trends           # rising topics and technologies, companies seen most
python main.py --profile myname --x-radar --entity acme.dev  # everything about a company (or @handle for a person)
python main.py --profile myname --x-radar --export           # CSV: discoveries, people, emails, phones, links
python main.py --profile myname --x-radar --forget @someone  # delete a person and their posts, never save them again
python main.py --profile myname --x-trends                   # what goes viral on X: topics, formats, terms (no AI)
python main.py --profile myname --x-engage                   # the AI drafts replies where you can add something
python main.py --profile myname --x-engage --approve all     # post the replies you approve (or --approve ID,ID)
python main.py --profile myname --x-engage --reject ID       # drop a drafted reply (or --reject all)
```

Check the searches with `--preview-search` first. One X run per profile at a time; a second one waits for the first.

## Your first week: the live trial (`--trial`)

Before replies may post without asking (`X_COMMENT_MODE=auto`), run X Radar for a week at low volume and check it against a bar. Every run on the X account is recorded (searches, X Trends and reply posting): when it ran, how long it took, searches, posts read, new posts, why it stopped, and any check page. The scorecard reads only the database and never opens X.

**Each day of the week:**
```shell
python main.py --profile myname --x-radar                # once: up to 10 searches, never more than 150 posts a day
python main.py --profile myname --x-engage               # reply drafts for the posts it saved
python main.py --profile myname --x-engage --approve ID  # post the ones you'd post exactly as written; --reject the rest
python main.py --profile myname --x-radar --trial        # how the week is going
```
Keep the bot's window visible (`X_HEADLESS=false`). If X shows a captcha or "unusual activity" page, solve it in the window. The run stops by itself and the trial counts it.

**The bar** (all of them, over the last 7 days):

| Check | Passes when |
|---|---|
| Length | 7 days since the first recorded run, with a run on at least 5 of them |
| Caps | Posts read never above `X_MAX_POSTS_PER_DAY` on a day, searches never above `X_MAX_SEARCHES_PER_RUN` in a run |
| Useful finds | 10 or more a day on average: posts first seen that day that reached `act_now` or `worth_a_look`. A post counts once, even if its score drops later as it ages |
| No checks | No run stopped by a captcha, "unusual activity", login wall or limit page (also on an author's profile page), and no run where X showed nothing for 3 searches in a row. A change in X's page layout counts as an error, not a check |
| Replies | At least 10 drafted replies you reviewed, with 80% or more approved as written |

```text
[X Trial] One-week live trial — profile myname, first recorded run 04 Jan 2027 (day 7)
  day (UTC)   runs  searches  read/150  useful  checks  errors  replies drafted/posted
  Mon 04 Jan     2        10       150      12       0       0                   4 / 2
  ...
  ✅ length     day 7 of 7, runs on 7 day(s) (needs 5)
  ✅ caps       at most 150 posts a day and 10 searches a run
  ❌ useful     7.5 useful finds a day on average (needs 10)
               → too few finds: run --x-radar --preview-search and sharpen X_KEYWORDS / X_HASHTAGS, ...
```
Days are UTC days, like the daily caps. In the `read` column, `150+40` means 150 posts read by X Radar (what the cap counts) plus 40 read by X Trends on the same account. A failed check comes with what to change. When everything passes, set `X_COMMENT_MODE=auto` in your `profile.env`. Auto mode still waits until a week after your first posted reply, and goes back to review for a week after any X check. Runs are kept in `x_runs` in your database.

## What it searches

Searches are built from **domain packs**, one per field, in `engine/radar/data/domains.json`:

- `cloud_devops_infra`, `ai_ml` and `ai_agents_llm` by default
- also `saas`, `devtools`, `cybersecurity`, `spacetech_aerospace`, `robotics_autonomy`, `fintech`, `web3`, `open_source`, `emerging`

Each search combines a field's words with an **intent**, so it finds posts that are useful, not just posts that mention Kubernetes:

| Intent | Goes after | Share of a run's searches |
|---|---|---|
| `hiring` | "we're hiring", "join our team", "open role" + the field's roles | 50% |
| `looking_for` | "looking for" a cofounder, contributors, beta users, freelancers | 20% |
| `launch` | "just launched", "launching today", "show hn" | 10% |
| `funding` | "raised", "seed round", "series a" | 10% |
| `problem` | "struggling with", "how do you", "anyone using" | 10% |

- Every search adds `lang:en -filter:replies -filter:retweets` and stays under X's ~500-character limit.
- **People** searches come from each pack, for example "devops founder", "llm startup cto" or "head of infrastructure". When a run does both kinds, 2 of its 10 searches are People searches (`X_PEOPLE_SEARCHES_PER_RUN`).
- Your own searches always run first.
- Inside each intent, the search that ran longest ago goes first, so every search gets its turn over the days.

| Setting (`profile.env`) | Example | What it does |
|---|---|---|
| `X_DOMAINS` | `cloud_devops_infra,ai_agents_llm` | fields to search (a typo is reported, never searched) |
| `X_INTENTS` | `hiring,looking_for` | intents to use (default: all; `--jobs` = hiring only) |
| `X_SEARCH_QUERIES` | `hiring sre bengaluru; devops contract remote` | your own post searches, `;`-separated |
| `X_PEOPLE_QUERIES` | `platform engineering manager; devops recruiter` | your own People searches |
| `X_KEYWORDS` | `kubernetes, platform engineer, terraform` | words searched on X (comma-separated), **one per search**, like LinkedIn's hashtags. No quotes needed: a phrase is searched as a phrase (a value that starts with `"` is cut off by the .env reader) |
| `X_HASHTAGS` | `devopsjobs, hiring, #remotejobs` | hashtags searched on X (comma-separated, `#` optional), one per search |
| `X_SEARCH_MODE` | `packs` | `auto` (default): when you have `X_KEYWORDS`, `X_HASHTAGS` or `X_SEARCH_QUERIES`, only those are searched, with no field-pack searches; with none, the field packs. `keys`: only yours. `packs`: yours plus the field packs |

**One key per search.** X's search does badly with long `OR` chains, so each keyword or hashtag gets its own search, as LinkedIn does with its hashtags. Your keys take turns: each run opens the ones searched longest ago (never searched first), up to `X_MAX_SEARCHES_PER_RUN`. A key searched in the last 12 hours is skipped. With 18 keys and 8 post searches a run, all of them are covered in about 3 runs. To cover more per day, raise `X_MAX_SEARCHES_PER_RUN` and `X_MAX_POSTS_PER_DAY` (150 posts a day is about 6 full searches).

After a [Tech Trends](TECH_TRENDS.md) run (`--tech-trends`, up to 7 days old), a normal run also searches the top trend words and hashtags, after yours. The log line `🔥 Tech Trends adds:` shows them. A one-off `--keywords` / `--hashtags` run leaves them out; `TRENDS_FOR_X=false` turns them off.

For one run, target companies, CEOs, CTOs, product launches, a location, or specific keywords/hashtags (the built-in domain packs are left out; city aliases like `Bengaluru` → `(Bengaluru OR Bangalore)` are added automatically):

```bash
python main.py --profile NAME --x-radar --keywords "kubernetes,platform engineer"
python main.py --profile NAME --x-radar --hashtags "devopsjobs,hiring"
python main.py --profile NAME --x-radar --ceo --cto --location "Bengaluru" --keywords "devops,kubernetes" --raw
python main.py --profile NAME --x-radar --companies --product --location "Remote" --hashtags "hiring,saas" --raw
python main.py --profile NAME --x-radar --keywords terraform --hashtags devopsjobs --preview-search   # see them first
```

- **Raw mode (`--raw` / `--no-ai`):** skips LLM calls and classifies, scores, and sorts posts using deterministic keyword, contact (email/phone/link), target (`ceo`/`cto`/`companies`/`product`), and location rules (`engine/radar/raw_filter.py`). You can run `--x-radar --reanalyse` later if you want AI enrichment on top.
- **GraphQL + DOM scraping & run summary:** X Radar intercepts `SearchTimeline` JSON responses alongside smooth-scrolled DOM cards to capture full untruncated text and expanded URLs, then prints this run's top discoveries and writes `exports/x_radar[_<profile>]_leads.csv`.

`--x-engage` analyses saved posts that are still waiting for the AI (a run that ended early) before it drafts replies.

## The prefilter (no AI)

Before any AI is used, cheap rules mark each post as kept or dropped. Nothing is deleted: every post is saved with `prefilter.keep` and the reason, so a rule that is too strict can be checked with `--status`. Dropped:

- spam and giveaway words (giveaway, airdrop, "follow & RT", "earn $500 daily", …)
- hashtag stuffing (8 or more) or mass mentions (8 or more)
- posts with almost no text besides links, mentions and hashtags
- the same text posted again by another account (copy-paste bots, one job cross-posted many times)
- posts with none of your fields' words. Posts from your own searches don't need them

Each kept post is tagged with the fields it belongs to (`topics`). It also records which searches found it, with their field and intent.

## Use a separate X account

Log the bot in with a **separate X account**, not your main one. If X ever restricts the bot's account, your own stays untouched.

- Give the account a real-looking profile (name, photo, short bio) and use it by hand for a few days before the bot runs. A brand-new, empty account gets flagged faster.
- X's terms don't allow automated reading, and X locks accounts that act like bots. The bot keeps a human pace and small daily caps. It **stops** at any captcha, "unusual activity" or locked-account page; you deal with it in the window, and the bot never solves or bypasses it.
- The bot only ever uses X **search**. It never reads the home feed, and it never likes, follows, reposts or sends messages.

## Save the login

```shell
python scripts/x_login.py --profile myname            # a window opens: log in, the script sees it by itself
python scripts/x_login.py --profile myname --check    # is the saved login still good? (hidden window, no waiting)
python scripts/x_login.py --profile myname --switch   # use another X account: the old login is set aside
python scripts/x_login.py --profile myname --open     # see the bot's X account in a window; close it when done
```

**You can watch everything the bot does on X.** Every X step runs in the bot's own Chrome window (`X_HEADLESS=false`, the default): `--check`, searches, reading profiles and posting approved replies. A bar at the bottom of the window says what it is doing right now, for example "🔎 reading the Latest search: …", "👤 reading @name's profile" or "⌨️ typing your approved reply". The bar never gets in the way of clicks.

- `--eval-analysis`, `--list`, `--digest` and `--status` don't open X: they only read what's saved.
- Use `--open` (or `--show`) to look at the account, or to use it by hand for a few days so it looks lived-in. The window stays open until you close it, and the login is saved while it is open. The bot does nothing in it.
- `X_HEADLESS=true` hides the window (for example on a server).

- The window opens on X's login page. Log in and finish any code or check X asks for. You don't need to press anything in the terminal: it notices the login by itself and waits up to 5 minutes.
- If the profile is already logged in, the script shows which account (`@name`) and saves it again. Wrong account? Use `--switch`. The old browser folder and cookies are renamed to `….old-<date-time>`, not deleted.
- The login is saved per profile:
  - the browser folder `session/<profile>/x_chrome_profile`, separate from LinkedIn's `chrome_profile`
  - a backup copy of the cookies in `session/<profile>/x_cookies.json`
  - Both are in `session/`, which is never committed.
- One X run per profile at a time: the login script waits while an X run of the same profile is open (the [parallel-run lock](USAGE.md#-running-several-at-once)).

## When a run starts

Every X run checks the login on `x.com/explore` first:

| What the page shows | What happens |
|---|---|
| Logged in | The run goes on, and the saved login is refreshed |
| Logged out | A visible window opens on the login page and waits up to 5 minutes for you. In Docker / cron (`NON_INTERACTIVE=true`) the run stops and says to run `scripts/x_login.py` on your PC |
| A captcha, "unusual activity", a locked account or a login check | The run stops reading at once. With you at the keyboard, a visible window shows the page and waits for you to deal with it; otherwise the run stops with what to do |

In Docker, the X browser folder lives on the `chrome-profiles` volume (`X_CHROME_PROFILE_DIR`) and starts from your `session/<profile>/x_cookies.json`.

## The AI analysis

After a run saves new posts, the posts kept by the prefilter are analysed with your AI providers (the same `--ai` chain as everything else). The default is 10 posts per AI call (`X_RADAR_AI_BATCH`) and at most 150 posts per run (`X_RADAR_MAX_ANALYSE`), which is about 15 calls a day at full caps. For each post the AI returns:

- **Post type:** hiring, launch, funding, team growth, building update, technical problem or insight, open source release, looking for, event, opinion, job seeker's self-promo, spam.
- **Author:** their role (founder, CTO, recruiter, hiring manager, engineer, …), the kind of organisation (early or growth startup, established company, agency, open source project, solo), and the company name and website.
- **What they want:** an employee, a cofounder, collaborators, contributors, early users, customers, investors, partners or technical help. Each comes with the exact words from the post.
- **Hiring class:** strict, see below.
- **Job details:** title, seniority, skills, years, full-time / contract / intern / freelance, location and remote as the job states them, salary if stated, apply links, careers page, contact emails and phones, deadline.
- **Why it matters to you:** one sentence.

| Hiring class | When |
|---|---|
| `confirmed_opening` | names a role **and** gives a way to apply (link, email, DM, careers page, form) **and** comes from the company or someone at it |
| `hiring_signal` | growth or funding, but no named opening ("scaling the team", "just raised") |
| `collaboration_request` | looking for a cofounder, collaborators or contributors |
| `job_seeker` | someone looking for work |
| `discussion` | talk about hiring in general |
| `none` | nothing to do with hiring |

**Code has the final say.** Every rule the AI is given is checked again against the post itself, and every change is listed in the post's `analysis.checks`:

- A "want" without an exact quote from the post is dropped.
- A company name or website, apply link, email or phone is kept only if the post or its author line shows it. Nothing is invented.
- `confirmed_opening` with no hiring words becomes `discussion`.
- `confirmed_opening` with no named role, no way to apply, or not in the company's own voice becomes `hiring_signal`. Quoted text such as *every startup tweets "we're hiring"* doesn't count as the author's own words.
- Someone looking for work is `job_seeker`, whatever the AI said.

If the AI's answer for a post isn't valid JSON in the expected shape, that post is asked about once more and then marked `unanalysed`. It is never guessed. The post text is treated as untrusted data in the prompt, like every other place the project uses AI. The prompt gets a short summary of your profile: role, skills, target roles and years. Your contact details are never included.

**Check your AI first:** `--x-radar --eval-analysis` runs the analysis on 52 made-up posts with known answers, which takes about 6 AI calls. It passes with at least 90% right hiring classes and no job seeker or discussion ever called `confirmed_opening`. Even an AI that calls every post an opening gets no job seeker or discussion through, because of the checks above.

### The AI without an API key (your chat website)

X Radar's AI steps (the analysis, why it matters, replies, `--eval-analysis`) can go through your own ChatGPT, Claude or Gemini in the browser instead of an API key: add `--ai assisted` to an X command.

```shell
python main.py --profile myname --x-radar --eval-analysis --ai assisted --assisted-site chatgpt
python main.py --profile myname --x-radar --ai assisted
```

For each step the app copies the prompt to your clipboard and opens the chat site. You paste it, send it, copy the whole answer and press Enter in the terminal. The answer is checked like an API answer. The app never types into or reads the chat site itself: that breaks those sites' terms and could get your account banned. One prompt covers 10 posts (`X_RADAR_AI_BATCH`), so a full day of 150 posts is about 15 prompts, plus a few for "why it matters". At most `ASSISTED_MAX_PER_RUN` (25) per run. See [Assisted mode](AI_PROVIDERS.md).

## Contacts, links and author profiles

After the analysis, still in the same run:

1. **Author profiles.** The bot opens the X profile pages of the authors worth it: first those with a `confirmed_opening`, then `hiring_signal`, then `collaboration_request`, newest posts first. It reads the name, bio, website link and follower count. Location and other posts are not read. Each profile is opened at most once every 30 days (`X_PROFILE_CACHE_DAYS`), at most 15 per run (`X_PROFILES_PER_RUN`) and 40 per day (`X_MAX_PROFILES_PER_DAY`). Profiles are not opened after a check page or rate-limit error; a check page while reading profiles stops the reading.
2. **Contacts and links** (the browser is closed by then):
   - **Emails.** Only addresses written in the post or the bio are saved, including "jobs [at] acme [dot] com". Each one is checked: syntax, system and throwaway addresses, whether the domain takes mail (MX), and your do-not-contact list. The status is `public_verified`, `public_unverified` (the check couldn't run), `no_mail_server`, `invalid` or `do_not_contact`.
   - **Phones.** Only numbers written in the post or bio are saved, and only when they have a +country code, look like an Indian mobile number, or have a phone word just before them ("call", "WhatsApp", "ph:"). Numbers inside links, years, amounts and ids are skipped. They are stored as +country digits with status `valid` or `invalid` (wrong length for the country). Numbers written without a country code are read as Indian (`X_PHONE_REGION`). Nothing in this app ever calls or messages a number.
   - **Links.** X's `t.co` links are followed to where they really go. For posts about an opening, a hiring signal or a collaboration request, each link is checked politely, with the same checker as `--apply-links` (robots.txt, a pace per site, at most 60 checks per run, `X_RADAR_MAX_LINK_CHECKS`):
     - Job board: is the job still listed?
     - Careers page: which job board does it use?
     - Form or job site: listed.
     - LinkedIn links are never opened.

     A page that no longer exists (404 / 410), a site that doesn't answer, or a job that's gone from the company's board is flagged **dead**. Each post keeps its working apply links and careers page.

**Nothing is guessed.** No address is built from a name and a company, no number is completed, and the emails and phones the AI lists are not used: only what the post or bio itself shows. Each person is saved **once** in `x_people`, however they were found (post author, People search, profile page). The record holds the bio, website, followers, bio emails and phones with their status, the role and company from the analysis, and the ids of their saved posts. `--status` shows the counts.

## The company behind each discovery, and why it matters

Last in a run, every opening, hiring signal and collaboration request gets two things:

**1. The company.** It comes only from what was shown, in this order:

- the company website the analysis kept (code checked that the post shows it);
- a careers link in the post;
- a company link whose domain matches the company name;
- the author's website, when it matches the company name or the bio names it.

Job boards, link-in-bio pages, site builders, blogs and news or launch sites are never taken as the company. When nothing shows one, the discovery says `unknown`.

The company is then researched with **Company Intel**, the same research as `--company-intel`: its website, its job board and the roles there that fit you, team size, founding year, funding it mentions, and its fit with your profile. The research is shared with Company Intel's own store (`company_profiles`):

- A company researched in the last 30 days (`X_RADAR_RESEARCH_DAYS`), by X Radar or Company Intel, is not researched again.
- In one run, a company is researched once, however many posts name it.
- At most 10 new companies are researched per run (`X_RADAR_MAX_COMPANIES`). Discoveries naming the others wait for the next run.

Company Intel's own settings apply (pages per site, the AI company summary `CI_AI_SUMMARY`, the pace per site).

Each discovery keeps a short company summary and two checks:

- **company:** `verified` when its website answers and names the company, else `claimed`;
- **author ↔ company:** `verified` when the author's bio names the company or the company's site links the author's X account; `claimed` when only the post says so; `unknown` otherwise.

Each company is also kept once in `x_entities`, with the posts and authors that named it.

**2. Why it matters to you.** One or two sentences, such as "Acme Robotics, a team of 40, wants a remote Platform Engineer and you know kubernetes."

- The AI writes them from a short list of facts only: the role, its skills and the ones you have, remote / location, the company summary, and the fit reasons. It gets no contact details.
- If its sentence has a number that isn't in the facts, a link, an email or a phone number, it is not used.
- In that case, or with `X_RADAR_WHY_AI=false`, the sentence is written by code from the same facts.
- It costs about 1 AI call per 10 discoveries.

## Scores and buckets

Every analysed post gets two scores from 0 to 100. Every point comes with its reason, and `--list` shows them all:

```
 1. [ 96.2] act_now — relevance 97, potential 95 — Acme Robotics
    Acme Robotics, a team of 40, wants a remote Platform Engineer and you know kubernetes.
    https://x.com/acme/status/1
      relevance: +35 skills you have: kubernetes, terraform, aws (3 of 3 asked)
      relevance: +20 the role matches your target "platform engineer"
      relevance: +15 asks 2-4 years; you fit up to 3
```

| Relevance (fits you) | Points | Potential (worth acting on) | Points |
|---|---|---|---|
| your skills among those asked (`YOUR_SKILLS`) | 35 | confirmed opening 30, hiring signal 15, collaboration 10 | 30 |
| the role matches your targets (`YOUR_ROLE`, `TARGET_ROLE_KEYWORDS`) | 20 | a direct way in: an apply link or a checked email (an unchecked email: half) | 20 |
| years asked fit `MAX_TARGET_EXPERIENCE` (not stated: half) | 15 | posted in the last 24 h (3 days: 8) | 15 |
| remote, or in your place (`YOUR_LOCATION`) | 10 | written by a founder, CEO, CTO or hiring manager (recruiter, tech lead: half) | 10 |
| in one of your fields (`X_DOMAINS`) | 10 | early / growth startup, recent funding | 10 |
| the company's fit from Company Intel | 10 | few replies so far | 5 |
| | | company verified, author ↔ company verified | 10 |

- **Priority** = relevance × 0.6 + potential × 0.4.
- **Buckets:** `act_now` (75 or more), `worth_a_look` (55–74), `watch` (35–54); anything lower is `archived`.
- A job seeker, a discussion or an unrelated post is always archived, however well it matches you, because there's nothing to act on.
- Each run scores new posts again, and those first seen in the last 7 days (`X_RADAR_RESCORE_DAYS`), because freshness changes. `--status` shows how many posts are in each bucket.

**Make the scores yours:** `--x-radar --calibrate` shows up to 20 discoveries you haven't marked, taken from every bucket.

- For each one, answer `y` (👍 worth it), `n` (👎 not for me), `s` (skip) or `q` (stop).
- From 10 marks with both 👍 and 👎, the points are refit from all your marks so far with a small logistic regression. They are blended half-and-half with the current points, so one session never swings everything.
- The new points are saved for this profile and printed as old → new. Everything is scored again with them.
- Run it about once a week.

## Hand-offs: email drafts, apply links, Company Intel

After scoring, each run hands the discoveries to the tools you already use. `--scrape-only` skips this.

**Email drafts (only with `--gmail-drafts`).** X Radar never sends an email itself. With `--gmail-drafts` (or `EMAIL_DELIVERY=drafts`), it saves an email to your mailbox's Drafts for the best confirmed openings. You read them in Gmail, then send them with `--send-drafts`.

- Only confirmed openings in `act_now` (`X_RADAR_MIN_BUCKET_EMAIL`), at most 5 per run (`X_RADAR_MAX_EMAILS_PER_RUN`).
- Only a checked public email (it has a mail server): first one written in the post, else one in the author's bio. Nothing is guessed.
- The email is written by the same writer as the LinkedIn emails, with the post, the role, the company and the post link.
- **One address is never emailed twice**, by any platform or profile. Every email goes through the shared mailer, which skips an address already emailed (LinkedIn, Naukri, Company Intel, X), already waiting in your Drafts, or on your do-not-contact list.
- **One email per company.** A company Company Intel's outreach already contacted or drafted is skipped. A company X Radar emailed is skipped by `--company-intel` outreach.
- Without `--gmail-drafts`, or with `--dry-run`, the run only says how many openings have a checked email.

**Apply links.** The working apply links of every discovery in `watch` or better (`X_RADAR_MIN_BUCKET_LINKS`) go to `--apply-links` (source `x`), with what X Radar's link check already found. `--apply-links` also picks them up on its own runs, and checks the ones not checked yet. Each link is saved once, with every post that had it.

**Company Intel.** Each company already in Company Intel that a discovery named gets the source `x_radar`, how many discoveries named it, the best bucket and up to 5 post links.

`--status` shows how many email drafts were saved and skipped.

## Replies that add something (`--x-engage`)

`--x-engage` looks at the posts your runs saved in the last 48 hours and drafts a reply where **you** can add something real. It never browses for this; the browser opens only to post replies you approved.

1. **What it never replies to:** your own posts, an author you replied to in the last 30 days, posts older than 48 hours, job seekers, self-promotion, giveaways, politics and tragedy.
2. **The AI chooses**, using your profile only (`YOUR_ROLE`, `YOUR_SKILLS`, `YOUR_EXPERIENCE`, `YOUR_PROJECTS`, target roles). It rates each post: "can you add something real" and "is the author worth knowing", 0–10 each. It picks an angle: answer the problem, a sharp question, add an experience, a useful pointer, or interest in a role (only for a confirmed opening that matches your skills).
3. **It writes** 1–3 sentences about something specific in the post. It uses no hashtags, links, @mentions or flattery openers, and never "DM me".
4. **The checks** (code first, then an AI judge, `X_ENGAGE_AI_JUDGE`). A reply is rejected if it:
   - is generic ("Great post!", "Congrats!") or opens with praise
   - shares fewer than 2 meaningful words with the post
   - names a technology or a number that is in neither the post nor your profile (an invented claim)
   - is too close to one of your last 50 replies
   - sells something, or asks to be contacted
   - fails any usual AI-output check: links, emails, phones, secrets, placeholders, AI self-talk

   A rejected reply gets one rewrite. If that fails too, nothing is posted, and the reasons are kept.
5. **You review:** `--x-engage` lists the waiting replies with their ids, best first. `--approve all` (or `--approve ID,ID`) posts them; `--reject` drops them. At most 10 wait at a time (`X_ENGAGE_DRAFTS`).
6. **Posting:**
   - at most 5 replies in any 24 hours (`X_COMMENTS_PER_DAY`, never more than 5), 20–60 minutes apart, at random
   - typed like a person
   - each reply is looked for on the page afterwards, and its link is saved
   - if it can't be seen, it is marked failed with "check it on X" and never posted again on its own
   - the run waits between replies and says when the next one goes. Ctrl+C stops; approved replies wait for the next run.
7. **Stops at once** on a captcha, check page or "replies limited" notice. Replies then go back to review mode for a week.
8. **Auto mode** (`X_COMMENT_MODE=auto`) posts the replies that pass every check without asking. It starts only after a week of replies you approved yourself.

> ⚠️ X's automation rules restrict automated replies. Review mode, where you approve every reply, is the safe way to use this. Auto mode is at your own risk for the account.

Every reply is saved in `x_engagement`, with its post, angle, checks, status and the link of the posted reply, so you can see or delete it on X. `--status` counts them.

## X Trends: what goes viral (`--x-trends`)

X Trends reads X's **Top** search, which lists the most popular posts first, to find out what people engage with most. It covers topics, discoveries, technology, science and research, news and connection posts. It is not about jobs: nothing goes to the AI, and nothing is emailed or replied to.

```shell
python main.py --profile myname --x-trends --preview-search      # the searches and their URLs; opens nothing
python main.py --profile myname --x-trends                       # read the topic groups, then the patterns + report
python main.py --profile myname --x-trends --keywords "ai agents,rust,mcp"    # what goes viral about your words
python main.py --profile myname --x-trends --hashtags buildinpublic,devops    # … or your hashtags
python main.py --profile myname --x-trends --status              # the patterns of what was read (no browsing)
python main.py --profile myname --x-trends --rescrape            # search again now (ignores the 12 h cooldown)
```

**What it reads.** Each Top search uses **one key**, like LinkedIn's hashtags (X's search does badly with long `OR` chains):

- The default keys come in topic groups: AI & LLMs (`AI agents`, `LLM`, `OpenAI`…), programming & dev tools (`open source`, `rust`…), DevOps & cloud (`devops`, `kubernetes`…), startups & funding, product launches, science & research, tech news & economy, and connections & community (`building in public`, `let's connect`…). There are 34 keys in all.
- The keys take turns. A run takes one key from each topic, then the next one from each, starting with the keys searched longest ago, up to `X_TRENDS_SEARCHES` (8). That means every run covers every topic, and all 34 keys are covered in about 5 runs.
- `X_TRENDS_KEYS` replaces the default keys with yours, and `--keywords` / `--hashtags` searches only your keys for one run. Each key gets its own search either way.
- Each search keeps posts with at least `X_TRENDS_MIN_LIKES` (50) likes from the last `X_TRENDS_DAYS` (7) days, in English, and leaves out replies.
- Each post keeps its public numbers: likes, reposts, replies, quotes, bookmarks, views, and its author's follower count. They come from X's own page data, and from the like / repost bar when that data isn't there.

**What it finds** (in the terminal and in `exports/x_trends_<profile>_<date>.html`, plus `_posts.csv` and `_patterns.csv`):

- **What people want more:** findings in plain words. For example: "Discoveries & research 1.8× the typical post", "Tutorials: people save it to come back to (bookmarks) 1.4× more than average", "Connection posts start conversations (replies)", "Formats that travel furthest: lists, threads", "14 of the 26 most engaging posts came from accounts under 5,000 followers".
- **Kinds of post:** Tech Trends' sections plus tutorials & tips, opinions & hot takes, connection & community posts, careers & jobs, breaking news, and humor.
- **Formats:** threads, video, images, links, questions, lists, long and short posts, quote posts, plain text.
- **Groups:** topics searched, **keys searched** (which of your keys finds the most engaging posts), terms (skills, tags, names) with their momentum, and hashtags.
- **Posts:** the most engaging posts, and viral posts from small accounts.

How it is measured: **engagement** = likes + reposts + replies + quotes + bookmarks. **×** = a group's median engagement against the median of all posts. **Viral** = the top 10%. **Shared / saved / discussed** = a group's share of reposts, bookmarks and replies against all posts. A group needs at least 3 posts, and a finding needs 5. Everything is plain counting, with no AI, so every number can be checked.

**It feeds Tech Trends.** The posts are saved as Tech Trends items (source `x`, collection `trend_items`, deleted after `TRENDS_KEEP_DAYS`), so the next `--tech-trends` ranks them together with Hacker News, GitHub, dev.to, Lobsters and the news. The patterns cover the posts saved in the last `TRENDS_DAYS` (14) days, so a few runs a week build a fuller picture.

**Caps** are separate from X Radar's:

- `X_TRENDS_SEARCHES` (8) searches per run, `X_TRENDS_POSTS_PER_SEARCH` (30) posts each, and `X_TRENDS_POSTS_PER_DAY` (240) a day.
- A key searched in the last `X_TRENDS_COOLDOWN_HOURS` (12) is skipped.
- It uses the same window, login and check-page stops as X Radar, and one X run per profile at a time.

| Setting (`profile.env`) | Example | What it does |
|---|---|---|
| `X_TRENDS_KEYS` | `ai agents, mcp, rust, #buildinpublic` | your own keys, one per search; only these are read (no topic groups) |
| `X_TRENDS_TOPICS` | `ai,devops,science,connect` | topic groups to read (default all: `ai, dev, devops, startups, launches, science, news, connect`) |
| `X_TRENDS_QUERIES` | `Indian startups\|startup india;Rust\|rustlang` | your own searches, `label\|query`, `;`-separated, run first |
| `X_TRENDS_MIN_LIKES` | `100` | only posts with at least this many likes |
| `X_TRENDS_DAYS` | `3` | only posts from the last N days |

## Digest, trends and entities

**`--x-radar --digest`** writes `exports/x_radar_<profile>_digest_<date>.html` and a CSV of the same rows. It covers the posts saved in the last day (`X_DIGEST_DAYS`). Each post appears once, in the first section it fits, best first:

| Section | What goes in it |
|---|---|
| Act now | confirmed openings in `act_now` or `worth_a_look` |
| Co-founders and collaborators | founders and builders looking for people to build with |
| Open source | projects looking for contributors, and new releases |
| Launches | new startups and products |
| Funding and team growth | money raised, teams that are growing, hiring signals |
| Problems people are stuck on | where a useful reply could start a conversation (`--x-engage`) |

Each item shows the role, company, author, why it matters, the post, a checked email and apply links if there are any, and the link to the post. The page has no scripts and loads nothing from outside.

**Trends** (in the digest, or `--x-radar --trends`) count hashtags, the skills the analysis found and the technologies named in posts. They compare the last 7 days with the weekly average of the 4 weeks before. You also see your fields and the companies seen most this week. It costs nothing: it reads the saved posts.

**`--x-radar --entity NAME`** shows everything about one company (its domain or name) or person (`@handle`):
- its discoveries, with bucket, class, role and email status
- Company Intel's research (description, team size, stage, fit, matching roles) and outreach status
- for a person: the bio, website, contacts and your replies to them

## Your data: export, forget, 30-day text

- **`--x-radar --export`** writes CSV files of the discoveries, people, emails, phones and links to `exports/`. They hold other people's contact details: keep them private and never commit them (`exports/` is gitignored).
- **`--x-radar --forget @handle`** deletes the person, their posts and your reply drafts to them, and never saves them again (`x_forgotten`). A reply you already posted keeps only its own link. An email already sent stays in the shared send ledger, so they are never emailed again either.
- **Post text is deleted after 30 days** (`X_KEEP_TEXT_DAYS`). Contacts, links, scores and the post link are kept.
- Everything stays in your local MongoDB; nothing is uploaded anywhere.

## How searches are read

Each search opens X's search page on the **Latest** tab (newest first) or the **People** tab, and scrolls down in small steps with random pauses, like a person reading.

- **Post cards:** the post's link and id, the author (name, @handle, profile link), the time, the text, its links (X's `t.co` short links, with the address X shows), hashtags and mentions. Reposts and ads are skipped.
- **Person cards (People tab):** name, @handle, profile link and the bio as shown.
- **Only what's new:** Latest is newest first, so a search stops after 3 saved posts in a row (`X_STOP_AFTER_KNOWN`), because everything below was read before. Each search remembers the newest post it saw.
- **Saved in MongoDB** (your profile's database): `x_posts` (each post once, with every search that found it), `x_people`, `x_search_state` (per search: newest post id, last run) and `x_usage` (per day: cards read, searches).
- **Stops at once** when X shows a captcha or check page, or its "Something went wrong. Try reloading." error (usually too many requests). What was read before it is kept, and nothing else is opened. It is never retried in a loop.
- **Fails loudly:** X changes its page layout often. If a page shows posts but none can be read, the run stops with `0 posts read from a page showing N` instead of silently reading nothing.

### Caps and settings (`profile.env`, all optional)

The caps are per profile, so per X account.

| Setting | Default | What it does |
|---|---|---|
| `X_MAX_SEARCHES_PER_RUN` | 10 | searches opened per run |
| `X_MAX_POSTS_PER_DAY` | 150 | post cards read per day, all runs together |
| `X_POSTS_PER_SEARCH` / `X_PEOPLE_PER_SEARCH` | 25 / 20 | cards read per search |
| `X_QUERY_COOLDOWN_HOURS` | 12 | a search done this recently is skipped |
| `X_RESCRAPE_MAX_POSTS` | 10 | `--rescrape` searches again, reading only the top N of each |
| `X_PEOPLE_SEARCHES_PER_RUN` | 2 | People searches inside the 10 when a run does both |
| `X_RADAR_AI_BATCH` / `X_RADAR_MAX_ANALYSE` | 10 / 150 | posts per AI call / posts analysed per run (0 = no AI) |
| `X_MAX_PROFILES_PER_DAY` / `X_PROFILES_PER_RUN` | 40 / 15 | author profile pages opened per day / per run |
| `X_PROFILE_CACHE_DAYS` | 30 | a profile opened this recently is not opened again |
| `X_RADAR_MAX_LINK_CHECKS` / `X_RADAR_MAX_EXTRACT` | 60 / 200 | links checked per run / posts whose contacts and links are read per run |
| `X_PHONE_REGION` | IN | the country of numbers written without a +country code |
| `X_RADAR_MAX_ENRICH` / `X_RADAR_MAX_COMPANIES` | 50 / 10 | discoveries given a company per run / companies researched per run |
| `X_RADAR_RESEARCH_DAYS` | 30 | a company researched this recently (here or by `--company-intel`) is reused |
| `X_RADAR_RESCORE_DAYS` | 7 | posts first seen this recently are scored again each run |
| `X_RADAR_MIN_BUCKET_EMAIL` | act_now | lowest bucket whose confirmed openings get an email draft (with `--gmail-drafts`) |
| `X_RADAR_MAX_EMAILS_PER_RUN` | 5 | email drafts per run |
| `X_RADAR_MIN_BUCKET_LINKS` | watch | lowest bucket whose apply links go to `--apply-links` |
| `X_COMMENT_MODE` | review | `review`: you approve every reply; `auto`: after a week of review |
| `X_COMMENTS_PER_DAY` | 5 | replies posted in any 24 hours (5 at most) |
| `X_COMMENT_GAP_MIN` / `X_COMMENT_GAP_MAX` | 20 / 60 | minutes between two replies (20 at least) |
| `X_ENGAGE_MAX_AGE_HOURS` / `X_ENGAGE_AUTHOR_DAYS` | 48 / 30 | only posts this recent get a reply / one reply per author in this many days |
| `X_ENGAGE_MAX_POSTS` / `X_ENGAGE_DRAFTS` | 40 / 10 | posts the AI looks at per `--x-engage` / replies waiting for you at most |
| `X_ENGAGE_AI_JUDGE` | true | a second AI call checks each reply |
| `X_DIGEST_DAYS` | 1 | `--digest` covers the posts saved in the last N days |
| `X_KEEP_TEXT_DAYS` | 30 | post text is deleted after N days (contacts, links and scores are kept) |
| `X_RADAR_WHY_AI` | true | the AI writes "why it matters" from the facts (false = written by code) |
| `X_STOP_AFTER_KNOWN` | 3 | saved posts in a row that end a search |
| `X_DELAY_MIN` / `X_DELAY_MAX` | 3 / 8 | seconds between actions (random in between) |
| `X_SKIP_MEDIA` | true | don't load pictures and videos in the bot's run window: posts read faster, less data (captcha pages keep theirs; the `x_login.py` window loads everything) |
| `X_WARMUP_SCROLLS` | 3 | scrolls of the home feed before the searches, like a person opening X (0 = off; reads nothing) |
| `X_HEADLESS` | false | a visible window, so you can deal with a check if X shows one |
