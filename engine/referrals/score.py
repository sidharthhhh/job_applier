"""
engine/referrals/score.py — how likely someone is to refer you for a job, 0-100, with the reasons.

    connection  how you know them (the best tie): LinkedIn 1st-degree 40 · ex-colleague or friend 30 ·
                2nd-degree via a mutual connection 25 (the ask goes to the mutual) · alumni 20 · posted that
                they're hiring 20 · follow each other on GitHub 20 · know them 15 · GitHub, one way 10 ·
                found by --find-people, not connected 10                                                up to 40
    field       your role family 25 · another engineering role 15 · hiring for your kind of role 15 ·
                recruiter 10 · other 3                                                                  up to 25
    seniority   senior / lead / manager 20 · mid 12 · director and above 10 · junior 5                 up to 20
    signals     posted that they're hiring for your kind of role 15 (another role 5) · same team words
                as the job ("platform"; engineers only) 10 · each other tie 5 · email shared 5          up to 15
"""

from __future__ import annotations

import re

from engine.referrals.people import LEVEL_NAMES, person_ties, seniority

CONNECTION_POINTS = {"1st": 40, "colleague": 30, "friend": 30, "alumni": 20, "hiring_post": 20, "github_mutual": 20,
                     "2nd": 25, "known": 15, "github": 10, "search": 10}
FIT_POINTS = {"same": 25, "engineering": 15, "hiring": 15, "recruiting": 10, "other": 3}
FIT_NAMES = {"same": "works in your field", "engineering": "engineer on another team",
             "hiring": "hiring for your kind of role", "recruiting": "recruiter / HR", "other": "works there"}
LEVEL_POINTS = {"senior": 20, "lead": 20, "manager": 20, "mid": 12, "exec": 10, "junior": 5}
_PLAIN = {"engineer", "engineering", "engineers", "senior", "sr", "junior", "jr", "lead", "manager", "developer",
          "software", "the", "and", "for", "professional", "associate", "staff", "principal", "specialist",
          "consultant", "analyst", "head", "director", "of", "with", "ii", "iii", "iv", "sde", "intern", "trainee",
          "team", "member", "executive", "officer", "architect", "remote", "hybrid", "india", "years", "experience"}


def team_words(title: str) -> set[str]:
    """The words that say which team a title is on: 'Sr. Site Reliability Engineer' → {'sre'}."""
    t = str(title or "").lower()
    t = re.sub(r"site reliability", "sre", t)
    t = re.sub(r"dev\s*ops", "devops", t)
    t = re.sub(r"dev\s*sec\s*ops", "devsecops", t)
    return {w for w in re.findall(r"[a-z0-9+#]{2,}", t) if w not in _PLAIN and not w.isdigit()}


def best_tie(person: dict) -> dict:
    return max(person_ties(person), key=lambda t: CONNECTION_POINTS.get(str(t.get("kind")), 5))


def describe(tie: dict) -> str:
    """A tie in words, for the reasons and the CSV."""
    kind, detail = str(tie.get("kind")), str(tie.get("detail") or "").strip()
    if kind == "1st":
        since = str(tie.get("since") or "")[:4]
        return "1st-degree connection" + (f" since {since}" if since else "")
    if kind == "hiring_post":
        days = tie.get("days")
        text = "posted that they're hiring" + (f" for {detail}" if detail else "")
        text += f" ({days} days ago)" if isinstance(days, int) else ""
        return text + ("; you emailed the address in that post" if tie.get("emailed_on") else "")
    if kind == "github":
        return "follows you on GitHub" if detail == "follows_you" else "you follow them on GitHub"
    if kind == "github_mutual":
        return "you follow each other on GitHub"
    if kind == "search":
        return "found on LinkedIn at the company" + (f" ({detail}, not connected)" if detail else " (not connected)")
    if kind == "2nd":
        via = str(tie.get("via_name") or detail)
        return f"2nd-degree, via {via}" + ("" if tie.get("via_found", True) else " (not in your saved connections)")
    name = {"colleague": "your ex-colleague", "alumni": "alumni, like you", "friend": "your friend",
            "known": "you know them"}.get(kind, kind)
    return name + (f" ({detail})" if detail else "")


def score(person: dict, job: dict) -> tuple[int, list[str]]:
    """(0-100, reasons) for asking `person` to refer you for `job`. person["fit"] is set when people are gathered
    (engine.ai.relevance_filter.person_role_fit)."""
    why: list[str] = []
    ties = person_ties(person)
    best = max(ties, key=lambda t: CONNECTION_POINTS.get(str(t.get("kind")), 5))
    pts =CONNECTION_POINTS.get(str(best.get("kind")), 5)
    why.append(describe(best))
    fit = str(person.get("fit") or "other")
    pts += FIT_POINTS.get(fit, 3)
    why.append(FIT_NAMES.get(fit, "works there"))
    level = str(person.get("seniority") or seniority(person.get("title", "")))
    pts += LEVEL_POINTS.get(level, 12)
    why.append(LEVEL_NAMES.get(level, level))
    signals = 0
    for tie in ties:
        if tie is best:
            continue
        hiring = tie.get("kind") == "hiring_post"
        signals += 15 if hiring and tie.get("for_you") else 5
        why.append(describe(tie) if hiring else "also " + describe(tie))
    if best.get("kind") == "hiring_post":               # they asked for messages, publicly, recently
        signals += 15 if best.get("for_you") else 5
    shared = sorted(team_words(person.get("title", "")) & team_words(job.get("title", "")))
    if shared and fit in ("same", "engineering"):          # a "Cloud Sales" title isn't on the Cloud team
        signals += 10
        why.append("same team words: " + ", ".join(shared[:3]))
    if person.get("email"):
        signals += 5
        why.append("email shared with you")
    return min(100, pts + min(15, signals)), why
