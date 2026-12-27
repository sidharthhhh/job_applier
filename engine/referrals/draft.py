"""
engine/referrals/draft.py — the short message asking someone to refer you (you review and send it yourself).

The AI chain writes the body (one call per ask); the job links and your sign-off are added after it, so a link is
never made up. Only the person's first name, job title, company and how you know them go to the AI (no surname,
profile link or email). Without AI (REFERRAL_AI=false, --dry-run, or no answer) an honest template is used. The
message says how you know them only as the tie says it (an ex-colleague, alumni, their hiring post, GitHub): never
an invented connection. For a 2nd-degree person the message goes to your mutual connection instead, asking for an
intro (only both first names, their job title and the company go to the AI).
"""

from __future__ import annotations

import re

from engine.referrals.people import first_name, person_ties
from engine.referrals.score import best_tie

MAX_WORDS = 120
NOTE_CHARS = 200                     # LinkedIn's connection-request note (free accounts: 200 characters)


def _skills(candidate: dict, n: int = 3) -> str:
    return ", ".join([s.strip() for s in str(candidate.get("skills") or "").split(",") if s.strip()][:n])


def _roles(jobs: list[dict]) -> str:
    return "\n".join(f"• {j.get('title') or 'Open role'} — {j.get('url') or ''}".rstrip(" —") for j in jobs[:3])


def _role(candidate: dict) -> str:
    """YOUR_ROLE as it reads in a sentence: 'DevOps & Cloud Engineer | Platform …' → 'DevOps & Cloud Engineer'."""
    return re.split(r"\s[|·•]\s|\s[-–]\s", str(candidate.get("role") or "professional"))[0].strip() or "professional"


def _a(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def _sign_off(candidate: dict) -> str:
    return "Thanks,\n" + (str(candidate.get("first_name") or candidate.get("name") or "").split() or [""])[0]


def _detail(tie: dict) -> str:
    return " ".join(re.sub(r"[^\w&.,'()+\- ]", " ", str(tie.get("detail") or "")).split())[:60]


def _opening(person: dict) -> str:
    """The sentence after "Hope you're doing well!" that says how you know them, from the most telling tie (an
    ex-colleague who is also a LinkedIn connection is greeted as an ex-colleague); '' when nothing needs saying."""
    ties = {str(t.get("kind")): t for t in person_ties(person)}
    if "colleague" in ties:
        detail = _detail(ties["colleague"])
        return "It's been a while since we worked together" + (f" at {detail}." if detail else ".")
    if "alumni" in ties:
        detail = _detail(ties["alumni"])
        return f"We're both {detail} alumni." if detail else "We're alumni of the same college."
    if ties.keys() & {"1st", "friend", "known", "hiring_post"}:
        return ""                                       # GitHub isn't worth mentioning to a connection
    if "github_mutual" in ties:
        return "We follow each other on GitHub, so I hope you don't mind me reaching out."
    if "github" in ties:
        return ("You follow me on GitHub, so I hope you don't mind me reaching out."
                if ties["github"].get("detail") == "follows_you"
                else "I follow your work on GitHub, and I hope you don't mind me reaching out.")
    return ""


def _asks_for(person: dict) -> str:
    """intro (2nd-degree: ask the mutual connection) | connect (found by --find-people, not connected: a short
    connection note) | recruiter | hiring (a stranger who posted that they're hiring) | referral."""
    kind = best_tie(person).get("kind")
    if kind == "2nd":
        return "intro"
    if kind == "search":
        return "connect"
    if person.get("fit") == "recruiting":
        return "recruiter"
    return "hiring" if kind == "hiring_post" else "referral"


def _mutual(person: dict) -> str:
    return first_name({"name": (person.get("via") or {}).get("first_name") or (person.get("via") or {}).get("name")})


def template_intro(person: dict, company: str, jobs: list[dict], candidate: dict) -> str:
    """To the mutual connection: would they introduce you to the person at the company?"""
    title = (jobs[0].get("title") or "an open role") if jobs else "an open role"
    more = f" (and {len(jobs) - 1} more)" if len(jobs) > 1 else ""
    applied = bool(jobs) and bool(jobs[0].get("applied"))
    role = _role(candidate)
    their = " ".join(re.sub(r"[^\w&.,'()+/\- ]", " ", str(person.get("title") or "")).split())[:80]
    works = f", who works there as {their}" if their else ", who works there"
    return (f"Hi {_mutual(person)},\n\nHope you're doing well! I'm interested in the {title} role{more} at {company}"
            f"{' (I have applied)' if applied else ''}, and I noticed you're connected with {first_name(person)}{works}. "
            f"I'm {_a(role)} {role} with {candidate.get('exp') or 'hands-on'} of experience.\n\nWould you be "
            "comfortable introducing us? I'm happy to send you a short note to forward. No worries at all if not.")


def _prompt_intro(person: dict, company: str, jobs: list[dict], candidate: dict) -> str:
    from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize

    roles = "\n".join(f"- {neutralize(j.get('title') or 'open role', 100)}" for j in jobs[:3])
    mutual, target = neutralize(_mutual(person), 40), neutralize(first_name(person), 40)
    return (f"You are {candidate.get('name')}, {_a(_role(candidate))} {_role(candidate)} with {candidate.get('exp')} of "
            f"experience.\nSkills: {candidate.get('skills')}\n\n"
            f"Write a short LinkedIn message (50-80 words) to {mutual}, a 1st-degree connection of yours. Ask whether "
            f"they'd be comfortable introducing you to {target}, who works at {neutralize(company, 80)}, about an open "
            f"role there. You don't know {target}; {mutual} is connected with them on LinkedIn.\n"
            f"{target}'s job title:\n{fence('their_title', person.get('title') or '', 120)}\n"
            f"Open roles (titles only; links are added after your message):\n{fence('roles', roles, 400)}\n\n"
            f"{UNTRUSTED_NOTE}\nOffer to send a short note {mutual} can forward. Give one reason you fit, from your "
            f"skills only. Warm, brief, and easy to say no to.\nRules: start with \"Hi {mutual},\". No links, email "
            "addresses or phone numbers, no sign-off or name at the end (added after), no invented facts or shared "
            f"history, and never suggest you already know {target}.")


def template_connect(person: dict, company: str, jobs: list[dict], candidate: dict) -> str:
    """A connection-request note (at most NOTE_CHARS) to someone at the company you aren't connected to: who you
    are, the role, and a light ask. No link fits; the role links stay in the ask's record and the CSV."""
    title = " ".join(str((jobs[0].get("title") if jobs else "") or "open role").split())
    role, me = _role(candidate), (str(candidate.get("first_name") or candidate.get("name") or "").split() or [""])[0]
    hi = f"Hi {first_name(person)}, I'm {_a(role)} {role}"
    for t, ask in ((title, " Would you be open to connecting? A referral would mean a lot if my profile fits."),
                   (title, " Open to connecting, and maybe a referral if I fit?"),
                   (title[:40], " Open to connecting?")):
        note = f"{hi} interested in the {t} role at {company}.{ask} Thanks, {me}".strip()
        if len(note) <= NOTE_CHARS:
            return note
    return f"{hi} interested in a role at {company[:40]}. Open to connecting? Thanks, {me}"[:NOTE_CHARS]


def template_ask(person: dict, company: str, jobs: list[dict], candidate: dict) -> str:
    """The message without AI: who you are, the role, and an easy-to-refuse ask."""
    title = (jobs[0].get("title") or "an open role") if jobs else "an open role"
    more = f" (and {len(jobs) - 1} more)" if len(jobs) > 1 else ""
    skills = _skills(candidate)
    role = _role(candidate)
    me = f"I'm {_a(role)} {role} with {candidate.get('exp') or 'hands-on'} of experience" + \
         (f" across {skills}" if skills else "")
    applied = bool(jobs) and bool(jobs[0].get("applied"))
    ask = {"recruiter": "Would you be the right person to talk to about it, or could you point me to the recruiter "
                        "handling it? Happy to share my resume.",
           "hiring": "Would you be open to passing my profile to the hiring team, or telling me the best way to "
                     "apply? Happy to share my resume.",
           "referral": "Would you be open to referring me, or pointing me to the right person? Happy to share my "
                       "resume and a short note to make it easy. Totally fine if not."}[_asks_for(person)]
    if any(t.get("kind") == "hiring_post" for t in person_ties(person)):
        seen = (f"I came across your recent post about hiring at {company}, and I'm interested in the {title} "
                f"role{more}{' (I have applied)' if applied else ''}.")
    else:
        seen = f"I saw that {company} is hiring for {title}{more}{', and I have applied' if applied else ''}."
    opening = _opening(person)
    seen = f"{opening} {seen}" if opening else seen
    return f"Hi {first_name(person)},\n\nHope you're doing well! {seen} {me}, and I think I'd be a good fit.\n\n{ask}"


_TIE_FACTS = {"1st": "they are a 1st-degree LinkedIn connection of yours",
              "colleague": "you used to work together", "alumni": "you are alumni of the same college or school",
              "friend": "they are a friend of yours", "known": "you know each other",
              "hiring_post": "they recently posted on LinkedIn that their company is hiring (you may not be "
                             "connected)",
              "github_mutual": "you follow each other on GitHub", "github": "one of you follows the other on GitHub",
              "2nd": "you share a mutual LinkedIn connection",
              "search": "you found them on LinkedIn; you are not connected and don't know each other"}


def _ties_prompt(person: dict) -> str:
    from engine.ai.guardrails import fence

    lines = []
    for tie in person_ties(person):
        fact = _TIE_FACTS.get(str(tie.get("kind")), "you know each other")
        # a post's text, or a mutual connection's name: never to the AI
        detail = "" if tie.get("kind") in ("hiring_post", "2nd") else _detail(tie)
        lines.append(f"- {fact}" + (f"; details: {fence('tie', detail, 80)}" if detail else ""))
    return "\n".join(lines)


def _prompt(person: dict, company: str, jobs: list[dict], candidate: dict) -> str:
    from engine.ai.guardrails import UNTRUSTED_NOTE, fence, neutralize

    kind = _asks_for(person)
    who = {"recruiter": "a recruiter", "hiring": "someone hiring", "referral": "someone who works there"}[kind]
    ask = {"recruiter": "whether they are the right person to talk to about the role, or could point you to the "
                        "recruiter",
           "hiring": "whether they'd pass your profile to the hiring team, or tell you the best way to apply",
           "referral": "whether they'd be open to referring you for the role, or pointing you to the right person"}[kind]
    roles = "\n".join(f"- {neutralize(j.get('title') or 'open role', 100)}" for j in jobs[:3])
    done = [neutralize(j.get("title") or "", 100) for j in jobs[:3] if j.get("applied")]
    applied = f" You have already applied to: {', '.join(done)}." if done else ""
    value = str(candidate.get("value_proposition") or "").strip()
    return (f"You are {candidate.get('name')}, {_a(_role(candidate))} {_role(candidate)} with {candidate.get('exp')} of "
            "experience.\n"
            f"Skills: {candidate.get('skills')}\n" + (f"What you bring: {value}\n" if value else "") +
            f"\nWrite a short LinkedIn message (60-90 words) to {neutralize(first_name(person), 40)}, {who} at "
            f"{neutralize(company, 80)}.{applied}\nHow you know them (say only this, in your own words):\n"
            f"{_ties_prompt(person)}\n"
            f"Their job title:\n{fence('their_title', person.get('title') or '', 120)}\n"
            f"Open roles at {neutralize(company, 80)} (titles only; links are added after your message):\n"
            f"{fence('roles', roles, 400)}\n\n{UNTRUSTED_NOTE}\n"
            f"Ask {ask}. Give one reason you fit, from your skills only. Warm, brief, respectful of their time, and "
            f"easy to say no to.\nRules: start with \"Hi {neutralize(first_name(person), 40)},\". No links, email "
            "addresses or phone numbers, no sign-off or name at the end (added after), no invented facts, shared "
            "history or mutual friends beyond how you know them above.")


def _clean(text: str | None) -> str:
    """The AI's body if it keeps the rules, else ''."""
    body = str(text or "").strip().strip('"').strip()
    # a sign-off on its own line goes (yours is added after)
    body = re.sub(r"\n\s*(?:thanks|thank you|best|regards|best regards|warm regards|cheers)\b[^\n]{0,30}(?:\n[^\n]{0,40})?$",
                  "", body, flags=re.I).strip()
    phone = any(len(re.sub(r"\D", "", m)) >= 10 for m in re.findall(r"\+?\d[\d\s().-]{8,}\d", body))
    if not body or len(body.split()) > MAX_WORDS or phone or re.search(r"https?://|www\.|@", body):
        return ""
    return body


def draft_ask(person: dict, company: str, jobs: list[dict], candidate: dict, use_ai: bool = True) -> tuple[str, str]:
    """(message, written by: an AI provider's name or "template")."""
    if _asks_for(person) == "connect":          # short and plain: written here, never by the AI
        return template_connect(person, company, jobs, candidate), "template"
    body, by = "", "template"
    intro = _asks_for(person) == "intro"
    if use_ai:
        try:
            from engine.ai.router import generate_with_provider

            prompt = (_prompt_intro if intro else _prompt)(person, company, jobs, candidate)
            text, provider = generate_with_provider(prompt, max_tokens=260, temperature=0.6, purpose="outreach",
                                                    label=f"Referral {'intro' if intro else 'ask'}: {company}")
            body = _clean(text)
            by = provider if body else "template"
        except Exception:
            body = ""
    if not body:
        body = (template_intro if intro else template_ask)(person, company, jobs, candidate)
    return f"{body}\n\n{_roles(jobs)}\n\n{_sign_off(candidate)}".strip(), by
