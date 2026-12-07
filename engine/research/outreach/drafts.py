"""
engine/research/outreach/drafts.py
Drafting one email and its safety & quality gates: no placeholders, links, emails, phone numbers,
secrets or prompt-injection echoes; spam check; single-line subject; greeting matches the recipient.
Every email ends with where its address was found and an easy way to say no.
"""

from __future__ import annotations

import json
import re

from engine.ai.guardrails import AI_SELF_RE, EMAIL_RE, PLACEHOLDER_RE, URL_RE, contains_secret, has_phone
from engine.research.outreach.prompting import build_prompt
from engine.research.safety import INJECTION_RE

_INJECTION_RE = INJECTION_RE


# Shared with every other AI feature (engine/ai/guardrails.py), so the rules can't drift apart.
_PLACEHOLDER_RE = PLACEHOLDER_RE


_URL_RE = URL_RE


_EMAIL_IN_TEXT_RE = EMAIL_RE


_has_phone = has_phone


_AI_SELF_RE = AI_SELF_RE


_NAME_STOP = {"the", "a", "an", "inc", "co", "labs", "ai", "io", "hq", "app", "get", "use"}


OPT_OUT = "If this isn't relevant, just let me know and I won't follow up."


BODY_WORDS = (60, 220)     # the prompt asks for 80-150; this is the accepted range around it


_FAKE_REPLY_RE = re.compile(r"^\s*(re|fwd?|aw|wg)\s*:", re.I)


_PROVENANCE_RE = re.compile(r"^I found this address on [^.\n]{3,50}\.\s*", re.M)


_PAGE_KINDS = (("careers", ("career", "jobs", "join", "hiring", "work-with-us", "open-roles", "positions")),
               ("contact page", ("contact", "get-in-touch")),
               ("team page", ("team", "people", "founders", "leadership")),
               ("about page", ("about", "company", "our-story")),
               ("press page", ("press", "news")))


def provenance_line(found_on: str | None) -> str:
    """'I found this address on your careers page.' (no URL, so it passes the link check); '' when unknown."""
    src = (found_on or "").strip().lower()
    if not src or src == "github":
        return ""
    if src == "job listing":
        where = "your job listing"
    elif src == "hn hiring post":
        where = "your Hacker News hiring post"
    elif src.startswith("http"):
        from urllib.parse import urlparse
        path = urlparse(src).path.lower()
        kind = next((k for k, hints in _PAGE_KINDS if any(h in path for h in hints)), "website")
        where = "your careers page" if kind == "careers" else f"your {kind}"
    else:
        where = "your website"
    return f"I found this address on {where}."


def strip_footer(body: str) -> str:
    """The body as written (by the AI or you), without the provenance line and opt-out that finalize_body adds."""
    return _PROVENANCE_RE.sub("", (body or "").replace(OPT_OUT, "")).strip()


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
    if _FAKE_REPLY_RE.match(subject):
        problems.append("subject pretends to be a reply or forward")
    words = len(body.split())
    if not BODY_WORDS[0] <= words <= BODY_WORDS[1]:
        problems.append(f"body length ({words} words; aim for 80-150)")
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


def finalize_body(body: str, found_on: str | None = None) -> str:
    """Tidy the body and end it with where the address was found plus the opt-out (never added twice)."""
    body = re.sub(r"\n{3,}", "\n\n", strip_footer(body))
    footer = " ".join(x for x in (provenance_line(found_on), OPT_OUT) if x)
    return body + "\n\n" + footer


def draft_email(profile: dict, recipient: dict, c, generate=None, spam_check=None, spam_words=None) -> tuple[dict | None, list[str]]:
    """AI draft with one corrective redraft. Returns (draft, problems)."""
    if generate is None or spam_check is None or spam_words is None:
        from functools import partial

        from engine.ai.router import generate_text
        from engine.ai.spam_check import SPAM_WORDS, check_spam_score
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
            draft["body"] = finalize_body(draft["body"], recipient.get("found_on"))
            return draft, []
    return None, problems
