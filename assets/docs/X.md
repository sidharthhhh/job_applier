[⬅ Back to README](../../README.md) · [All guides](README.md)

# 🐦 X Radar (being built)

X Radar finds hiring posts, people and startups on X for your profile. Like the LinkedIn bot, it uses a logged-in browser, not the X API. It is being built in phases; this page grows with each one.

**Built so far:** the X login (Phase 1) and the search reader (Phase 2). The `--x-radar` command that runs searches built from your profile comes in Phase 3; analysing, scoring and commenting come after.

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
| `X_RESCRAPE_MAX_POSTS` | 10 | `--rescrape` (Phase 3) searches again, reading only the top N of each |
| `X_STOP_AFTER_KNOWN` | 3 | saved posts in a row that end a search |
| `X_DELAY_MIN` / `X_DELAY_MAX` | 3 / 8 | seconds between actions (random in between) |
| `X_HEADLESS` | false | a visible window, so you can deal with a check if X shows one |
