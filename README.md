<div align="center">

# 🚀 Job Applier

### Your AI co-pilot for the job hunt

**It finds jobs that fit *you*, applies for you, and writes the cold emails: on LinkedIn, Wellfound, Naukri and 8 remote job boards.**

[![CI](https://github.com/sidharthhhh/job_applier/actions/workflows/ci.yml/badge.svg)](https://github.com/sidharthhhh/job_applier/actions/workflows/ci.yml)
[![Release](https://github.com/sidharthhhh/job_applier/actions/workflows/release.yml/badge.svg)](https://github.com/sidharthhhh/job_applier/actions/workflows/release.yml)
![Python](https://img.shields.io/badge/python-3.12%20%7C%203.13-blue)
![License](https://img.shields.io/badge/license-MIT-green)
[![GitHub stars](https://img.shields.io/github/stars/sidharthhhh/job_applier?style=social)](https://github.com/sidharthhhh/job_applier)

**[⚡ Quick start](#-quick-start)** · **[🧭 What it does](#-what-it-does)** · **[🎮 Commands](#-everyday-commands)** · **[📚 Guides](#-guides)** · **[💙 Our story](assets/DEVELOPER_VISION.md)**

</div>

> 💙 **Built by job seekers, for job seekers.** Read our story, our vision, and a note to organisations in the **[Developer Vision](assets/DEVELOPER_VISION.md)**.
> Feedback and ideas: **[swayam1044@gmail.com](mailto:swayam1044@gmail.com?subject=Job%20Applier%20feedback)** · If this helps you, please **⭐ star the repo**!

---

## 💡 Why Job Applier?

Job hunting turns into a second full-time job: the same searches every morning, the same forms, the same "I came across your post…" email typed forty times. **Job Applier does the repetitive part, so your energy goes into interviews.**

- 🎯 **Works for any field.** Tell it your job titles (`YOUR_ROLE=Data Analyst | Support Specialist`) and every platform searches and filters for exactly those. Nothing about DevOps, sales or any other field is built in.
- ✍️ **Emails that sound like you.** Each cold email is written from the job post and your profile, names where the job was seen, and attaches your resume.
- 🧠 **Six AI providers, or none.** Bedrock, Gemini, Claude, ChatGPT, Groq/Grok and Ollama in an automatic fallback chain. No API key? Use your own ChatGPT, Claude or Gemini account by copy-paste.
- 🛡️ **Never emails the same person twice.** One guard checks every platform's and every profile's history before anything is sent.
- ✅ **Truthful applications.** Forms are filled from your profile. A question it can't answer truthfully is left blank, never guessed.
- 👥 **One install, many people.** Each profile has its own roles, resume, logins and history: help a friend, or run two job tracks of your own.
- 🔒 **Your data stays with you.** Keys, logins, resumes and history live on your machine. Only the emails and applications you send leave it, plus the prompts sent to the AI you pick (none at all with local Ollama).
- 🧪 **Safe to try.** Every platform has `--dry-run`: see exactly what would happen, with nothing sent.

---

## 🧭 What it does

| | Platform | What happens | Run it | Guide |
|---|---|---|---|---|
| 💼 | **LinkedIn** | Scans recruiters' hiring posts → finds their emails → AI-written cold email with your resume | `job-applier` | [LinkedIn](assets/docs/LINKEDIN.md) |
| 🌱 | **Wellfound** | Startup jobs for your roles only → native auto-apply with an AI intro note → recruiter email | `job-applier --wellfound` | [Wellfound](assets/docs/WELLFOUND.md) |
| 🇮🇳 | **Naukri** | Native 1-click apply that answers screening questions from your profile → recruiter email | `job-applier --naukri` | [Naukri](assets/docs/NAUKRI.md) |
| 🌍 | **Remote Radar** | Worldwide remote and contract jobs from 8 public job boards → CSV of apply links + emails | `job-applier --remote-radar` | [Remote Radar](assets/docs/REMOTE_RADAR.md) |
| 🏢 | **Company Intel** | Researches companies (YC, Wellfound, job boards): founders, public emails, funding, open jobs → outreach you approve | `job-applier --company-intel` | [Company Intel](assets/docs/COMPANY_INTEL.md) |
| 🤝 | **Referral Radar** | Who you know at the companies with openings for you (your LinkedIn connections export, your own list of alumni and ex-colleagues, authors of hiring posts, your GitHub network) → the 2 best people to ask at each, scored, with a short message you send yourself; where you know nobody, LinkedIn searches for 2nd-degree people and an intro asked of your mutual connection | `job-applier --referrals` | [Referral Radar](assets/docs/REFERRALS.md) |
| 🐦 | **X Radar** | Hiring posts, founders and startups from X search (separate account) → AI analysis, scores, email drafts, replies you approve, daily digest | `python main.py --x-radar` | [X Radar](assets/docs/X.md) |
| 🔭 | **Tech Trends** | What tech talked about in the last 2 weeks (skills, AI, startups, funding, economy) from public sources → report, companies for Company Intel, extra X and LinkedIn searches | `python main.py --tech-trends` | [Tech Trends](assets/docs/TECH_TRENDS.md) |
| 📊 | **X Trends** | What goes viral on X (separate account): which kinds of post, formats, topics and terms people engage with most, and whether they share, save or discuss them | `python main.py --x-trends` | [X Trends](assets/docs/X.md#x-trends-what-goes-viral---x-trends) |

```mermaid
flowchart LR
    P["👤 Your profile<br/>titles · skills · resume"] --> F["🔎 Find<br/>LinkedIn · Wellfound · Naukri<br/>8 job boards · YC"]
    F --> M["🎯 Match<br/>your titles · experience · remote"]
    M --> A["📝 Apply<br/>Wellfound · Naukri"]
    M --> E["✉️ Email<br/>AI draft · guardrails · no repeats"]
    A --> H[("🗄️ Your history<br/>MongoDB")]
    E --> H
```

---

## ⚡ Quick start

Works on **Windows, macOS and Linux**. **You need:** Python 3.12 or 3.13, Git, MongoDB (one Docker command below, or a free Atlas cluster), a Gmail [App Password](https://myaccount.google.com/apppasswords), and one AI key ([Gemini's is free](https://aistudio.google.com/apikey)) or none at all. New to these? **[Getting started](assets/docs/GETTING_STARTED.md)** shows how to install each one on your system.

**1. Install** (macOS / Linux)

```bash
git clone https://github.com/sidharthhhh/job_applier.git && cd job_applier
python3 --version                            # needs 3.12 or 3.13 (otherwise use python3.12 below)
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
python -m playwright install chromium        # Linux: add --with-deps
```

**1. Install** (Windows, PowerShell)

```powershell
git clone https://github.com/sidharthhhh/job_applier.git; cd job_applier
py -3.12 -m venv .venv; .\.venv\Scripts\Activate.ps1
pip install -e .
python -m playwright install chromium
```

**2. Start MongoDB** (any system, with Docker)

```shell
docker run -d --name mongodb -p 127.0.0.1:27017:27017 -v mongodb-data:/data/db --restart unless-stopped mongo:9.0
```

**3. Your settings, your profile, your resume**

```bash
cp .env.example .env                       # Windows: copy .env.example .env
mkdir -p profiles/myname                   # Windows: mkdir profiles\myname
cp profiles/_template/profile.env.example profiles/myname/profile.env
cp ~/Documents/resume.pdf assets/resume.pdf
```

In `profiles/myname/profile.env`, set at least `YOUR_NAME`, `YOUR_ROLE` (your job titles), `SMTP_EMAIL` and `SMTP_PASSWORD`; put your AI key in `.env`.

**4. Check your email login, then preview: nothing is sent**

```shell
job-applier --profile myname --test-smtp
job-applier --remote-radar --profile myname --dry-run
```

For LinkedIn, Wellfound and Naukri, save each login once (a browser window opens): `python scripts/linkedin_login.py --profile myname`, likewise `wellfound_login.py` and `naukri_login.py`. Folders like `session/`, `logs/` and `exports/` are created for you.

👉 The full walkthrough is in **[Getting started](assets/docs/GETTING_STARTED.md)**.

---

## 🎮 Everyday commands

| I want to… | Command |
|---|---|
| Preview a LinkedIn run (nothing sent) | `job-applier --profile myname --dry-run` |
| Find hiring posts and email recruiters | `job-applier --profile myname` |
| Apply to startup jobs on Wellfound | `job-applier --wellfound --profile myname` |
| Apply on Naukri (up to 20 jobs) | `job-applier --naukri --profile myname --limit 20` |
| Get worldwide remote / contract jobs as a CSV | `job-applier --remote-radar --profile myname` |
| Research companies and their founders | `job-applier --company-intel --profile myname --source all` |
| Apply on company career sites (Workday, Greenhouse, Lever, BambooHR, Zoho Recruit, others) | `job-applier --ats-apply --profile myname --dry-run`, then without `--dry-run` |
| Apply to one career-site job link | `job-applier --ats-apply --profile myname --job-url "<link>"` |
| List the career-site accounts the bot made (no passwords) | `job-applier --ats-accounts --profile myname` |
| Find who can refer you at companies hiring for you | `job-applier --import-connections Connections.csv --profile myname`, then `job-applier --referrals --profile myname` |
| Draft → review → send founder outreach | `--company-intel --outreach`, then `--outreach --review`, then `--outreach --send` |
| Get the apply links (job boards, forms) from LinkedIn posts, checked | `job-applier --profile myname --apply-links` |
| Find the email a person shows on their LinkedIn profile | `job-applier --profile myname --find-email https://www.linkedin.com/in/jane-doe` |
| Put emails in Gmail Drafts to edit, then send them | add `--gmail-drafts` to any run, then `job-applier --profile myname --send-drafts` |
| Use my ChatGPT / Claude / Gemini instead of an API key | `job-applier --profile myname --ai assisted --dry-run` |
| See what's queued, applied and sent | add `--status` to any platform |
| See every flag | `job-applier --help` |

`job-applier` and `python main.py` are the same command. More in the **[usage guide & cheat sheet](assets/docs/USAGE.md)**.

---

## 📚 Guides

| Set up | Use | Go deeper |
|---|---|---|
| 🚀 [Getting started](assets/docs/GETTING_STARTED.md) | ⚡ [Usage & cheat sheet](assets/docs/USAGE.md) | 🐳 [Docker & CI/CD](assets/docs/DOCKER_AND_CI.md) |
| 👤 [Profiles](assets/docs/PROFILES.md) | 💼 [LinkedIn](assets/docs/LINKEDIN.md) · 🌱 [Wellfound](assets/docs/WELLFOUND.md) | 🧩 [Architecture](assets/docs/ARCHITECTURE.md) |
| 🤖 [AI providers](assets/docs/AI_PROVIDERS.md) | 🇮🇳 [Naukri](assets/docs/NAUKRI.md) · 🌍 [Remote Radar](assets/docs/REMOTE_RADAR.md) | 🔒 [Security & privacy](assets/docs/SECURITY_AND_PRIVACY.md) |
| | 🏢 [Company Intel](assets/docs/COMPANY_INTEL.md) · 🤝 [Referral Radar](assets/docs/REFERRALS.md) · 🐦 [X Radar](assets/docs/X.md) · 🔭 [Tech Trends](assets/docs/TECH_TRENDS.md) | 🆕 [What's new](assets/docs/CHANGELOG.md) |

---

## 🔒 Safe by design

- **Limits built in:** daily caps on applications and emails, human-like delays, and `--dry-run` everywhere.
- **No repeats, ever:** if the send history can't be checked, nothing is sent.
- **Secrets stay local:** `.env`, profiles, logins and resumes are gitignored and kept out of the Docker image, and passwords and keys are masked in logs.
- **AI guardrails:** job posts and websites can't steer the AI, and unsafe AI output (secrets, placeholders, stray contact details) never reaches an email or a form.

Details in **[Security & privacy](assets/docs/SECURITY_AND_PRIVACY.md)**.

> ⚖️ **Use it responsibly.** You run this with your own accounts, so follow each site's terms of service and email laws (CAN-SPAM, GDPR, India's DPDP). Send personalised, relevant messages only, and honour every request to stop.

---

## 🤝 Contributing

Contributions are welcome, from a typo fix to a new job board! Fork the repo, branch from `main` and open a pull request. One command sets up a safe sandbox: a `.env` in preview mode and a fake `dev` profile, so nothing real is ever sent.

```shell
pip install -e . -r requirements-dev.txt
python scripts/dev_setup.py
job-applier --profile dev --dry-run
ruff check .                          # the checks CI runs: lint,
mypy                                  # types,
pytest                                # tests
```

👉 Start with the **[Contributing guide](CONTRIBUTING.md)**: setup, how `.env` and `profile.env` work, the ground rules and the review process. Please also read the [Code of conduct](.github/CODE_OF_CONDUCT.md), and report security issues privately as described in the [Security policy](.github/SECURITY.md).

---

## 📄 License & Ownership

**Copyright © 2026 Sidharth Shukla** ([@sidharthhhh](https://github.com/sidharthhhh)). Licensed under the [MIT License](LICENSE).

Built and maintained by Sidharth Shukla: the multi-platform automator (LinkedIn, Wellfound, Naukri, Remote Radar), Kubernetes mode, profile-driven screening, the Docker production image and the CI/CD pipeline.
The original LinkedIn automator is © 2026 Abhishek Kumar and is used under the MIT License.

You may use, modify and distribute this software. Any copy must keep the copyright notice above and the `LICENSE` file.
