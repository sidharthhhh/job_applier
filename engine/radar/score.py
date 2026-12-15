"""
engine/radar/score.py
Two scores per discovery, 0-100 each, where every point has a reason you can read.

  relevance   fits you: your skills, your target roles, the years asked, remote / your place, your fields, and the
              company's fit from Company Intel
  potential   worth acting on: how sure the opening is, a direct way in, freshness, a decision maker, the company's
              stage, few replies so far, and how verified the company and the author are
  priority    relevance × 0.6 + potential × 0.4 → bucket: act_now (≥ 75), worth_a_look (55-74), watch (35-54),
              archived (< 35). A job seeker, discussion or unrelated post is always archived (nothing to act on).

The points per part live in WEIGHTS (one table). `--calibrate` refits them from your 👍 / 👎 with a small logistic
regression (plain Python) and keeps them per profile; the defaults are used until then.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime

VERSION = 1
WEIGHTS: dict[str, dict[str, int]] = {
    "relevance": {"skills": 35, "role": 20, "experience": 15, "location": 10, "domain": 10, "company_fit": 10},
    "potential": {"hiring_class": 30, "route": 20, "freshness": 15, "decision_maker": 10, "stage": 10,
                  "engagement": 5, "verification": 10},
}
MIX = (0.6, 0.4)                                   # priority = relevance × 0.6 + potential × 0.4
BUCKETS = (("act_now", 75), ("worth_a_look", 55), ("watch", 35))
ARCHIVED = "archived"
BUCKET_NAMES = (*(b for b, _ in BUCKETS), ARCHIVED)
MIN_LABELS = 10                                    # 👍 / 👎 needed before the weights are refit


@dataclass
class You:
    """What the relevance score compares a post with (from your profile)."""
    skills: list[str] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)
    max_years: float | None = None
    places: list[str] = field(default_factory=list)
    domains: list[str] = field(default_factory=list)


def split_terms(text: str) -> list[str]:
    return list(dict.fromkeys(t.strip().lower() for t in re.split(r"[,;/|()]+", text or "") if 1 < len(t.strip()) <= 40))


def place_words(*locations: str) -> list[str]:
    """'Bengaluru, Karnataka, India' → ['bengaluru', 'karnataka', 'india'] (words of 4+ letters)."""
    words = []
    for loc in locations:
        words += [w for w in re.findall(r"[a-z]{4,}", (loc or "").lower()) if w not in ("remote", "hybrid", "onsite")]
    return list(dict.fromkeys(words))


def _has(term: str, text: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text))


def _when(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


# ── the parts: each returns (fraction 0-1, reason) ──────────────


def relevance_parts(post: dict, you: You) -> dict[str, tuple[float, str]]:
    a = post.get("analysis") or {}
    job = a.get("job") or {}
    text = (post.get("text") or "").lower()
    parts: dict[str, tuple[float, str]] = {}

    asked = [s.lower() for s in job.get("skills") or [] if isinstance(s, str)]
    if asked:
        have = [s for s in asked if any(_has(m, s) or _has(s, m) for m in you.skills)]
        parts["skills"] = (min(1.0, len(have) / min(3, len(asked))),
                           f"skills you have: {', '.join(have[:4])} ({len(have)} of {len(asked)} asked)" if have
                           else f"none of the {len(asked)} skills asked are in your profile")
    else:
        have = [s for s in you.skills if _has(s, text)]
        parts["skills"] = (min(1.0, len(have) / 3), f"mentions your skills: {', '.join(have[:4])}" if have else "")

    title = (job.get("title") or "").lower()
    where = title or text
    role = next((r for r in you.roles if r and _has(r.lower(), where)), "")
    parts["role"] = (1.0, f"{'the role' if title else 'the post'} matches your target \"{role}\"") if role else (0.0, "")

    low, high = job.get("min_years"), job.get("max_years")
    if you.max_years is not None and isinstance(low, (int, float)):
        years = f"{low:g}" + (f"-{high:g}" if isinstance(high, (int, float)) and high != low else "+")
        parts["experience"] = (1.0, f"asks {years} years; you fit up to {you.max_years:g}") if low <= you.max_years \
            else (0.0, f"asks {years} years, more than your {you.max_years:g}")
    else:
        parts["experience"] = (0.5, "years not stated")

    loc = (job.get("location") or "").lower()
    if job.get("remote") is True:
        parts["location"] = (1.0, "remote")
    elif loc and any(w in loc for w in you.places):
        parts["location"] = (1.0, f"in {job.get('location')}")
    elif loc:
        parts["location"] = (0.0, f"in {job.get('location')}, not your place")
    else:
        parts["location"] = (0.0, "")

    fields = [d for d in post.get("topics") or [] if d in you.domains]
    parts["domain"] = (1.0, f"in your field: {', '.join(fields[:2])}") if fields else (0.0, "")

    fit = ((post.get("company") or {}).get("profile") or {}).get("fit") or {}
    if isinstance(fit.get("score"), (int, float)):
        parts["company_fit"] = (max(0.0, min(1.0, fit["score"] / 100)),
                                f"company fit {fit['score']}/100 ({fit.get('level', '')})")
    else:
        parts["company_fit"] = (0.0, "")
    return parts


_DECIDERS = {"founder": 1.0, "ceo": 1.0, "cto": 1.0, "hiring_manager": 1.0, "tech_lead": 0.5, "recruiter": 0.5}
_CLASS = {"confirmed_opening": (1.0, "a confirmed opening"), "hiring_signal": (0.5, "a hiring signal (no named role)"),
          "collaboration_request": (1 / 3, "a collaboration request")}


def potential_parts(post: dict, now: datetime | None = None) -> dict[str, tuple[float, str]]:
    a = post.get("analysis") or {}
    ex = post.get("extracted") or {}
    company = post.get("company") or {}
    parts: dict[str, tuple[float, str]] = {}

    parts["hiring_class"] = _CLASS.get(a.get("hiring_class") or "", (0.0, ""))

    emails = ex.get("emails") or []
    if ex.get("apply_urls") or any(e.get("status") == "public_verified" for e in emails):
        parts["route"] = (1.0, "a direct way in: " + ("an apply link" if ex.get("apply_urls") else "a checked email"))
    elif any(e.get("status") == "public_unverified" for e in emails):
        parts["route"] = (0.5, "an email (not checked)")
    else:
        parts["route"] = (0.0, "")

    when = _when(post.get("created_at"))
    age = ((now or datetime.now(UTC)) - when).total_seconds() / 3600 if when else None
    if age is not None and age < 24:
        parts["freshness"] = (1.0, "posted in the last 24 h")
    elif age is not None and age < 72:
        parts["freshness"] = (8 / 15, "posted in the last 3 days")
    else:
        parts["freshness"] = (0.0, f"posted {int(age // 24)} days ago" if age is not None else "")

    role = (a.get("author") or {}).get("person_role") or ""
    frac = _DECIDERS.get(role, 0.0)
    parts["decision_maker"] = (frac, f"written by a {role.replace('_', ' ')}" if frac else "")

    stage = 0.0
    why = []
    if (a.get("author") or {}).get("org_type") in ("startup_early", "startup_growth"):
        stage += 0.5
        why.append((a.get("author") or {}).get("org_type", "").replace("_", " ").replace("startup ", "") + " startup")
    if (company.get("profile") or {}).get("funding") or "funding" in (a.get("post_types") or []):
        stage += 0.5
        why.append("recent funding")
    parts["stage"] = (stage, ", ".join(why))

    replies = (post.get("metrics") or {}).get("replies")
    parts["engagement"] = (1.0, f"only {replies} replies so far: an early comment gets seen") \
        if isinstance(replies, int) and replies < 5 else (0.0, "")

    verified = [label for key, label in (("status", "company verified"), ("author_link", "author ↔ company verified"))
                if company.get(key) == "verified"]
    parts["verification"] = (len(verified) / 2, ", ".join(verified))
    return parts


def bucket_of(priority: float) -> str:
    return next((name for name, low in BUCKETS if priority >= low), ARCHIVED)


def score_post(post: dict, you: You, weights: dict[str, dict[str, int]] | None = None,
               now: datetime | None = None) -> dict:
    """{relevance, potential, priority, bucket, parts, fractions, reasons, version}. Every score has reasons."""
    w = weights or WEIGHTS
    out: dict = {"parts": {}, "fractions": {}, "reasons": [], "version": VERSION}
    for group, parts in (("relevance", relevance_parts(post, you)), ("potential", potential_parts(post, now))):
        total = 0
        lines = []
        for name, (frac, reason) in parts.items():
            points = round(w[group].get(name, 0) * frac)
            out["parts"][f"{group}.{name}"] = points
            out["fractions"][f"{group}.{name}"] = round(frac, 4)
            total += points
            if reason:
                lines.append(f"{'+' if points else ''}{points} {reason}")
        total = min(100, total)
        if not lines:
            lines.append("0 nothing in the post matches your skills, roles, places or fields" if group == "relevance"
                         else "0 no opening, way in or verification found")
        out[group] = total
        out["reasons"] += [f"{group}: {line}" for line in lines]
    out["priority"] = round(out["relevance"] * MIX[0] + out["potential"] * MIX[1], 1)
    kind = (post.get("analysis") or {}).get("hiring_class") or ""
    if kind not in _CLASS and out["priority"] >= BUCKETS[-1][1]:
        # a job seeker / discussion / unrelated post that matches your skills is still nothing to act on
        out["priority"] = BUCKETS[-1][1] - 1
        out["reasons"].append(f"priority: capped at {out['priority']:g} — {kind.replace('_', ' ') or 'not analysed'}, "
                              "not an opening, hiring signal or collaboration request")
    out["bucket"] = bucket_of(out["priority"])
    return out


# ── calibration: refit the points from your 👍 / 👎 ─────────────


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-30.0, min(30.0, z))))


def fit_weights(rows: list[tuple[dict[str, float], int]], weights: dict[str, dict[str, int]] | None = None,
                epochs: int = 800, rate: float = 0.3, l2: float = 0.02, blend: float = 0.5) -> dict[str, dict[str, int]]:
    """
    New points per part from (fractions, 👍=1 / 👎=0) rows: a logistic regression on the parts' fractions, its
    positive coefficients shared out to 100 points per score, then blended with the current points (`blend` = the
    share of the new fit) so one session never swings everything. Fewer than MIN_LABELS rows, or only 👍 / only 👎:
    the current points, unchanged.
    """
    base = weights or WEIGHTS
    labels = {y for _, y in rows}
    if len(rows) < MIN_LABELS or labels != {0, 1}:
        return {g: dict(p) for g, p in base.items()}
    names = [f"{g}.{n}" for g, parts in base.items() for n in parts]
    prior = {k: base[k.split(".")[0]][k.split(".")[1]] / 20 for k in names}
    coef = dict(prior)
    bias = 0.0
    n = len(rows)
    for _ in range(epochs):
        grad = dict.fromkeys(names, 0.0)
        gbias = 0.0
        for x, y in rows:
            err = _sigmoid(bias + sum(coef[k] * x.get(k, 0.0) for k in names)) - y
            gbias += err
            for k in names:
                grad[k] += err * x.get(k, 0.0)
        bias -= rate * gbias / n
        for k in names:
            coef[k] -= rate * (grad[k] / n + l2 * (coef[k] - prior[k]))
    out: dict[str, dict[str, int]] = {}
    for group, parts in base.items():
        pos = {p: max(0.0, coef[f"{group}.{p}"]) for p in parts}
        total = sum(pos.values())
        fitted = {p: (100 * v / total if total else parts[p]) for p, v in pos.items()}
        mixed = {p: (1 - blend) * parts[p] + blend * fitted[p] for p in parts}
        rounded = {p: round(v) for p, v in mixed.items()}
        rounded[max(rounded, key=lambda p: mixed[p])] += 100 - sum(rounded.values())     # exactly 100 again
        out[group] = rounded
    return out
