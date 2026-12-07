"""
engine/research/fit.py — how well does a company fit YOU? A 0-100 score with the reasons behind it.
No AI and no network: it reads what research already found and your own profile (role titles, skills, keywords,
city). Every point is explained, so you can see why a company ranks where it does.

  open roles matching your titles   up to 35      your skills found in what they build / hire for   up to 30
  in your city (with --city)        up to 15      public email / founders you can write to          up to 10
  company keywords / industry       up to 10      hiring more than before; size you can reach       5 + 5
"""

from __future__ import annotations

import re

STRONG, GOOD = 65, 30


def _terms(text: str) -> list[str]:
    parts = [p.strip().lower() for p in re.split(r"[,;/()\n]", text or "")]
    return list(dict.fromkeys(p for p in parts if len(p) >= 2))


def _corpus(p: dict) -> str:
    yc, company = p.get("yc") or {}, p.get("company") or {}
    ai, product = p.get("ai_summary") or {}, p.get("product") or {}
    bits: list = [p.get("description"), yc.get("one_liner"), yc.get("tags"), yc.get("industries"),
                  company.get("tagline"), company.get("industries"), ai.get("overview"), ai.get("tech_keywords"),
                  ai.get("industries"), product.get("features"), product.get("tech"), p.get("matched_keywords"),
                  (p.get("board_info") or {}).get("industries")]
    for j in (p.get("relevant_jobs") or p.get("jobs") or p.get("listed_jobs") or [])[:30]:
        bits += [j.get("title"), j.get("department")]
    return " ".join(" ".join(map(str, b)) if isinstance(b, list) else str(b) for b in bits if b).lower()


def _has(term: str, text: str) -> bool:
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", text))


def assess(p: dict, cfg, metro_key: str | None = None) -> dict:
    """{"score": 0-100, "level": strong|good|weak, "reasons": [...]} for one researched company."""
    score, why = 0.0, []
    rel = p.get("relevant_jobs") or []
    if rel:
        n = len(rel)
        score += 25 if n == 1 else 32 if n <= 3 else 35
        titles = ", ".join(dict.fromkeys(j.get("title", "") for j in rel[:3] if j.get("title")))
        why.append(f"{n} open role{'s' if n != 1 else ''} match your titles ({titles})")
    text = _corpus(p)
    skills = [s for s in _terms(getattr(cfg, "CANDIDATE_SKILLS", "")) if _has(s, text)]
    if skills:
        score += min(30, 8 * len(skills))
        why.append(f"uses your skills: {', '.join(skills[:5])}")
    kws = [k for k in getattr(cfg, "COMPANY_KEYWORDS", []) or [] if _has(k.lower(), text)]
    if kws:
        score += min(10, 5 * len(kws))
        why.append(f"in your fields: {', '.join(kws[:3])}")
    city = ((p.get("city_matches") or {}).get(metro_key) or {}) if metro_key else {}
    if city.get("match") == "yes":
        score += 15
        why.append(city.get("evidence") or f"in {city.get('city')}")
    elif city.get("match") == "likely":
        score += 7
        why.append(f"probably in {city.get('city')} (only the state is known)")
    emails = p.get("emails") or []
    founders = p.get("founders") or []
    reach = (6 if any(e.get("type") in ("founder", "role", "external") for e in emails) else 3 if emails else 0) \
        + (4 if founders else 0)
    if reach:
        score += min(10, reach)
        why.append(f"{'public email' if emails else 'no email'}" + (f", {len(founders)} founder(s) named" if founders else ""))
    trend = p.get("job_trend") or {}
    if trend.get("open_now", 0) > trend.get("open_before", 10**9):
        score += 5
        why.append(f"hiring more ({trend['open_before']} → {trend['open_now']} open roles)")
    size = (p.get("yc") or {}).get("team_size") or p.get("employees")
    try:
        if 5 <= int(size or 0) <= 200:
            score += 5
            why.append(f"team of {size}: small enough to reach the right person")
    except (TypeError, ValueError):
        pass
    score = int(min(100, round(score)))
    return {"score": score, "level": "strong" if score >= STRONG else "good" if score >= GOOD else "weak",
            "reasons": why}


def sort_key(p: dict) -> tuple:
    """Best fit first, then more of your roles, then more emails."""
    return (-(p.get("fit") or {}).get("score", 0), -len(p.get("relevant_jobs") or []), -len(p.get("emails") or []))
