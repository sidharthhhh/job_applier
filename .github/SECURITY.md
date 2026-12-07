# Security policy

Job Applier handles API keys, email passwords, saved logins and personal details, so security reports are very
welcome. Thank you for helping keep its users safe.

## Reporting a vulnerability

**Please do not open a public issue.** Report it privately instead:

1. Open the repository's **Security** tab → **Report a vulnerability**
   ([direct link](https://github.com/sidharthhhh/job_applier/security/advisories/new)).
2. Describe the problem, the affected files or commands, and how to reproduce it.
3. **Never include real credentials, cookies or personal data**, not even your own. Use fake values such as
   `test@example.com`.

We aim to acknowledge a report within a week, agree on a fix and a disclosure date with you, and credit you in the
advisory unless you prefer otherwise.

## Supported versions

Only the latest code on the default branch and the latest published image (`ghcr.io/sidharthhhh/job_applier:latest`)
receive security fixes.

## In scope

- Secrets leaking into logs, exports, emails, prompts, the Docker image or the git history
- Bypassing the AI guardrails, e.g. a job post or website that makes the AI put secrets or other people's details
  into an email or a form
- Bypassing the duplicate-email guard or the daily sending limits
- One profile reading or using another profile's identity, logins or history
- Vulnerabilities in the container image or the GitHub Actions workflows

## Out of scope

- The terms of service of the job platforms themselves, and accounts restricted by them
- Problems that need an attacker who already controls your machine, your `.env` or your MongoDB
- Findings from automated scanners without a working impact
