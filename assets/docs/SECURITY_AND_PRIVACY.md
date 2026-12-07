[⬅ Back to README](../../README.md) · [All guides](README.md)

# Security & privacy

How your secrets, personal data and outbound messages are protected.

- **Zero Accidental Leaks**: Profile files (`profiles/*`), credentials (`.env`), session cookies (`*cookies*.json`), and resumes (`assets/*.pdf`) are protected by `.gitignore`.
- **Safe Outbound Limits**: Default caps (`WF_MAX_APPLIES_PER_DAY=40`, `NAUKRI_MAX_APPLIES_PER_DAY=40`, `MAX_EMAILS_PER_DAY`) prevent account restrictions or spam flagging.
- **No Repeat Emails**: `engine/mail/sent_registry.py` checks every platform's and profile's send history (plus a global ledger) before each email. If MongoDB is unreachable, nothing is sent.
- **Logs Without Secrets**: each run writes `logs/<date>_<time>_<platform>_<profile>.log` (timestamps, levels, crash tracebacks; kept `LOG_KEEP_DAYS=14`). Your configured passwords, API keys and tokens, key-shaped strings and Mongo URI passwords are replaced with `[redacted]` on the console and in the file. `LOG_LEVEL=WARNING` shows only problems; `LOG_TO_FILE=false` keeps everything on the console. Log files contain job and email details, so they are gitignored and kept out of the Docker image.
- **Secrets Stay Local**: `.env`, profiles, resumes, cookies and exports are gitignored *and* excluded from the Docker image. CI runs a gitleaks secret scan on every push and pull request.
- **Lock Down Your Files**: `.env` and every `profile.env` hold passwords and keys. On macOS and Linux make them readable only by you: `chmod 600 .env profiles/*/profile.env` (and `chmod -R go-rwx session` for saved logins). On Windows, keep the project inside your own user folder, which other accounts can't read.
- **Database Only On Your Machine**: the MongoDB Docker command in [Getting started](GETTING_STARTED.md#3-start-mongodb) listens on `127.0.0.1` only. Don't publish port 27017 to the network without authentication; on Linux, Docker's published ports bypass the firewall. The Compose stack adds a password and binds to `127.0.0.1` as well.
- **AI Guardrails** (`engine/ai/guardrails.py`, used by every AI feature): job posts, job descriptions, Naukri screening questions and company websites are treated as untrusted. Known prompt-injection phrases are removed, the text is fenced off as data, and the model is told never to follow instructions inside it. Before anything is sent or typed into a form, AI output is checked for secrets (your configured passwords/API keys or key-shaped strings), unfilled placeholders like `[Recruiter Name]`, AI self-talk, echoed injections, unexpected links/emails/phone numbers, and length. Rejected emails and intro notes fall back to your profile template; rejected Naukri answers fall back to your profile facts. The mailer also refuses to send any email that contains a secret.
- **Polite Research**: Company Intel respects robots.txt, rate-limits per site and only collects contact details companies publish themselves.
- **Web Search Is Opt-In**: Company Intel searches the web only if you add your own search key, sends only company names to that provider, makes at most `CI_SEARCH_MAX_PER_RUN` searches per run, and masks the key in logs. See [Web search](COMPANY_INTEL.md#-web-search-optional-your-own-key).
- **Compliance**: Adhere to the Terms of Service of respective platforms and email regulations (CAN-SPAM, GDPR).
