"""
engine/research/outreach/
AI outreach to researched companies: one personalised email per company, to the best address.

Pipeline (resumable — every step is persisted in MongoDB `company_outreach`):
  select    → pick ONE recipient per company: a founder's own address (matched to a known founder)
              or the company's hiring/founders/general inbox; never support/sales/press/legal…
  draft     → the AI writes subject + body from the company's products, vision and open roles AND your
              profile (role, experience, skills, projects). Drafts run in parallel (bounded).
  validate  → safety & quality gates (no placeholders, no links/emails, no prompt-injection echoes,
              spam check, single-line subject, greeting matches). One redraft, otherwise skipped.
  send      → sequentially through the shared SMTP mailer (which enforces the global no-repeat guard),
              with a random 30 s+ delay between emails and a global daily cap.

Never sends a generic template: if the AI can't produce a valid, specific draft, that company is skipped.

Modules: recipients (who) → prompting + drafts (write + check) → review (your approval) → pipeline (plan, draft,
send; run_outreach is the entry point). assisted_batch: the copy-paste route through your chat app. storage:
the MongoDB collection and time windows.
"""
