[⬅ Back to README](../../README.md) · [All guides](README.md)

# Getting started

From nothing to your first safe run on **Windows, macOS or Linux**, in about 20 minutes. Every step says what to
type on each system; after step 2 the commands are the same everywhere.

**Contents:** [What you need](#-what-you-need) · [1. Install the tools](#1-install-the-tools) ·
[2. Get the code](#2-get-the-code) · [3. Start MongoDB](#3-start-mongodb) · [4. Your settings](#4-your-settings) ·
[5. First safe run](#5-first-safe-run) · [6. Save your logins](#6-save-your-logins) · [Every day](#-every-day) ·
[Updating](#-updating) · [Troubleshooting](#-troubleshooting)

---

## ✅ What you need

| | What | Why |
|---|---|---|
| 🐍 | **Python 3.12 or 3.13** | Runs the app. These two versions are tested; newer ones may fail to install some packages. |
| 🌿 | **Git** | Downloads the code and its updates |
| 🗄️ | **MongoDB** | Remembers jobs, applications and every email sent. Easiest with **Docker**; a free MongoDB Atlas cluster or a native install also work. |
| 🌐 | **Google Chrome** *(recommended)* | LinkedIn and Naukri use your installed Chrome when they find it, and Playwright's Chromium otherwise |
| ✉️ | **A Gmail App Password** | Sends your emails. Needs 2-Step Verification on your Google account; create it at [App Passwords](https://myaccount.google.com/apppasswords). |
| 🤖 | **One AI key, or none** | [Gemini's key is free](https://aistudio.google.com/apikey). No key at all? See [No API key? Start here](AI_PROVIDERS.md#-no-api-key-start-here). |
| 🖥️ | **A screen, once** | Saving a login opens a browser window for you to sign in. Servers without a screen: see [Docker](DOCKER_AND_CI.md). |

---

## 1. Install the tools

Pick your system. Already have Python 3.12/3.13, Git and Docker? Skip to [step 2](#2-get-the-code).

<details open>
<summary><b>🪟 Windows 10 / 11</b></summary>

Open **PowerShell** (or Windows Terminal) and run:

```powershell
winget install -e --id Python.Python.3.12
winget install -e --id Git.Git
winget install -e --id Docker.DockerDesktop     # for MongoDB (or use Atlas / a native install, see step 3)
winget install -e --id Google.Chrome            # optional, recommended
```

Then **close and reopen PowerShell** so it finds the new programs, and **start Docker Desktop** once from the Start
menu. Check:

```powershell
py -3.12 --version       # Python 3.12.x
git --version
docker --version
```

Use PowerShell or Windows Terminal for every command in these guides; the old `cmd` window doesn't understand the
`# comments` at the end of lines.

</details>

<details>
<summary><b>🍎 macOS</b></summary>

With [Homebrew](https://brew.sh) (install it first if `brew --version` doesn't work):

```bash
brew install python@3.12 git
python3.12 --version     # Python 3.12.x
```

For MongoDB, either install [Docker Desktop for Mac](https://www.docker.com/products/docker-desktop/) and start it
once, or skip Docker and install MongoDB itself in [step 3](#3-start-mongodb). Install
[Google Chrome](https://www.google.com/chrome/) too if you don't have it (optional, recommended).

`git` asks to install the Command Line Developer Tools the first time: accept, or run `xcode-select --install`.

</details>

<details>
<summary><b>🐧 Linux</b></summary>

**Ubuntu 24.04+ / Debian 13+** (their `python3` is already 3.12 or newer):

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git
python3 --version        # must say 3.12 or 3.13
```

**Fedora:**

```bash
sudo dnf install -y python3.12 git
python3.12 --version
```

**Older distribution, or a Python that is too old or too new** (e.g. Ubuntu 22.04 ships 3.10)? Install 3.12 next to
it with [uv](https://docs.astral.sh/uv/), without touching the system Python:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # then open a new terminal
uv python install 3.12
```

and in step 2 create the environment with `uv venv --python 3.12 --seed .venv` instead of `python3 -m venv .venv`.

**Docker** (for MongoDB): install Docker Engine from the [official guide for your
distribution](https://docs.docker.com/engine/install/), then let your user run it without `sudo`:

```bash
sudo usermod -aG docker $USER      # then log out and back in
docker run --rm hello-world        # check
```

**Google Chrome** is optional: on x86-64 install it from [google.com/chrome](https://www.google.com/chrome/); on ARM
machines the app uses Playwright's Chromium.

</details>

---

## 2. Get the code

Download the project, create a private Python environment for it (`.venv`), and install.

**macOS / Linux**

```bash
git clone https://github.com/sidharthhhh/job_applier.git
cd job_applier
python3.12 -m venv .venv          # or: python3 -m venv .venv   (if python3 --version shows 3.12 or 3.13)
source .venv/bin/activate         # your prompt now starts with (.venv)
python -m pip install --upgrade pip
pip install -e .                  # the app + the `job-applier` command
```

Then the browser:

```bash
python -m playwright install chromium               # macOS
python -m playwright install --with-deps chromium   # Linux: also installs the system libraries Chromium needs (asks for sudo)
```

**Windows (PowerShell)**

```powershell
git clone https://github.com/sidharthhhh/job_applier.git
cd job_applier
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1      # your prompt now starts with (.venv)
python -m pip install --upgrade pip
pip install -e .                  # the app + the `job-applier` command
python -m playwright install chromium
```

If PowerShell says *running scripts is disabled on this system*, allow local scripts once and activate again:
`Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`. (In `cmd` the activate command is `.venv\Scripts\activate.bat`;
in Git Bash it is `source .venv/Scripts/activate`.)

**Check it worked:**

```shell
job-applier --help
```

> 💡 Once `(.venv)` is active, `python` and `pip` mean the project's own Python on every system, so every
> command from here on is identical on Windows, macOS and Linux. `job-applier` is the same command as
> `python main.py`; the guides use both.

---

## 3. Start MongoDB

Pick **one**. Databases and collections are created automatically on first use.

**A. Docker (any system, recommended):**

```shell
docker run -d --name mongodb -p 127.0.0.1:27017:27017 -v mongodb-data:/data/db --restart unless-stopped mongo:9.0
```

This keeps your data in the `mongodb-data` volume (it survives restarts and container updates), starts again with
Docker, and only listens on your own computer (`127.0.0.1`), which matters on Linux servers, where Docker's
published ports bypass the firewall. The default `MONGO_URI=mongodb://localhost:27017` in `.env` already points
here.

**B. MongoDB installed natively:**

| System | How |
|---|---|
| Windows | The [MongoDB Community Server](https://www.mongodb.com/try/download/community) installer. Keep "Install MongoD as a Service" ticked. |
| macOS | `brew tap mongodb/brew && brew install mongodb-community && brew services start mongodb-community` |
| Linux | Follow [MongoDB's guide for your distribution](https://www.mongodb.com/docs/manual/administration/install-on-linux/), then `sudo systemctl enable --now mongod` |

**C. MongoDB Atlas (cloud, free tier):** create a free cluster at [mongodb.com/atlas](https://www.mongodb.com/atlas),
allow your IP address, and put its connection string in `.env` in step 4:
`MONGO_URI=mongodb+srv://<user>:<password>@<cluster>.mongodb.net/`.

---

## 4. Your settings

You create two files from the examples (both are gitignored, so they never leave your computer) and add your
resume. Use any profile name instead of `myname`; it becomes your `--profile`.

**macOS / Linux**

```bash
cp .env.example .env                                          # shared settings: AI keys, MongoDB, limits
mkdir -p profiles/myname
cp profiles/_template/profile.env.example profiles/myname/profile.env   # you: roles, email login, answers
cp ~/Documents/resume.pdf assets/resume.pdf                   # your resume (any path to your PDF)
chmod 600 .env profiles/myname/profile.env                    # they hold passwords: readable only by you
```

**Windows (PowerShell)**

```powershell
copy .env.example .env                                        # shared settings: AI keys, MongoDB, limits
mkdir profiles\myname
copy profiles\_template\profile.env.example profiles\myname\profile.env   # you: roles, email login, answers
copy "$HOME\Documents\resume.pdf" assets\resume.pdf           # your resume (any path to your PDF)
```

Now open the two files in a plain-text editor: VS Code (`code .`), Notepad (`notepad .env`) or nano
(`nano .env`). Avoid Word and TextEdit, which can turn `"` into curly quotes. On macOS, Finder hides files that
start with a dot; press `Cmd + Shift + .` to show them.

**In `profiles/myname/profile.env`, set at least:**

| Setting | Example |
|---|---|
| `YOUR_NAME` | `Asha Verma` |
| `YOUR_ROLE` | `Data Analyst \| Business Analyst` (your job titles; every platform searches and filters for these) |
| `SMTP_EMAIL` | `you@gmail.com` |
| `SMTP_PASSWORD` | the 16-character Gmail App Password |

**In `.env`, add your AI key**, e.g. `GEMINI_API_KEY=...` (and `AI_PROVIDER=gemini`), or set up
[a provider of your choice](AI_PROVIDERS.md). Everything else has a sensible default.

- The resume is read from `RESUME_PATH` (default `assets/resume.pdf`). To use a file somewhere else, give its full
  path; on Windows write it with forward slashes: `RESUME_PATH=C:/Users/you/Documents/resume.pdf`.
- Naukri auto-apply also needs your screening answers (CTC, notice period, qualification, location). See
  [Profiles](PROFILES.md).
- **No other folders to create.** `session/` (saved logins), `logs/` and `exports/` appear the first time they're
  needed.
- **Your data elsewhere?** Everything above is read from the project folder. To keep `.env`, `profiles/`,
  `session/`, `logs/` and `exports/` in another folder, set `JOB_APPLIER_HOME` to it (`export
  JOB_APPLIER_HOME=~/job-data` on macOS/Linux, `$env:JOB_APPLIER_HOME="D:/job-data"` in PowerShell). Relative paths
  such as `RESUME_PATH=assets/resume.pdf` then mean inside that folder.

---

## 5. First safe run

Nothing is sent or applied in these:

```shell
job-applier --profile myname --test-smtp                    # checks your Gmail login
job-applier --remote-radar --profile myname --dry-run       # finds remote jobs for your roles; no login needed
```

`--dry-run` works on every platform: it shows exactly what would be sent or applied, and sends nothing. If you
leave out `--profile`, the root `.env` is used as the default person.

---

## 6. Save your logins

LinkedIn, Wellfound and Naukri need you to sign in **once** per profile. Each command opens a browser window: sign
in there (with OTP or 2FA if asked), and the login is saved under `session/` so later runs work without you.
Remote Radar and Company Intel need no login.

```shell
python scripts/linkedin_login.py --profile myname     # saved to session/myname/ (cookies + browser data)
python scripts/wellfound_login.py --profile myname    # sends WELLFOUND_EMAIL/PASSWORD, you finish any captcha/code; saved to session/wellfound/
python scripts/naukri_login.py --profile myname       # saved automatically to session/naukri/
```

Leave out `--profile` to save the default person's login. To log a profile out, delete its files under `session/`;
run the command again when a login expires.

Then preview each platform:

```shell
job-applier --profile myname --dry-run                 # LinkedIn
job-applier --wellfound --profile myname --dry-run
job-applier --naukri --profile myname --dry-run
```

🎉 **You're set up.** When the previews look right, run the same commands without `--dry-run`. The
[usage guide](USAGE.md) has every command and a daily routine; each platform has its own guide.

---

## 📅 Every day

In each new terminal, go to the project and activate its environment first:

```bash
cd job_applier && source .venv/bin/activate          # macOS / Linux
```

```powershell
cd job_applier; .\.venv\Scripts\Activate.ps1         # Windows (PowerShell)
```

MongoDB in Docker starts with Docker Desktop (or the Docker service on Linux). If it isn't running:
`docker start mongodb`.

---

## 🔄 Updating

```shell
git pull
pip install -e .                       # picks up new or updated dependencies
python -m playwright install chromium  # when the Playwright version changed (Linux: add --with-deps)
```

Your `.env`, profiles, logins and history are untouched by updates. New settings appear in `.env.example` and the
profile template; [What's new](CHANGELOG.md) lists changes that need your attention.

---

## 🩺 Troubleshooting

| System | Problem | Fix |
|---|---|---|
| Windows | `python` opens the Microsoft Store, or isn't found | Use `py -3.12`, or turn off the `python.exe` aliases in *Settings → Apps → Advanced app settings → App execution aliases* |
| Windows | *running scripts is disabled on this system* | `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, then activate again |
| macOS | `xcrun: error: invalid active developer path` | `xcode-select --install` |
| macOS | `CERTIFICATE_VERIFY_FAILED` (Python from python.org) | Run *Install Certificates.command* in your `/Applications/Python 3.12/` folder |
| Linux | `error: externally-managed-environment` | You're outside the project environment: `source .venv/bin/activate` first |
| Linux | `ensurepip is not available` when creating `.venv` | `sudo apt install python3-venv` (or `python3.12-venv`) |
| Linux | Chromium: *Host system is missing dependencies* | `python -m playwright install-deps chromium` |
| Linux | `permission denied … docker.sock` | `sudo usermod -aG docker $USER`, then log out and back in |
| Any | `job-applier: command not found` | Activate `.venv` (step 2), or run `python main.py` from the project folder |
| Any | A package fails to build during `pip install` | Use Python 3.12 or 3.13 (see step 1) |
| Any | `ServerSelectionTimeoutError … localhost:27017` | MongoDB isn't running: `docker start mongodb` (or start the service) |
| Any | Gmail `535 Username and Password not accepted` | Use an [App Password](https://myaccount.google.com/apppasswords), not your normal password; check with `--test-smtp` |
| Any | A login window says the session expired | Run that platform's login command from [step 6](#6-save-your-logins) again |

Still stuck? [Open an issue](https://github.com/sidharthhhh/job_applier/issues/new/choose) with your system,
Python version and the log from `logs/` (remove passwords and personal data first).
