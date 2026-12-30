"""
engine/mcp/data.py — what the MCP server reads from your local data, as small, plain dicts an AI assistant can use.

Everything here reads your own MongoDB (and the CSV files in exports/); the only write is save_label (an AI's or
your "fits me / doesn't" note on a job, in `ai_job_labels`). Nothing is sent, applied to or posted.

Sources joined into one job list (each job's id says where it came from):
  naukri:<job_id>     naukri_scraped_jobs (+ naukri_applied_jobs for its status)
  wellfound:<job_id>  wf_scraped_jobs     (+ wf_applied_jobs)
  linkedin:<id>       linkedin_job_leads  (hiring posts the LinkedIn bot saved)
Plus: career-site applications (ats_applications), LinkedIn emails and replies, Company Intel, Referral Radar.

Privacy: emails and phone numbers are masked (h***@acme.com, +91 98•••••10) unless MCP_SHOW_CONTACTS=true, and
referral people are shown by first name only. Your profile's contact details and keys are never returned.
"""

from __future__ import annotations

import csv
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any

LABELS = "ai_job_labels"
POSTS = "scraped_posts"
MAX_LIMIT = 50
_EMAIL = re.compile(r"([A-Za-z0-9._%+-])[A-Za-z0-9._%+-]*@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
# a phone: optional +country code, then digits in at most 3 groups split by one space or hyphen. Not a salary
# (8,00,000), a date, a time, or a number inside a link or id (letters, / = . : next to it).
_PHONE = re.compile(r"(?<![\w/=.:+-])(\+?(?:\d{1,3}[\s-]?)?\d{3,5}[\s-]?\d{3,4}[\s-]?\d{2,4})(?![\w/])")
SOURCES = {"naukri": ("naukri_scraped_jobs", "naukri_applied_jobs"),
           "wellfound": ("wf_scraped_jobs", "wf_applied_jobs"),
           "linkedin": ("linkedin_job_leads", "")}


# ── small helpers ────────────────────────────────────────────
def _now() -> datetime:
    return datetime.now(UTC)


def _aware(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _day(value) -> str:
    d = _aware(value)
    return d.strftime("%Y-%m-%d") if d else ""


def _limit(n: int | None, default: int = 20) -> int:
    try:
        return max(1, min(MAX_LIMIT, int(n or default)))
    except (TypeError, ValueError):
        return default


def _cut(text, n: int) -> str:
    t = " ".join(str(text or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"


def mask(text, show: bool = False) -> str:
    """Emails and phone numbers in `text` masked (unless show)."""
    t = str(text or "")
    if show:
        return t
    t = _EMAIL.sub(lambda m: f"{m.group(1)}***@{m.group(2)}", t)

    def phone(m):
        raw = m.group(1)
        digits = re.sub(r"\D", "", raw)
        n = len(digits)
        looks = 10 <= n <= 13 if raw.startswith("+") else \
            (n == 10 and digits[0] in "6789") or (n == 11 and digits[0] == "0") or (n == 12 and digits.startswith("91"))
        return digits[:2] + "•" * (n - 4) + digits[-2:] if looks else raw
    return _PHONE.sub(phone, t)


def _masked_list(values, show: bool) -> list[str]:
    return [mask(v, show) for v in (values or []) if v]


def _since(days: int | None) -> datetime | None:
    try:
        d = int(days or 0)
    except (TypeError, ValueError):
        d = 0
    return _now() - timedelta(days=d) if d > 0 else None


# ── profile ──────────────────────────────────────────────────
def profile_facts(cfg) -> dict:
    """Who the jobs are for: role, skills, experience, targets and places. No contact details, no keys."""
    g = lambda k, d="": getattr(cfg, k, d) or d  # noqa: E731
    return {"profile": g("PROFILE_NAME", "default"), "role": g("YOUR_ROLE"), "skills": g("YOUR_SKILLS"),
            "experience": g("YOUR_EXPERIENCE"), "relevant_experience": g("RELEVANT_EXPERIENCE"),
            "max_job_experience_years": g("MAX_TARGET_EXPERIENCE", ""),
            "target_role_keywords": list(g("TARGET_ROLE_KEYWORDS", []) or [])[:40],
            "skip_title_words": list(g("EXCLUDE_TITLE_KEYWORDS", []) or [])[:40],
            "projects": _cut(g("YOUR_PROJECTS"), 1500), "education": g("HIGHEST_QUALIFICATION") or g("YOUR_EDUCATION"),
            "location": g("CURRENT_LOCATION") or g("YOUR_LOCATION"), "willing_to_relocate": g("WILLING_TO_RELOCATE"),
            "notice_period": g("NOTICE_PERIOD") or g("YOUR_NOTICE_PERIOD")}


# ── jobs ─────────────────────────────────────────────────────
def _labels(db, profile: str, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    return {d["job_id"]: d for d in db[LABELS].find({"profile": profile, "job_id": {"$in": ids}}, {"_id": 0})}


def _applied(db, source: str, job_ids: list[str]) -> dict[str, str]:
    col = SOURCES[source][1]
    if not col or not job_ids:
        return {}
    out: dict[str, str] = {}
    for d in db[col].find({"job_id": {"$in": job_ids}}, {"_id": 0, "job_id": 1, "status": 1}):
        out[str(d.get("job_id"))] = str(d.get("status") or "handled")
    return out


def _job_row(source: str, d: dict, show: bool) -> dict:
    if source == "linkedin":
        return {"id": f"linkedin:{d.get('_id')}", "source": "linkedin", "title": _cut(d.get("job_title"), 120),
                "company": d.get("company") or "", "posted_by": d.get("poster_name") or "",
                "location": _cut(d.get("location"), 80), "experience": d.get("experience_required") or "",
                "posted": _day(d.get("created_at") or d.get("updated_at")), "url": d.get("post_url") or "",
                "emails": _masked_list(d.get("emails"), show), "apply_links": list(d.get("job_links") or [])[:5]}
    return {"id": f"{source}:{d.get('job_id')}", "source": source, "title": _cut(d.get("title"), 120),
            "company": d.get("company") or "", "location": _cut(d.get("location"), 80),
            "experience": d.get("experience") or "", "posted": _day(d.get("posted_at") or d.get("scraped_at")),
            "url": d.get("apply_url") or d.get("url") or ""}


def _date_field(source: str) -> list[str]:
    """When a job was posted, best first. LinkedIn leads: when the bot first saved the post (created_at)."""
    return ["created_at"] if source == "linkedin" else ["posted_at", "scraped_at"]


def _window(source: str, since: datetime | None) -> dict:
    """The date part of the query: posted in the window, or (no posting date saved) found in it."""
    if since is None:
        return {}
    gte = {"$gte": since.replace(tzinfo=None)}
    if source == "linkedin":
        return {"created_at": gte}
    return {"$or": [{"posted_at": gte}, {"posted_at": None, "scraped_at": gte}]}


def search_jobs(db, profile: str, source: str = "all", query: str = "", days: int = 30, applied: str = "any",
                limit: int = 20, offset: int = 0, show: bool = False) -> dict:
    """Saved jobs from every source (or one), newest first, with their application status and your label."""
    sources = list(SOURCES) if source in ("", "all", None) else [source]
    bad = [s for s in sources if s not in SOURCES]
    if bad:
        return {"error": f"unknown source {bad[0]!r}: use all, naukri, wellfound or linkedin"}
    since, n = _since(days), _limit(limit)
    rows: list[tuple[datetime, dict]] = []
    for s in sources:
        col, _ = SOURCES[s]
        parts = [_window(s, since)]
        if query.strip():
            rx = {"$regex": re.escape(query.strip()), "$options": "i"}
            fields = ["job_title", "company", "poster_name", "location", "search_query"] if s == "linkedin" else \
                ["title", "company", "description", "location"]
            parts.append({"$or": [{f: rx} for f in fields]})
        q: dict[str, Any] = {"$and": [p for p in parts if p]} if any(parts) else {}
        sort_key = "created_at" if s == "linkedin" else "scraped_at"      # a field every saved job has
        docs = list(db[col].find(q).sort(sort_key, -1).limit(500))
        status = _applied(db, s, [str(d.get("job_id")) for d in docs if d.get("job_id")])
        for d in docs:
            when = next((_aware(d.get(f)) for f in _date_field(s) if _aware(d.get(f))), None)
            if since and (when is None or when < since):
                continue
            row = _job_row(s, d, show)
            row["applied"] = status.get(str(d.get("job_id")), "") if s != "linkedin" else ""
            if (applied == "yes" and not row["applied"]) or (applied == "no" and row["applied"]):
                continue
            rows.append((when or datetime.min.replace(tzinfo=UTC), row))
    rows.sort(key=lambda r: r[0], reverse=True)
    start = max(0, int(offset or 0))
    page = [r for _, r in rows[start: start + n]]
    labels = _labels(db, profile, [r["id"] for r in page])
    for r in page:
        lab = labels.get(r["id"])
        r["label"] = ({"fit": lab.get("fit"), "reason": lab.get("reason", "")} if lab else None)
    nxt = start + len(page)
    return {"jobs": page, "count": len(page), "matched": len(rows), "next_offset": nxt if nxt < len(rows) else None}


def get_job(db, profile: str, job_id: str, show: bool = False) -> dict:
    """One job in full: description or post text (cut at 6,000 characters), status, links and your label."""
    source, _, key = str(job_id or "").partition(":")
    if source not in SOURCES or not key:
        return {"error": "job_id looks like naukri:123, wellfound:456 or linkedin:<id> (from search_jobs)"}
    col, applied_col = SOURCES[source]
    if source == "linkedin":
        try:
            from bson import ObjectId
            d = db[col].find_one({"_id": ObjectId(key)})
        except Exception:
            d = None
    else:
        d = db[col].find_one({"job_id": key}) or (db[col].find_one({"job_id": int(key)}) if key.isdigit() else None)
    if not d:
        return {"error": f"no saved job {job_id}"}
    out = _job_row(source, d, show)
    if source == "linkedin":        # the lead keeps the parts; the post's own text is in scraped_posts
        post = db[POSTS].find_one({"post_url": d.get("post_url")}, {"post_text": 1}) if d.get("post_url") else None
        text = (post or {}).get("post_text") or d.get("post_text")
    else:
        text = d.get("description")
    out["text"] = mask(_cut(text, 6000), show)
    if source == "linkedin":
        out["poster_profile"] = d.get("poster_profile_url") or ""
        out["apply_links"] = [{"url": a.get("url", ""), "kind": a.get("kind", ""), "ats": a.get("ats", "")}
                              for a in (d.get("apply_links") or []) if isinstance(a, dict)][:10]
        out["phones"] = _masked_list(d.get("phones"), show)
    else:
        out["salary"] = d.get("salary") or ""
        out["min_experience"] = d.get("min_exp")
        if applied_col:
            app = db[applied_col].find_one({"job_id": d.get("job_id")}, {"_id": 0})
            out["application"] = ({"status": app.get("status"), "message": _cut(app.get("message"), 300),
                                   "when": _day(app.get("applied_at") or app.get("updated_at"))} if app else None)
    lab = db[LABELS].find_one({"profile": profile, "job_id": out["id"]}, {"_id": 0})
    out["label"] = {"fit": lab.get("fit"), "reason": lab.get("reason", "")} if lab else None
    return out


def save_label(db, profile: str, job_id: str, fit: bool, reason: str = "", by: str = "mcp") -> dict:
    """Remember whether a job fits (an eval set for job matching later). The only write the server makes."""
    source, _, key = str(job_id or "").partition(":")
    if source not in SOURCES or not key:
        return {"error": "job_id looks like naukri:123, wellfound:456 or linkedin:<id> (from search_jobs)"}
    found = get_job(db, profile, job_id)
    if "error" in found:
        return {"error": f"no saved job {job_id}: use an id from search_jobs"}
    doc = {"profile": profile, "job_id": job_id, "source": source, "fit": bool(fit), "title": found.get("title", ""),
           "company": found.get("company", ""),
           "reason": _cut(reason, 300), "by": _cut(by, 40) or "mcp", "at": _now()}
    db[LABELS].update_one({"profile": profile, "job_id": job_id}, {"$set": doc}, upsert=True)
    return {"saved": True, "job_id": job_id, "fit": bool(fit)}


def list_labels(db, profile: str, limit: int = 50, offset: int = 0) -> dict:
    docs = list(db[LABELS].find({"profile": profile}, {"_id": 0}).sort("at", -1))
    start = max(0, int(offset or 0))
    page = docs[start: start + _limit(limit, 50)]
    fit = sum(1 for d in docs if d.get("fit"))
    return {"labels": [{"job_id": d["job_id"], "title": d.get("title", ""), "company": d.get("company", ""),
                        "fit": d.get("fit"), "reason": d.get("reason", ""), "by": d.get("by"),
                        "when": _day(d.get("at"))} for d in page],
            "total": len(docs), "fit": fit, "not_fit": len(docs) - fit}


# ── applications, emails, replies ────────────────────────────
def applications(db, profile: str, source: str = "all", status: str = "", days: int = 30, limit: int = 20) -> dict:
    """What was applied to: Naukri, Wellfound and career sites (--ats-apply), newest first."""
    since, n = _since(days), _limit(limit)
    plan = {"naukri": ("naukri_applied_jobs", {}, "applied_at"), "wellfound": ("wf_applied_jobs", {}, "applied_at"),
            "career_sites": ("ats_applications", {"profile": profile}, "at")}
    if source not in ("", "all", None):
        if source not in plan:
            return {"error": "source is all, naukri, wellfound or career_sites"}
        plan = {source: plan[source]}
    rows = []
    for name, (col, base, when_key) in plan.items():
        q: dict[str, Any] = dict(base)
        if status:
            q["status"] = status
        if since:
            q[when_key] = {"$gte": since.replace(tzinfo=None)}
        for d in db[col].find(q, {"_id": 0}).sort(when_key, -1).limit(500):
            when = _aware(d.get(when_key))
            if since and (when is None or when < since):
                continue
            rows.append((when or datetime.min.replace(tzinfo=UTC),
                         {"source": name, "title": _cut(d.get("title"), 120), "company": d.get("company") or "",
                          "status": d.get("status") or "", "message": _cut(d.get("message") or d.get("why"), 200),
                          "url": d.get("url") or d.get("apply_url") or d.get("company_site_url") or "",
                          "when": _day(when)}))
    rows.sort(key=lambda r: r[0], reverse=True)
    by_status: dict[str, int] = {}
    for _, r in rows:
        by_status[r["status"]] = by_status.get(r["status"], 0) + 1
    return {"applications": [r for _, r in rows[:n]], "matched": len(rows), "by_status": by_status}


def linkedin_outreach(db, days: int = 30, replied_only: bool = False, limit: int = 20, show: bool = False) -> dict:
    """Cold emails the LinkedIn bot sent (masked addresses), with whether each got a reply."""
    since, n = _since(days), _limit(limit)
    q: dict[str, Any] = {"status": "replied"} if replied_only else {}
    if since:
        q["sent_at"] = {"$gte": since.replace(tzinfo=None)}
    docs = list(db["sent_emails"].find(q, {"_id": 0, "body": 0}).sort("sent_at", -1).limit(n))
    urls = [d["post_url"] for d in docs if d.get("post_url")]
    leads = {d["post_url"]: d for d in db["linkedin_job_leads"].find({"post_url": {"$in": urls}},
                                                                       {"post_url": 1, "job_title": 1,
                                                                        "poster_name": 1})} if urls else {}
    total = db["sent_emails"].count_documents({})
    replied = db["sent_emails"].count_documents({"status": "replied"})
    return {"emails": [{"to": mask(d.get("email"), show), "subject": _cut(d.get("subject"), 140),
                        "status": d.get("status") or "sent", "sent": _day(d.get("sent_at")),
                        "job": _cut((leads.get(d.get("post_url")) or {}).get("job_title"), 100),
                        "posted_by": (leads.get(d.get("post_url")) or {}).get("poster_name") or "",
                        "post": d.get("post_url") or ""} for d in docs],
            "all_time": {"sent": total, "replied": replied,
                         "reply_rate": f"{replied / total * 100:.1f}%" if total else "0%"}}


def replies(db, days: int = 60, limit: int = 20, show: bool = False) -> dict:
    """Replies found in your mailbox to the LinkedIn emails (newest first; automatic answers left out)."""
    since, n = _since(days), _limit(limit)
    q: dict[str, Any] = {"kind": "reply"}
    if since:
        q["received_at"] = {"$gte": since.replace(tzinfo=None)}
    docs = list(db["email_responses"].find(q, {"_id": 0}).sort("received_at", -1).limit(n))
    return {"replies": [{"from": mask(d.get("from_name") or "", show) or mask(d.get("from_email"), show),
                         "email": mask(d.get("from_email"), show), "you_emailed": mask(d.get("email"), show),
                         "subject": _cut(d.get("subject"), 140), "preview": mask(_cut(d.get("snippet"), 300), show),
                         "received": _day(d.get("received_at")), "post": d.get("post_url") or ""} for d in docs],
            "count": len(docs)}


# ── Company Intel and Referral Radar ─────────────────────────
def _funding(f) -> dict:
    if not isinstance(f, dict):
        return {}
    rounds = [{"round": r.get("round") or "", "amount": r.get("amount")} for r in (f.get("rounds") or [])
              if isinstance(r, dict)][:5]
    val = f.get("valuation")
    return {k: v for k, v in {"rounds": rounds, "valuation": val.get("amount") if isinstance(val, dict) else val,
                              "market_cap_usd": f.get("market_cap_usd")}.items() if v}


def company(db, collection: str, name: str, show: bool = False) -> dict:
    """What Company Intel saved about a company (name or domain): what it does, size, place, funding, founders
    (names and titles), open roles (the ones fitting you first) and published emails (masked)."""
    term = str(name or "").strip()
    if not term:
        return {"error": "give a company name or domain"}
    rx = {"$regex": re.escape(term), "$options": "i"}
    docs = list(db[collection].find({"$or": [{"name": rx}, {"domain": rx}, {"website": rx}]}, {"_id": 0}).limit(5))
    if not docs:
        return {"error": f"Company Intel has nothing saved for {term!r} (run --company-intel --domain <site>)"}
    exact = [x for x in docs if term.lower() in (str(x.get("name") or "").lower(), str(x.get("domain") or "").lower())]
    d = (exact or docs)[0]
    info = d.get("company") if isinstance(d.get("company"), dict) else {}
    relevant = [j for j in (d.get("relevant_jobs") or []) if isinstance(j, dict)]
    seen = {j.get("url") for j in relevant}
    others = [j for j in (d.get("jobs") or []) if isinstance(j, dict) and j.get("url") not in seen]
    roles = [{"title": _cut(j.get("title"), 120), "location": _cut(j.get("location"), 60), "url": j.get("url") or "",
              "fits_you": j in relevant} for j in (relevant + others)[:20]]
    return {"name": d.get("name") or term, "domain": d.get("domain") or "", "website": d.get("website") or "",
            "about": mask(_cut(info.get("overview") or d.get("description"), 1500), show),
            "location": _cut(d.get("wikidata_hq") or info.get("location") or d.get("location"), 120),
            "team_size": info.get("team_size") or d.get("employees") or "", "founded": d.get("founded") or "",
            "stage": info.get("stage") or "", "yc_batch": info.get("yc_batch") or "",
            "funding": _funding(d.get("funding")),
            "founders": [{"name": f.get("name", ""), "title": f.get("title", "")} for f in (d.get("founders") or [])
                         if isinstance(f, dict)][:6],
            "careers_page": d.get("careers_url") or "", "open_roles": roles,
            "roles_saved": len(d.get("jobs") or []), "roles_fitting_you": len(relevant),
            "emails": _masked_list([e.get("email") if isinstance(e, dict) else e for e in (d.get("emails") or [])][:10],
                                   show),
            "researched": _day(d.get("researched_at")),
            "other_matches": [x.get("name") or x.get("domain") for x in docs if x is not d]}


def referral_asks(db, profile: str, status: str = "", limit: int = 20) -> dict:
    """Referral Radar's asks: first name, their title and company, score, why, status (no links or emails)."""
    q: dict[str, Any] = {"profile": profile}
    if status:
        q["status"] = status
    docs = list(db["referral_asks"].find(q, {"_id": 0}).sort("score", -1).limit(_limit(limit)))
    counts: dict[str, int] = {}
    for d in db["referral_asks"].find({"profile": profile}, {"status": 1}):
        counts[str(d.get("status"))] = counts.get(str(d.get("status")), 0) + 1
    return {"asks": [{"id": d.get("id"), "status": d.get("status"), "score": d.get("score"),
                      "first_name": d.get("first_name") or str(d.get("name") or "").split(" ")[0],
                      "title": _cut(d.get("title"), 100), "company": d.get("company") or "",
                      "send_as": d.get("send_as") or "message", "why": list(d.get("why") or [])[:5],
                      "intro_via_first_name": str(d.get("via") or "").split(" ")[0],
                      "roles": [j.get("title") for j in (d.get("jobs") or []) if isinstance(j, dict)][:3]}
                     for d in docs], "by_status": counts}


# ── overview ─────────────────────────────────────────────────
def overview(db, profile: str) -> dict:
    """Counts across every source: jobs saved, applications, emails, replies, referral asks, labels."""
    def n(col: str, q: dict | None = None) -> int:
        try:
            return int(db[col].count_documents(q or {}))
        except Exception:
            return 0
    week = (_now() - timedelta(days=7)).replace(tzinfo=None)
    return {"naukri": {"jobs_saved": n("naukri_scraped_jobs"), "applications": n("naukri_applied_jobs"),
                       "applied": n("naukri_applied_jobs", {"status": "applied"})},
            "wellfound": {"jobs_saved": n("wf_scraped_jobs"), "applications": n("wf_applied_jobs"),
                          "applied": n("wf_applied_jobs", {"status": "applied"})},
            "career_sites": {"applications": n("ats_applications", {"profile": profile}),
                             "applied": n("ats_applications", {"profile": profile, "status": "applied"})},
            "linkedin": {"hiring_posts": n("linkedin_job_leads"), "emails_sent": n("sent_emails"),
                         "sent_last_7_days": n("sent_emails", {"sent_at": {"$gte": week}}),
                         "replied": n("sent_emails", {"status": "replied"})},
            "referrals": {"asks": n("referral_asks", {"profile": profile}),
                          "people_known": n("referral_people", {"profile": profile})},
            "labels": {"jobs_labelled": n(LABELS, {"profile": profile}),
                       "fit": n(LABELS, {"profile": profile, "fit": True})}}


# ── exports/ (the CSV files the runs write) ──────────────────
def list_exports(folder: str) -> dict:
    if not os.path.isdir(folder):
        return {"files": []}
    out = []
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if os.path.isfile(path) and name.lower().endswith(".csv"):
            st = os.stat(path)
            out.append({"file": name, "kb": round(st.st_size / 1024, 1),
                        "modified": datetime.fromtimestamp(st.st_mtime, UTC).strftime("%Y-%m-%d %H:%M")})
    return {"files": out}


def read_export(folder: str, file: str, query: str = "", offset: int = 0, limit: int = 20, show: bool = False) -> dict:
    """Rows of one CSV in exports/ (only files directly in that folder), emails and phones masked."""
    name = os.path.basename(str(file or ""))
    if not name or name != file or not name.lower().endswith(".csv"):
        return {"error": "give a .csv file name from list_exports (no folders)"}
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        return {"error": f"no {name} in exports/"}
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        reader = csv.DictReader(f)
        rows = []
        q = query.strip().lower()
        for row in reader:
            if q and q not in " ".join(str(v) for v in row.values()).lower():
                continue
            rows.append(row)
    start, n = max(0, int(offset or 0)), _limit(limit)
    page = [{k: mask(_cut(v, 500), show) for k, v in r.items() if k} for r in rows[start:start + n]]
    nxt = start + len(page)
    return {"file": name, "columns": list(rows[0].keys()) if rows else [], "rows": page, "matched": len(rows),
            "next_offset": nxt if nxt < len(rows) else None}
