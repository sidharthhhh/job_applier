[⬅ Back to README](../../README.md) · [All guides](README.md)

# Docker & CI/CD

The production container, the Compose stack, scheduling, and the GitHub Actions pipeline.

## 🐳 Docker (Production)

The app ships as a hardened container image: the official Playwright base (Chromium + Xvfb) pinned to the same version as `requirements.txt`, multi-stage build, non-root user `pwuser` (uid 1001), and tini as PID 1. **No secrets or personal data are baked into the image.** `.env`, `profiles/`, `assets/` and login sessions are mounted at runtime (see `.dockerignore`).

### How it runs
| Piece | Where |
|---|---|
| MongoDB 9.0 | `mongo` service with authentication, a named volume, a healthcheck, and the port bound to `127.0.0.1` only |
| App | `app` service: one-off CLI runs (`docker compose run --rm app ...`) |
| Browser | Runs under a virtual display (Xvfb), so "visible" mode works headlessly. Naukri needs this. |
| Config & secrets | `./.env`, `./profiles`, `./assets` mounted **read-only** |
| Login sessions | `./session` (LinkedIn), `./session/wellfound`, `./session/naukri` |
| Output | `./exports` (Remote Radar CSVs) |

### One-time setup
```powershell
# 1. Database credentials go in .env (already added for you; alphanumeric only)
#    MONGO_ROOT_USERNAME=jobapplier
#    MONGO_ROOT_PASSWORD=<long random string>

# 2. Log in on your PC (needs a visible browser / OTP — cannot be done inside Docker)
python scripts/linkedin_login.py --profile sidharth
python scripts/naukri_login.py --profile sidharth
python scripts/wellfound_login.py --profile sidharth

# 3. Start the database
docker compose up -d mongo
```

### Run
Use the published image (`ghcr.io/sidharthhhh/job_applier:latest`), or build it locally with `docker compose build app`.
```powershell
docker compose run --rm app --help
docker compose run --rm app --profile sidharth --status
docker compose run --rm app --profile sidharth --k8s                                # LinkedIn
docker compose run --rm app --naukri --profile sidharth --apply-only --limit 20     # Naukri
docker compose run --rm app --wellfound --profile sidharth --apply-only             # Wellfound
docker compose run --rm app --remote-radar --profile sidharth --scrape-only         # Remote Radar
docker compose run --rm app python -m personal.naukri.main --profile sidharth --status  # any command
```
Every flag from the [usage guide](USAGE.md) works after `docker compose run --rm app`.

### Behaviour in Docker
- `NON_INTERACTIVE=true`: if a login session has expired, the run **stops with a clear message** instead of waiting for a manual login. Re-run the login command on your PC (step 2), then run again.
- LinkedIn uses a separate Linux browser profile (`chrome-profiles` volume), seeded from your `session/<profile>/cookies.json`. Your Windows Chrome profile is never touched.
- Docker's own logs rotate (10 MB × 5); each run's log file also lands in `./logs`. Memory is capped at 3 GB and CPU at 2 cores. `/dev/shm` is 1 GB for Chromium.

### Move your existing data into the Compose database
The Compose MongoDB starts empty. To copy your current data (from the old `mongodb` container on port 27017):
```powershell
docker compose up -d mongo
docker exec mongodb mongodump --archive=/tmp/backup.gz --gzip
docker cp mongodb:/tmp/backup.gz ./backup.gz
docker compose cp ./backup.gz mongo:/tmp/backup.gz
docker compose exec mongo sh -c 'mongorestore --username "$MONGO_INITDB_ROOT_USERNAME" --password "$MONGO_INITDB_ROOT_PASSWORD" --authenticationDatabase admin --archive=/tmp/backup.gz --gzip'
```
Running locally without Docker keeps using `mongodb://localhost:27017` from `.env`. The container's `MONGO_URI` is set by `compose.yaml`.

### Scheduling (daily runs)
The image is a batch job, so schedule it with your OS:
- **Windows Task Scheduler:** create a daily task that runs `docker compose -f C:\path\to\job_applier\compose.yaml run --rm app --naukri --profile sidharth --apply-only`
- **Linux cron:** `0 9 * * * cd /opt/job_applier && docker compose run --rm app --naukri --profile sidharth --apply-only >> run.log 2>&1`


## ⚙️ CI/CD (GitHub Actions)

| Workflow | Trigger | What it does |
|---|---|---|
| **CI** (`.github/workflows/ci.yml`) | Push to `feature/**`, `fix/**`, PRs to `main`, manual | 1. **gitleaks** secret scan of the full history<br>2. **ruff** lint + **mypy** type check + smoke test of every entry point + **pytest** (with a throwaway MongoDB service for the duplicate-email guard) on Python 3.12 & 3.13<br>3. **hadolint** Dockerfile lint<br>4. Image build (BuildKit + GitHub cache) + smoke tests: CLI starts, runs as non-root, Chromium launches headless & headed, **no secrets/personal files in the image**<br>5. **Trivy** CVE scan, uploaded to GitHub Security. Fails on fixable CRITICAL vulnerabilities. |
| **Release** (`.github/workflows/release.yml`) | Push to `main`, tags `v*.*.*`, manual | Runs CI as a gate, then builds and pushes to **GHCR** with tags (`latest`, `main`, `sha-xxxx`, semver), attaches **SBOM + SLSA provenance**, and **signs the image with cosign** (keyless, GitHub OIDC). |
| **Dependabot** (`.github/dependabot.yml`) | Weekly | Grouped update PRs for pip, the Docker base image, Compose images and GitHub Actions |

Supply-chain hardening: every action is pinned to a full commit SHA, workflow permissions are least-privilege (`contents: read` by default), and nothing personal ever reaches CI (all tests use fake data).

**Release a version:**
```powershell
git tag v1.0.0
git push origin v1.0.0      # → ghcr.io/sidharthhhh/job_applier:1.0.0, :1.0, :1, :latest
```

**Verify an image signature:**
```bash
cosign verify ghcr.io/sidharthhhh/job_applier:latest \
  --certificate-identity-regexp "https://github.com/sidharthhhh/job_applier/.github/workflows/release.yml@.*" \
  --certificate-oidc-issuer https://token.actions.githubusercontent.com
```

**Run the checks locally:**
```powershell
pip install -r requirements-dev.txt
pip install -e .
ruff check .
mypy
pytest
```

> `playwright` in `requirements.txt` is the single source of truth for the Docker base image: CI/CD passes it as `--build-arg PLAYWRIGHT_VERSION`, so Dependabot bumps just work. For local builds keep the Dockerfile default `ARG PLAYWRIGHT_VERSION` in sync. If it lags, the build stops with a clear message.
