# Contributing to Job Applier

Thanks for wanting to help job seekers! 💙 This guide gets you from zero to a merged pull request: how to set up a
safe local sandbox, how configuration works, the rules every change follows, and how review works.

By taking part you agree to the [Code of conduct](.github/CODE_OF_CONDUCT.md). Found a security problem? Please
report it privately as described in the [Security policy](.github/SECURITY.md), not in an issue.

---

## Ways to help

- 🐛 **Report a bug** or 💡 **suggest a feature** with the [issue forms](https://github.com/sidharthhhh/job_applier/issues/new/choose)
- 📖 **Improve the guides** in [`assets/docs/`](assets/docs/README.md): fixes, examples, clearer wording
- 🌍 **Add a job board** to Remote Radar (`engine/discovery/scraper/feed_fetcher.py`)
- 🧠 **Improve AI drafts or form answers** (`engine/ai/`), always with tests
- 🧪 **Add tests** for behaviour that isn't covered yet

Issues labelled `good first issue` are a good place to start. For anything bigger than a small fix, open an issue
first so we can agree on the approach before you spend time on it.

---

## Ground rules

These keep users safe and the code easy to work on. Pull requests that break them can't be merged.

1. **No personal data, ever.** Never commit `.env`, `profile.env` files, cookies, resumes, exports or logs, and never
   put a real person's name, email or phone number in code, tests, docs or screenshots. Use `example.com` addresses.
   `.gitignore` and the gitleaks scan in CI help, but they are a safety net, not a licence.
2. **Tests are hermetic.** No network, no real logins, no real AI calls and no real emails. Stub them (see
   [Writing tests](#writing-tests)).
3. **`engine/` never imports `personal/`.** `engine/` is the shared product code and is what gets packaged;
   `personal/` holds the bots that log in with a user's own accounts. CI checks the built package holds `engine/` only.
4. **Nothing about a job field is built in.** Search terms, title filters and keywords come from the user's profile
   (`YOUR_ROLE`, `TARGET_ROLE_KEYWORDS`, or a setting). Don't add DevOps-only (or any field-only) defaults.
5. **Log, don't print.** Use `log = get_logger(__name__)` from `engine/core/log.py`, so output is levelled, saved to
   the run's log file and has secrets masked. Ruff rejects `print()`.
6. **Automate responsibly.** We don't accept features that solve CAPTCHAs, get around a platform's blocks or rate
   limits, collect personal data that wasn't published for contact, or send bulk unsolicited email.

---

## Set up your development environment

**You need:** Python 3.12 or 3.13, Git, and Docker (for MongoDB) or a MongoDB you can reach. Windows, macOS and
Linux all work: [Getting started → Install the tools](assets/docs/GETTING_STARTED.md#1-install-the-tools) shows how
to install each one on your system, and [its troubleshooting table](assets/docs/GETTING_STARTED.md#-troubleshooting)
covers the usual snags.

```bash
# 1. Fork the repo on GitHub, then clone your fork
git clone https://github.com/<your-username>/job_applier.git
cd job_applier
git remote add upstream https://github.com/sidharthhhh/job_applier.git

# 2. Virtual environment and dependencies
python3 -m venv .venv                      # Windows: py -3.12 -m venv .venv
source .venv/bin/activate                  # Windows (PowerShell): .\.venv\Scripts\Activate.ps1
pip install -e .                           # the app + the `job-applier` command
pip install -r requirements-dev.txt        # pytest, ruff, mypy
python -m playwright install chromium      # browser for the scrapers and the browser tests (Linux: --with-deps)

# 3. MongoDB (skip if you already run one)
docker run -d --name mongodb -p 127.0.0.1:27017:27017 -v mongodb-data:/data/db --restart unless-stopped mongo:9.0

# 4. A safe sandbox: .env with DRY_RUN=true and a fake "dev" profile (never overwrites your files)
python scripts/dev_setup.py

# 5. Try it: nothing is sent
job-applier --profile dev --dry-run
job-applier --remote-radar --profile dev --dry-run
```

**Already use the app for your own job search?** Keep your real data apart from development: point
`JOB_APPLIER_HOME` at an empty folder before step 4, and every file (`.env`, `profiles/`, `session/`, `logs/`,
`exports/`) is read from and written there instead.

```bash
export JOB_APPLIER_HOME="$HOME/job-applier-dev"          # PowerShell: $env:JOB_APPLIER_HOME="$HOME/job-applier-dev"
python scripts/dev_setup.py
```

---

## How configuration works

Settings live in plain `.env`-style files. You only ever copy the examples; the real files are gitignored.

| File | Scope | What goes in it |
|---|---|---|
| `.env` (copy of [`.env.example`](.env.example)) | The whole install | AI provider keys, MongoDB URI, logging, default limits. It is also the **default person** when a command runs without `--profile`. |
| `profiles/<name>/profile.env` (copy of [the template](profiles/_template/profile.env.example)) | One person or job track | Identity and job titles (`YOUR_ROLE`), resume path, SMTP login, platform logins, Naukri screening answers, per-platform targeting |
| Shell environment | One run | Overrides both, e.g. `LOG_LEVEL=DEBUG` or `JOB_APPLIER_HOME` |

- **Order:** `.env` < `profile.env` < shell. A profile only has to set what differs.
- **People never mix:** a named profile never inherits identity, contact details, logins or search keywords from
  the root `.env`, which belongs to the default person. Shared infrastructure (AI keys, MongoDB URI) still does.
- **Databases:** each profile gets its own MongoDB database (`job_applier_<profile>`) unless it sets `MONGO_DB`.
  The dev profile uses `job_applier_dev`.
- **Created for you:** `session/` (saved logins), `logs/` and `exports/` appear on first use.

Every setting is documented in [`.env.example`](.env.example) and the [Profiles guide](assets/docs/PROFILES.md).
**Adding a setting?** Read it through `Config` (`Config.setting(...)` for install-wide values,
`Config.profile_setting(...)` for per-person ones), document it in `.env.example`, the profile template and the
matching guide, and add a test.

---

## Project layout

| Path | What lives there |
|---|---|
| `engine/` | Shared product code: config (`core/`), AI providers and guardrails (`ai/`), mail, Remote Radar (`discovery/`), Company Intel (`research/`), the CLI |
| `personal/` | Bots that use a user's own logins: LinkedIn, Wellfound, Naukri. Never imported by `engine/`, never packaged |
| `scripts/` | Login savers and `dev_setup.py` |
| `tests/` | The test suite (hermetic) |
| `assets/docs/` | The user guides |

The [Architecture guide](assets/docs/ARCHITECTURE.md) has the full picture.

---

## Checks: run them before you push

CI runs exactly these, on Python 3.12 and 3.13, plus a secret scan, a Dockerfile lint and an image build:

```bash
ruff check .        # lint: style, import order, likely bugs (config in pyproject.toml)
mypy                # type check
pytest              # the test suite
```

- Tests that need MongoDB use a throwaway database on `MONGO_TEST_URI` (default `mongodb://localhost:27017`) and
  **skip themselves** if it isn't reachable. The browser tests skip without Chromium.
- `ruff check . --fix` fixes import order and most style findings for you.

### Writing tests

- Use fake data only. The `candidate` fixture in `tests/conftest.py` gives a complete fake profile.
- Never depend on the developer's own `.env`: set every value the test needs (`monkeypatch.setattr(Config, ...)`),
  or write temporary files and point `JOB_APPLIER_HOME` at `tmp_path`.
- Monkeypatch a name **in the module where it is looked up**, e.g.
  `monkeypatch.setattr(engine.discovery.main, "fetch_all_remote_feeds", fake)`, not where it's defined.
- Stub the AI router and SMTP. A test must never send an email or call a real provider.

---

## Branches, commits and pull requests

**Every branch of this repository is protected:** only maintainers can push, and `main` changes only through a
pull request with green CI that a maintainer reviews and merges. You don't need write access. Work in your fork:

1. **Sync** your fork: `git fetch upstream`, `git switch main`, then `git merge --ff-only upstream/main`
2. **Branch** from `main` with a prefix: `feature/…`, `fix/…`, `docs/…` or `chore/…` (e.g. `fix/naukri-notice-period`)
3. **Commit** small, focused changes. Write the subject in the imperative (≤ 72 characters,
   e.g. `Fix notice-period answer for "15 days"`) and use the body to explain **why**.
4. **Push** to your fork and open a pull request **into `main`**. Fill in the template.
5. **CI runs** once a maintainer approves the workflow run (GitHub asks for this on every outside pull request).
   Every check must be green.
6. **Review:** the maintainer (see [`CODEOWNERS`](.github/CODEOWNERS)) reviews; please answer and resolve every
   conversation. Push fixes as new commits to the same branch.
7. **Merge:** the maintainer squashes or rebases it in (history stays linear). Thank you! 🎉

Keep pull requests to one logical change: a bug fix plus an unrelated refactor is easier to review as two.

---

## License

By contributing, you agree that your contributions are licensed under the project's [MIT License](LICENSE).
