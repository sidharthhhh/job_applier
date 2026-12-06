"""
engine/research/outreach/drafts.py
Drafting one email and its safety & quality gates: no placeholders, links, emails, phone numbers,
secrets or prompt-injection echoes; spam check; single-line subject; greeting matches the recipient.
"""

from __future__ import annotations

import json
import re

from engine.ai.guardrails import AI_SELF_RE, EMAIL_RE, PLACEHOLDER_RE, URL_RE, contains_secret, has_phone
from engine.research.safety import INJECTION_RE
from engine.research.outreach.prompting import build_prompt


_INJECTION_RE = INJECTION_RE


# Shared with every other AI feature (engine/ai/guardrails.py), so the rules can't drift apart.
_PLACEHOLDER_RE = PLACEHOLDER_RE


_URL_RE = URL_RE


_EMAIL_IN_TEXT_RE = EMAIL_RE


_has_phone = has_phone


_AI_SELF_RE = AI_SELF_RE


_NAME_STOP = {"the", "a", "an", "inc", "co", "labs", "ai", "io", "hq", "app", "get", "use"}


OPT_OUT = "If this isn't relevant, just let me know and I won't follow up."


def parse_draft(raw: str | None) -> dict | None:
    if not raw:
        return None
    text = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start: end + 1])
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    subject, body = str(data.get("subject") or "").strip(), str(data.get("body") or "").strip()
    return {"subject": subject, "body": body} if subject and body else None


def validate_draft(draft: dict, profile: dict, recipient: dict, spam_check=None) -> list[str]:
    """Returns a list of problems (empty = OK to send)."""
    problems = []
    subject, body = draft.get("subject", ""), draft.get("body", "")
    company = (profile.get("name") or profile.get("domain") or "").lower()
    if "\n" in subject or "\r" in subject:
        problems.append("multi-line subject (header injection risk)")
    if not 5 <= len(subject) <= 110:
        problems.append("subject length")
    words = len(body.split())
    if not 70 <= words <= 260:
        problems.append(f"body length ({words} words)")
    if contains_secret(subject + "\n" + body):
        problems.append("contains a secret / credential")
    if _PLACEHOLDER_RE.search(subject + " " + body):
        problems.append("unfilled placeholder")
    if _URL_RE.search(body) or _EMAIL_IN_TEXT_RE.search(body) or _has_phone(body):
        problems.append("contains link/email/phone")
    if _AI_SELF_RE.search(subject + " " + body) or _INJECTION_RE.search(subject + " " + body):
        problems.append("AI self-reference or injected instruction")
    if "!" in subject or body.count("!") > 1:
        problems.append("exclamation marks")
    key_words = [w for w in re.split(r"[^a-z0-9.]+", company) if w and w not in _NAME_STOP]
    first_word = key_words[0] if key_words else ""
    if first_word and first_word not in (subject + " " + body).lower():
        problems.append("does not mention the company")
    name = (recipient.get("greeting_name") or "").split(" & ")[0]
    if recipient["kind"] == "founder" and name and name.lower() not in body[:80].lower():
        problems.append("greeting does not address the founder")
    if spam_check:
        spam = spam_check(subject + "\n" + body)
        if spam.get("triggered_spam_words") or spam.get("score", 0) >= 4:
            problems.append(f"spam words {spam.get('triggered_spam_words')}")
    return problems


def finalize_body(body: str) -> str:
    body = re.sub(r"\n{3,}", "\n\n", body.strip())
    if OPT_OUT.lower() not in body.lower():
        body += "\n\n" + OPT_OUT
    return body


def draft_email(profile: dict, recipient: dict, c, generate=None, spam_check=None, spam_words=None) -> tuple[dict | None, list[str]]:
    """AI draft with one corrective redraft. Returns (draft, problems)."""
    if generate is None or spam_check is None or spam_words is None:
        from functools import partial

        from engine.ai.spam_check import SPAM_WORDS, check_spam_score
        from engine.ai.router import generate_text
        name = profile.get("name") or profile.get("domain")
        generate = generate or partial(generate_text, purpose="outreach",
                                       label=f"Outreach email to {name} ({recipient['email']})")
        spam_check, spam_words = spam_check or check_spam_score, spam_words or SPAM_WORDS
    prompt = build_prompt(profile, recipient, c, spam_words)
    problems: list[str] = ["no AI response"]
    for attempt in range(2):
        p = prompt if attempt == 0 else prompt + "\n\nYour previous draft was rejected for: " + "; ".join(problems) + ". Fix these."
        draft = parse_draft(generate(p, max_tokens=700, temperature=0.6))
        if not draft:
            problems = ["no valid JSON from AI"]
            continue
        problems = validate_draft(draft, profile, recipient, spam_check)
        if not problems:
            draft["body"] = finalize_body(draft["body"])
            return draft, []
    return None, problems
