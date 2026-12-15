"""
engine/radar/analyse.py
Understanding each saved post with AI: post type, who wrote it, what they want (each with an exact quote), the
hiring class and the job's fields, as strict JSON checked against a schema. Platform-neutral: works on post dicts.

  - Batches of X_RADAR_AI_BATCH posts per call (10). Posts missing or invalid in the answer are asked again once,
    then marked `unanalysed`: never guessed.
  - The post text is untrusted: neutralised, fenced, and the model is told it is data.
  - Code has the final say (`apply_rules`):
      · a "want" without an exact quote from the post is dropped
      · company name / domain, apply links, emails and phones are kept only if the post (or author line) shows them
      · confirmed_opening needs hiring words, a named role, a way to apply and the company's own voice (or a founder /
        recruiter / hiring manager); otherwise it becomes hiring_signal or discussion
      · someone looking for work is job_seeker, whatever the model said
    Every change is listed in `checks`, so you can see why.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from engine.ai.guardrails import UNTRUSTED_NOTE, contains_secret, fence, neutralize
from engine.core.log import get_logger

log = get_logger(__name__)
TAG = "[X Radar]"
VERSION = 1

POST_TYPES = ("hiring", "launch", "funding", "team_growth", "building_update", "technical_problem",
              "technical_insight", "open_source_release", "looking_for", "event", "opinion", "self_promo_job_seeker",
              "spam_or_giveaway")
PERSON_ROLES = ("founder", "ceo", "cto", "tech_lead", "engineer", "ai_researcher", "indie_hacker", "recruiter",
                "hiring_manager", "oss_maintainer", "investor", "other", "unknown")
ORG_TYPES = ("startup_early", "startup_growth", "established_company", "agency", "oss_project", "solo", "unknown")
WANT_KINDS = ("employee", "cofounder", "collaborator", "oss_contributors", "early_users", "customers", "investors",
              "partners", "technical_help", "nothing")
HIRING_CLASSES = ("confirmed_opening", "hiring_signal", "collaboration_request", "job_seeker", "discussion", "none")
EMPLOYMENT = ("full_time", "contract", "intern", "freelance", "part_time", "unknown")

PROMPT = """You analyse posts from X (Twitter) for a job seeker and builder. For EACH post return one JSON object.
{untrusted_note}

The person you work for: {profile}

Rules:
- Use only what the post and its author line say. Never invent a company, link, email, phone, salary or role.
- "evidence" must be words copied exactly from the post. No quote → leave that want out.
- hiring_class (strict):
  confirmed_opening = names a role AND gives a way to apply (link, email, "DM", careers page, form) AND is written by
    the company or someone at it (founder, recruiter, hiring manager, team member)
  hiring_signal = growth or funding but no named opening ("scaling the team", "just raised")
  collaboration_request = looking for a cofounder, collaborators or contributors (unpaid or unclear)
  job_seeker = someone looking for work (#opentowork, "hire me", "looking for my next role")
  discussion = talks about hiring or jobs in general (opinions, advice, questions)
  none = nothing to do with hiring
- Use "" / [] / null when the post does not say.

Answer with JSON only, no other text, exactly this shape:
{{"results": [{{"id": "<post id>",
  "post_types": [one or more of {post_types}],
  "author": {{"person_role": one of {person_roles}, "org_type": one of {org_types},
             "company_name": "", "company_domain": ""}},
  "wants": [{{"kind": one of {want_kinds}, "detail": "role / topic / seniority", "evidence": "exact words"}}],
  "hiring_class": one of {hiring_classes},
  "job": {{"title": "", "seniority": "", "skills": [], "min_years": null, "max_years": null,
          "employment_type": one of {employment}, "location": "", "remote": null, "salary": "",
          "apply_urls": [], "careers_page": "", "contact_emails": [], "contact_phones": [], "deadline": ""}},
  "why": "one short sentence: why this matters to the person, or why not"}}]}}

Posts:
{posts}
"""


def profile_summary(cfg) -> str:
    """A short, contact-free summary of the profile (role, skills, target roles, experience)."""
    parts = [f"role: {getattr(cfg, 'YOUR_ROLE', '') or 'software engineer'}"]
    skills = (getattr(cfg, "YOUR_SKILLS", "") or "")[:300]
    if skills:
        parts.append(f"skills: {skills}")
    targets = ", ".join(list(getattr(cfg, "TARGET_ROLE_KEYWORDS", []) or [])[:12])
    if targets:
        parts.append(f"wants roles like: {targets}")
    years = getattr(cfg, "MAX_TARGET_EXPERIENCE", None)
    if years is not None:
        parts.append(f"fits jobs asking up to {years:g} years")
    return neutralize("; ".join(parts), 700)


def _post_block(post: dict) -> str:
    author = post.get("author") or {}
    links = " ".join(f"{lk.get('url', '')} ({lk.get('shown', '')})" for lk in post.get("links") or [])
    head = f"id: {post['post_id']} | author: {author.get('name', '')} @{author.get('handle', '')}"
    bio = author.get("bio") or ""
    body = (post.get("text") or "") + (f"\nLinks: {links}" if links else "") + (f"\nAuthor bio: {bio}" if bio else "")
    return f"{neutralize(head, 200)}\n{fence('post', body, 2500)}"


def build_prompt(posts: list[dict], profile: str) -> str:
    return PROMPT.format(untrusted_note=UNTRUSTED_NOTE, profile=profile, post_types="|".join(POST_TYPES),
                         person_roles="|".join(PERSON_ROLES), org_types="|".join(ORG_TYPES),
                         want_kinds="|".join(WANT_KINDS), hiring_classes="|".join(HIRING_CLASSES),
                         employment="|".join(EMPLOYMENT), posts="\n\n".join(_post_block(p) for p in posts))


# ── Parsing and the schema ──────────────────────────────────────
def parse_answer(raw: str | None) -> dict[str, dict]:
    """{post id: raw result} from the model's text; {} when it is not the JSON asked for."""
    if not raw:
        return {}
    text = re.sub(r"^```(?:json)?|```$", "", raw.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return {}
    try:
        data = json.loads(text[start:end + 1])
    except ValueError:
        return {}
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return {}
    return {str(r.get("id")): r for r in results if isinstance(r, dict) and r.get("id") is not None}


def _s(value, limit: int = 200) -> str:
    text = " ".join(str(value).split())[:limit] if isinstance(value, (str, int, float)) else ""
    return "" if contains_secret(text) else text


def _enum(value, allowed: tuple[str, ...], default: str) -> str:
    v = _s(value, 40).lower().replace("-", "_").replace(" ", "_")
    return v if v in allowed else default


def _num(value) -> float | None:
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 40 else None


def _strs(value, limit: int = 10, size: int = 300) -> list[str]:
    return [s for s in (_s(v, size) for v in (value if isinstance(value, list) else [])) if s][:limit]


def validate(raw: dict) -> dict | None:
    """The model's result in the schema (unknown values → defaults), or None when it can't be used at all."""
    if not isinstance(raw, dict) or not isinstance(raw.get("hiring_class"), str):
        return None
    if raw["hiring_class"].strip().lower() not in HIRING_CLASSES:
        return None
    author: dict = raw["author"] if isinstance(raw.get("author"), dict) else {}
    job: dict = raw["job"] if isinstance(raw.get("job"), dict) else {}
    raw_types = raw.get("post_types") if isinstance(raw.get("post_types"), list) else []
    types = [t for t in (_enum(t, POST_TYPES, "") for t in raw_types or []) if t]
    wants = []
    raw_wants: list = raw["wants"] if isinstance(raw.get("wants"), list) else []
    for w in raw_wants:
        if isinstance(w, dict) and _enum(w.get("kind"), WANT_KINDS, ""):
            wants.append({"kind": _enum(w.get("kind"), WANT_KINDS, ""), "detail": _s(w.get("detail"), 120),
                          "evidence": _s(w.get("evidence"), 300)})
    remote = job.get("remote")
    return {
        "post_types": list(dict.fromkeys(types)),
        "author": {"person_role": _enum(author.get("person_role"), PERSON_ROLES, "unknown"),
                   "org_type": _enum(author.get("org_type"), ORG_TYPES, "unknown"),
                   "company_name": _s(author.get("company_name"), 80),
                   "company_domain": _s(author.get("company_domain"), 80).lower()},
        "wants": wants[:6],
        "hiring_class": raw["hiring_class"].strip().lower(),
        "job": {"title": _s(job.get("title"), 100), "seniority": _s(job.get("seniority"), 40),
                "skills": _strs(job.get("skills"), 15, 40), "min_years": _num(job.get("min_years")),
                "max_years": _num(job.get("max_years")),
                "employment_type": _enum(job.get("employment_type"), EMPLOYMENT, "unknown"),
                "location": _s(job.get("location"), 100), "remote": remote if isinstance(remote, bool) else None,
                "salary": _s(job.get("salary"), 80), "apply_urls": _strs(job.get("apply_urls"), 5),
                "careers_page": _s(job.get("careers_page"), 300), "contact_emails": _strs(job.get("contact_emails"), 5, 120),
                "contact_phones": _strs(job.get("contact_phones"), 5, 40), "deadline": _s(job.get("deadline"), 60)},
        "why": _s(raw.get("why"), 240),
    }


# ── Code has the final say ──────────────────────────────────────
_HIRING = re.compile(
    r"\bhiring\b|\bjoin (?:our|my|the) team\b|\bjoin us\b|\bopen (?:role|position)s?\b|\bnow hiring\b|"
    r"\b(?:we'?re|we are|i'?m|i am) looking for (?:an? |two |\d+ )?(?:senior |junior |sr\.? |founding |lead )?[\w./+ -]{0,30}"
    r"(?:engineer|developer|dev|designer|sre|devops|scientist|lead|intern|architect|analyst|manager)s?\b|"
    r"\b(?:role|position) is open\b|\bwe need (?:an? )?[\w ]{0,30}(?:engineer|developer)\b",
    re.IGNORECASE)
_COMPANY_VOICE = re.compile(
    r"\b(?:we'?re|we are|we'?ve|we have|we need|our|us|my team|i'?m hiring|i am hiring)\b", re.IGNORECASE)
_JOB_WORD = r"(?:job|role|position|opportunit\w*|internship|gig)s?\b"
_SEEKER = re.compile(
    r"#?\bopen ?to ?work\b|\bhire me\b|\bavailable for (?:hire|work|freelance)\b|\bi (?:was|got) laid off\b|"
    r"\b(?:i'?m|i am) (?:currently |actively )?(?:looking|searching) for (?:[\w-]+ ){0,4}" + _JOB_WORD + "|"
    r"(?:^|[.!?]\s+)(?:currently |actively )?(?:looking|searching|seeking) for (?:[\w-]+ ){0,4}" + _JOB_WORD + "|"
    r"\bseeking (?:[\w-]+ ){0,3}" + _JOB_WORD + "|\blooking for my next\b|\bmy (?:resume|cv) is\b",
    re.IGNORECASE)
_EMPLOYER = re.compile(r"\b(?:we'?re hiring|we are hiring|join (?:our|my) team|we'?re looking for|we are looking for|"
                       r"my team is hiring|i'?m hiring|i am hiring)\b", re.IGNORECASE)
_ROLE = re.compile(r"\b(?:engineers?|developers?|devs?|sres?|devops|scientists?|designers?|interns?|architects?|"
                   r"analysts?|leads?|managers?|recruiters?|founding)\b", re.IGNORECASE)
_ROUTE = re.compile(r"\bdms?\b|\bdm me\b|\bapply\b|\bcareers?\b|\bsend (?:me |us )?(?:your )?(?:cv|resume)\b|\breach out\b|"
                    r"\bemail\b|\blink in (?:bio|comments?|replies)\b|\bform\b|\bjobs? page\b|\bpositions? here\b",
                    re.IGNORECASE)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_VOUCHED = {"founder", "ceo", "cto", "hiring_manager", "recruiter", "tech_lead"}


def _unquoted(text: str) -> str:
    """The text without quoted parts: 'every startup tweets "we're hiring"' is not the author hiring."""
    return re.sub(r"\"[^\"]{0,200}\"|“[^”]{0,200}”", " ", text or "")       # not '…': apostrophes


def _own_voice(text: str, author: dict, links: list[dict]) -> bool:
    """A company account naming itself, a recruiter / talent person (by their name line or bio), or an email / link on
    the author's own domain ("hexagon" in hexagondata)."""
    if re.search(r"recruit|talent|hiring|\bhr\b|people ops", f"{author.get('name', '')} {author.get('bio', '')}", re.I):
        return True
    name = _norm((author.get("name") or "").split("|")[0])
    handle = (author.get("handle") or "").lower()
    if len(name) >= 4 and name in _norm(text):
        return True
    hosts = [m.split("@")[-1] for m in _EMAIL.findall(text)] + [lk.get("shown", "") for lk in links]
    for host in hosts:
        label = re.sub(r"^(?:https?://)?(?:www\.)?", "", host.lower()).split(".")[0]
        if len(label) >= 4 and (label in handle or label in name.replace(" ", "")):
            return True
    return False


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w@.+/:-]+", " ", (text or "").lower()).split())


def _shown_in(value: str, haystack: str) -> bool:
    v = _norm(value)
    return bool(v) and v in haystack


def apply_rules(result: dict, post: dict) -> dict:
    """Check the model's result against the post itself. Returns the result with `checks` listing every change."""
    text = post.get("text") or ""
    author = post.get("author") or {}
    links = post.get("links") or []
    seen = _norm(" ".join([text, author.get("name", ""), author.get("handle", ""), author.get("bio", ""),
                           *(f"{lk.get('url', '')} {lk.get('shown', '')}" for lk in links)]))
    words = _norm(text)
    checks: list[str] = []

    kept_wants = []
    for w in result["wants"]:
        if w["kind"] == "nothing" or _shown_in(w["evidence"], words):
            kept_wants.append(w)
        else:
            checks.append(f"want '{w['kind']}' dropped: its quote is not in the post")
    result["wants"] = kept_wants

    a = result["author"]
    if a["company_name"] and not _shown_in(a["company_name"], seen):
        checks.append(f"company '{a['company_name']}' dropped: not in the post or author line")
        a["company_name"] = ""
    if a["company_domain"] and not _shown_in(a["company_domain"].removeprefix("www."), seen):
        checks.append(f"company domain '{a['company_domain']}' dropped: not in the post or its links")
        a["company_domain"] = ""

    job = result["job"]
    for field in ("apply_urls", "contact_emails"):
        keep = [v for v in job[field] if _shown_in(v.split("://")[-1].rstrip("/"), seen)]
        if len(keep) < len(job[field]):
            checks.append(f"{field}: {len(job[field]) - len(keep)} not in the post, dropped")
        job[field] = keep
    digits = re.sub(r"\D", "", text)
    phones = [p for p in job["contact_phones"] if len(re.sub(r"\D", "", p)) >= 8 and re.sub(r"\D", "", p)[-8:] in digits]
    if len(phones) < len(job["contact_phones"]):
        checks.append(f"contact_phones: {len(job['contact_phones']) - len(phones)} not in the post, dropped")
    job["contact_phones"] = phones
    if job["careers_page"] and not _shown_in(job["careers_page"].split("://")[-1].rstrip("/"), seen):
        checks.append("careers_page dropped: not in the post")
        job["careers_page"] = ""

    cls = result["hiring_class"]
    own = _unquoted(text)
    if _SEEKER.search(own) and not _EMPLOYER.search(own):
        if cls != "job_seeker":
            checks.append(f"{cls} → job_seeker: the author is looking for work")
        cls = "job_seeker"
    elif cls == "confirmed_opening":
        role = bool(job["title"]) and bool(_ROLE.search(own) or _shown_in(job["title"], words))
        route = bool(links or _EMAIL.search(text) or _ROUTE.search(own))
        voice = bool(_COMPANY_VOICE.search(own)) or a["person_role"] in _VOUCHED or _own_voice(text, author, links)
        if not _HIRING.search(own):
            cls = "discussion"
            checks.append("confirmed_opening → discussion: no hiring words in the post")
        elif not role:
            cls = "hiring_signal"
            checks.append("confirmed_opening → hiring_signal: no role named")
        elif not route:
            cls = "hiring_signal"
            checks.append("confirmed_opening → hiring_signal: no way to apply (link, email, DM, careers page)")
        elif not voice:
            cls = "hiring_signal"
            checks.append("confirmed_opening → hiring_signal: not written by the company or someone at it")
    result["hiring_class"] = cls
    result["checks"] = checks
    return result


# ── Running it ──────────────────────────────────────────────────
def analyse_posts(posts: list[dict], profile: str, generate: Callable[[str], tuple[str | None, str]],
                  batch: int = 10) -> dict[str, dict]:
    """
    {post id: analysis} for every post. `generate(prompt) -> (text, provider)` is the AI call. A post the model left
    out or answered badly is asked again once (alone with the other failures), then marked unanalysed.
    """
    out: dict[str, dict] = {}
    pending = list(posts)
    for attempt in (1, 2):
        failed: list[dict] = []
        for i in range(0, len(pending), max(1, batch)):
            chunk = pending[i:i + max(1, batch)]
            raw, provider = generate(build_prompt(chunk, profile))
            answers = parse_answer(raw)
            for post in chunk:
                result = validate(answers.get(str(post["post_id"]), {}))
                if result is None:
                    failed.append(post)
                    continue
                out[post["post_id"]] = {**apply_rules(result, post), "status": "analysed", "provider": provider,
                                        "version": VERSION, "at": datetime.now(UTC).replace(tzinfo=None)}
        if failed and attempt == 1:
            log.info(f"{TAG} {len(failed)} posts not answered properly: asking once more")
        pending = failed
        if not pending:
            break
    for post in pending:
        out[post["post_id"]] = {"status": "unanalysed", "reason": "no valid answer after a retry", "version": VERSION,
                                "at": datetime.now(UTC).replace(tzinfo=None)}
    return out


# ── Measuring the AI against labelled posts ─────────────────────
LABELLED_FILE = Path(__file__).with_name("data") / "labelled_posts.json"


def labelled_posts(path: Path | None = None) -> list[dict]:
    """The made-up labelled posts as post dicts (post_id, text, author, links) with their `label`."""
    data = json.loads((path or LABELLED_FILE).read_text(encoding="utf-8"))
    return [{"post_id": p["id"], "text": p["text"], "author": p.get("author") or {}, "links": p.get("links") or [],
             "label": p["label"]} for p in data["posts"]]


def evaluate(generate: Callable[[str], tuple[str | None, str]], profile: str, batch: int = 10,
             posts: list[dict] | None = None) -> dict:
    """
    Run the analysis on the labelled posts and compare. Passes with ≥ 90% right hiring classes and NO job seeker or
    discussion ever called confirmed_opening.
    """
    posts = posts or labelled_posts()
    got = analyse_posts(posts, profile, generate, batch=batch)
    rows: list[dict] = []
    confusion: dict[tuple[str, str], int] = {}
    for p in posts:
        a = got.get(p["post_id"], {})
        predicted = a.get("hiring_class", "unanalysed") if a.get("status") == "analysed" else "unanalysed"
        rows.append({"id": p["post_id"], "label": p["label"], "predicted": predicted, "checks": a.get("checks", [])})
        confusion[(p["label"], predicted)] = confusion.get((p["label"], predicted), 0) + 1
    right = sum(1 for r in rows if r["label"] == r["predicted"])
    unsafe = [r for r in rows if r["predicted"] == "confirmed_opening" and r["label"] in ("job_seeker", "discussion")]
    accuracy = right / len(rows) if rows else 0.0
    return {"total": len(rows), "right": right, "accuracy": accuracy, "unsafe": unsafe, "rows": rows,
            "confusion": confusion, "passed": accuracy >= 0.9 and not unsafe}
