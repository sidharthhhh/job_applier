## What does this change?

<!-- One or two sentences. Link the issue it closes, e.g. "Closes #12". -->

## Why?

<!-- The problem it solves, or the behaviour it fixes. -->

## How was it tested?

<!-- New or updated tests, and any manual check (always with --dry-run and the dev profile). -->

## Checklist

- [ ] `ruff check .`, `mypy` and `pytest` pass locally
- [ ] Tests use fake data only: no network, no real logins, AI calls or emails
- [ ] No personal data or secrets in the code, tests, docs or screenshots (`.env`, `profile.env`, cookies, resumes, logs)
- [ ] `engine/` does not import `personal/`
- [ ] Nothing about a particular job field is hard-coded: defaults come from the profile
- [ ] New settings are documented in `.env.example`, `profiles/_template/profile.env.example` and the guide in `assets/docs/`
