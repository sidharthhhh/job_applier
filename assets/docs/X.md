[⬅ Back to README](../../README.md) · [All guides](README.md)

# 🐦 X Radar (being built)

X Radar finds hiring posts, people and startups on X for your profile. Like the LinkedIn bot, it uses a logged-in browser, not the X API. It is being built in phases; this page grows with each one.

**Built so far:** the X login, the search reader and the `--x-radar` command, which reads searches built from your profile and saves the posts and people it finds. Analysing posts with AI, scoring them and commenting come in the next phases.

## Run it

```shell
python main.py --profile myname --x-radar --preview-search   # every search and its URL; opens nothing
python main.py --profile myname --x-radar                    # post searches + People searches, within the caps
python main.py --profile myname --x-radar --jobs             # only hiring searches
python main.py --profile myname --x-radar --people           # only People searches
python main.py --profile myname --x-radar --rescrape         # search again now (ignores the 12 h cooldown), top 10 each
python main.py --profile myname --x-radar --status           # what's saved, today's caps, why posts were dropped
```

Check the searches with `--preview-search` first. One X run per profile at a time; a second one waits for the first.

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
```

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
| `X_STOP_AFTER_KNOWN` | 3 | saved posts in a row that end a search |
| `X_DELAY_MIN` / `X_DELAY_MAX` | 3 / 8 | seconds between actions (random in between) |
| `X_HEADLESS` | false | a visible window, so you can deal with a check if X shows one |
