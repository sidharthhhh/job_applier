[⬅ Back to README](../../README.md) · [All guides](README.md)

# Getting started

From a fresh checkout to your first safe run.

## 🛠️ Prerequisites

1. **Python 3.12+**
2. **MongoDB:** local at `mongodb://localhost:27017` (e.g. `docker run -d --name mongodb -p 27017:27017 mongo:9.0`), MongoDB Atlas, or the bundled `compose.yaml`. Databases and collections are created automatically.
3. **Playwright Chromium:** `python -m playwright install chromium`. Rerun it whenever the Playwright version in `requirements.txt` changes.
4. **AI provider (at least one):**
   - **Google Gemini:** API key from [Google AI Studio](https://aistudio.google.com/).
   - **AWS Bedrock:** a Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`) with model access.
   - **GroqCloud / xAI:** a Groq key (`gsk_...`) or an xAI Grok key.
   - **Claude / ChatGPT:** an Anthropic (`ANTHROPIC_API_KEY`) or OpenAI (`OPENAI_API_KEY`) key, switched on with `ENABLE_CLAUDE` / `ENABLE_OPENAI`.
   - **Ollama:** a local instance, e.g. `ollama run gemma3:27b`.
   - **No key at all:** assisted mode uses your ChatGPT / Claude / Gemini account by copy-paste (see [No API key? Start here](AI_PROVIDERS.md#-no-api-key-start-here)).
5. **Gmail SMTP App Password:** a 16-character App Password from [Google App Passwords](https://myaccount.google.com/apppasswords).
6. *(Optional)* **Docker** for the containerised setup.


## ⚡ Quickstart

### 1. Installation

```powershell
git clone https://github.com/sidharthhhh/job_applier.git
cd job_applier

python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Windows (PowerShell)
# source .venv/bin/activate           # Linux / macOS

pip install -e .                      # pinned requirements + the `job-applier` command
python -m playwright install chromium
```

`job-applier` is the same command as `python main.py`: every example in this README works with either (`job-applier --wellfound --profile myname --status`). Already have a checkout? Run `pip install -e .` once after pulling. Your settings and data (`.env`, `profiles/`, sessions, `exports/`, `assets/`) are read from this folder, whatever folder you run the command from. To keep them somewhere else, set `JOB_APPLIER_HOME` in your shell (e.g. `$env:JOB_APPLIER_HOME="D:/job-data"`); relative paths such as `RESUME_PATH=assets/resume.pdf` then mean inside that folder.

### 2. Configure

```powershell
copy .env.example .env                                     # shared settings: AI keys, MongoDB, defaults
mkdir profiles\myname
copy profiles\_template\profile.env.example profiles\myname\profile.env   # your identity, roles, SMTP, screening answers
copy C:\path\to\your_resume.pdf assets\resume.pdf          # RESUME_PATH=assets/resume.pdf (each profile can name its own file)
```
Run every command with `--profile myname`. If you leave out `--profile`, the root `.env` is used as the default profile.

In your profile, set at least `YOUR_NAME`, `YOUR_ROLE` (your job titles, e.g. `Data Analyst | Support Specialist`), `SMTP_EMAIL` and `SMTP_PASSWORD`. Search terms and filters for every platform are derived from `YOUR_ROLE`. Naukri auto-apply also needs the screening answers (see [Candidate Profile Setup](PROFILES.md)); everything else in the template is optional.

**No other folders to create.** `session/` (saved logins), `logs/` and `exports/` are created automatically the first time a login is saved or a run writes output, and MongoDB creates its databases on first use.

### 3. First run (safe)

```powershell
python main.py --profile myname --test-smtp     # check your Gmail login works
python main.py --profile myname --dry-run       # LinkedIn preview: nothing is sent
```


## 🔑 One-Time Login Session Setup

Saved session cookies allow the automator to run completely headlessly without re-prompting for logins or 2FA. Every login is saved under `session/` (created by the first login you save), one set per profile. To log a profile out, delete its files there; run the login script again to save a fresh login.

### LinkedIn Session
```powershell
# For default profile:
python scripts/linkedin_login.py

# For a specific profile:
python scripts/linkedin_login.py --profile devops
```
*Saved to `session/cookies.json` (default profile) or `session/<profile>/`, together with that profile's browser data (`chrome_profile/`).*

### Wellfound Session
```powershell
# For default profile:
python scripts/wellfound_login.py

# For a specific profile:
python scripts/wellfound_login.py --profile devops
```
*A browser will open. Log in to your account, verify the feed loads, then press **Enter** in your terminal. Cookies are saved to `session/wellfound/wf_cookies_<profile>.json`.*

### Naukri Session
```powershell
python scripts/naukri_login.py                     # default profile
python scripts/naukri_login.py --profile devops    # specific profile
```
*A visible Chrome opens on the Naukri login page. Log in (OTP if asked); cookies are saved automatically to `session/naukri/naukri_cookies_<profile>.json`.*

Remote Radar and Company Intel need no login (public job APIs and websites).
