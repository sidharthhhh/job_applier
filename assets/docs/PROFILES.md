[⬅ Back to README](../../README.md) · [All guides](README.md)

# Profiles

One `profile.env` per person or job track: identity, target roles, screening answers, logins.

Each profile under `profiles/<name>/profile.env` is one complete candidate setup (start from `profiles/_template/profile.env.example`):

```env
# ── Identity, pitch & resume (used in every email and form) ──
YOUR_NAME=Candidate Name
YOUR_ROLE=DevOps & Cloud Engineer
YOUR_EXPERIENCE=2 years
YOUR_SKILLS=Kubernetes, Docker, AWS, Terraform, CI/CD, GitHub Actions, Prometheus, Grafana, Python, Linux
YOUR_VALUE_PROPOSITION=One or two sentences on what you've built and run
YOUR_MOBILE=+91 XXXXXXXXXX
YOUR_LINKEDIN=https://www.linkedin.com/in/profile/
YOUR_GITHUB=https://github.com/you
YOUR_PORTFOLIO=https://you.dev
# optional links typed into application forms that ask for them (blank = left empty, never faked):
# YOUR_TWITTER, YOUR_GITLAB, YOUR_LEETCODE, YOUR_HACKERRANK, YOUR_STACKOVERFLOW, YOUR_KAGGLE, YOUR_BLOG,
# YOUR_DRIBBBLE, YOUR_BEHANCE, YOUR_YOUTUBE, YOUR_RESUME_URL, YOUR_OTHER_LINKS="Codeforces=https://…"
YOUR_NOTICE_PERIOD=Immediate joiner   # added to emails only with --k8s
RESUME_PATH=assets/resume.pdf

# ── What to target (per platform) ─────────────────────────
MAX_TARGET_EXPERIENCE=3
TARGET_ROLE_KEYWORDS=devops,sre,kubernetes,terraform,aws,platform engineer    # LinkedIn/Naukri relevance
EXCLUDE_TITLE_KEYWORDS=director,vp,principal,head of,chief
LINKEDIN_SEARCH_QUERIES="#devops #hiring,hiring \"DevOps Engineer\" email"
WELLFOUND_ROLE_SLUGS=devops-engineer,site-reliability-engineer,platform-engineer
WF_TITLE_KEYWORDS=devops,sre,site reliability,platform engineer,cloud engineer   # Wellfound: title must match
NAUKRI_KEYWORDS=devops engineer,aws devops engineer,site reliability engineer,terraform,grafana
# RR_TITLE_KEYWORDS=devops,sre,platform,cloud     # Remote Radar title filter (left out → your YOUR_ROLE titles)
# RR_BOARD_CATEGORIES=remotive:devops,remoteok:devops,wwr:remote-devops-sysadmin-jobs   # board categories

# ── Database & outbound email ─────────────────────────────
MONGO_DB=job_applier_candidate        # profiles of the SAME person should share one DB (no duplicate applies/emails)
SMTP_EMAIL=candidate@gmail.com
SMTP_PASSWORD=your_16_digit_app_password
WELLFOUND_EMAIL=candidate@gmail.com
WELLFOUND_PASSWORD=wellfound_password

# ── Screening / Job-Form Answers (Naukri apply forms) ─────
# Naukri auto-apply refuses to run until the first five are set.
CURRENT_CTC=6 LPA
EXPECTED_CTC=9 LPA
NOTICE_PERIOD=Immediate              # Immediate / 15 days / 30 days / 1 month
HIGHEST_QUALIFICATION=B.Tech in Computer Science
CURRENT_LOCATION=Bengaluru, India
OFFERS_IN_HAND=0
RELEVANT_EXPERIENCE=2 years
HAS_PF=true
WILLING_TO_RELOCATE=true
OTHER_SKILL_YEARS=1                  # years claimed for skills NOT in YOUR_SKILLS
CURRENT_COMPANY=                     # optional; otherwise answered "Available on request"
CORE_SKILLS=                         # optional extra skills to claim full experience for

# ── Application forms (Wellfound & other ATS) — all optional ──
WORK_AUTHORIZED_COUNTRIES=India      # "authorized to work in X?" / "need sponsorship?" are answered truthfully
EXPECTED_SALARY=                     # e.g. USD 25-35k/year for international roles (default: EXPECTED_CTC)
YOUR_COUNTRY=                        # default: inferred from your location or a +91 number
YOUR_TIMEZONE=                       # default: IST (UTC+5:30) for India
```

Every Naukri screening answer (CTC, notice days, experience per skill, contacts, location) is derived from these fields and `YOUR_*`. Nothing personal is hardcoded in the code. Skills in `YOUR_SKILLS`, words from `YOUR_ROLE` (e.g. DevOps, Cloud, Platform, MLOps) and `CORE_SKILLS` get your full experience years. Other skills get `OTHER_SKILL_YEARS`. Unknown numeric/ID fields (pincode, PAN, dates) are left blank rather than guessed. Optional `screening_qa.json` at the project root can override specific questions (`{"keyword_qa_rules": [{"keywords": ["bond"], "answer": "No"}]}`).

## 👥 Several people or job tracks

**Two tracks, one person:** create one profile per job track and point both at the same `MONGO_DB`. For example, `sidharth` (DevOps/Cloud) and `sidharth_fullstack` (backend/Node.js/system design) each get their own role, skills, pitch and targets. Application history, email cooldowns and the no-repeat guard are shared, so no company or recruiter is contacted twice. Saved logins (`session/<profile>/cookies.json`, `session/naukri/naukri_cookies_<profile>.json`) can be copied between them.

**Adding a new person:** copy `profiles/_template`, fill in `YOUR_ROLE`, `TARGET_ROLE_KEYWORDS`, the identity fields and logins. The rules that keep people apart:

| Rule | What it means |
|---|---|
| **The root `.env` belongs to the default person only** | A named profile never inherits identity, contact details, SMTP/Naukri/Wellfound logins, or search keywords from the root `.env`. If your profile leaves `YOUR_MOBILE` out, it stays empty; it never becomes someone else's number. Shared infrastructure (MongoDB URI, AI keys) still comes from the root. |
| **Own database by default** | Without `MONGO_DB`, a profile uses `job_applier_<profile>`, so its send history, applications and outreach are its own. Only point profiles of the **same person** at one database. |
| **Defaults follow your role** | Nothing about any field is built in. If a profile doesn't set `TARGET_ROLE_KEYWORDS`, `LINKEDIN_SEARCH_QUERIES`, `NAUKRI_KEYWORDS`, `RR_*`, `CI_*` or `WELLFOUND_ROLE_SLUGS`, they're derived from its own `YOUR_ROLE` (and `TARGET_ROLE_KEYWORDS`). This applies to the default person too. For example, "Business & Data Analyst \| Customer Operations & Support Specialist" searches business analyst, data analyst, support specialist, customer support… Exclusion lists (`RR_EXCLUDE_TITLE_KEYWORDS`) and board categories (`RR_BOARD_CATEGORIES`) are empty unless the profile answers them (see the questions in `profiles/_template/profile.env.example`). Words of your own titles are never filtered out: a support profile keeps "Customer Support" jobs, a team lead keeps "Lead" titles. |
| **Shared company data is re-checked per profile** | Company Intel records can be shared by two tracks of one person. Matching jobs are re-matched with the **sending** profile's keywords, and the AI's "why you fit" line is used only by the profile it was written for. |
| **AI guardrails use your profile** | Secrets checked are the active profile's; Naukri answers may contain only that profile's own contact details; fallback templates use that profile's role and skills. |
