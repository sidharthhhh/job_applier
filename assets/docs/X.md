[⬅ Back to README](../../README.md) · [All guides](README.md)

# 🐦 X Radar (being built)

X Radar finds hiring posts, people and startups on X for your profile. Like the LinkedIn bot, it uses a logged-in browser, not the X API. It is being built in phases; this page grows with each one.

**Available now: the X login (Phase 1).** Searching, saving and commenting come in the next phases.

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
