"""
engine/radar/handoff.py
What X Radar hands to the tools you already use. Platform-neutral: works on saved discoveries.

  email drafts   a confirmed opening in X_RADAR_MIN_BUCKET_EMAIL (act_now) or better, with a checked public email
                 (written in the post, or in the author's bio) → one email for your Drafts. Every address goes
                 through the shared mailer: an address any platform or profile already emailed or drafted, or on
                 your do-not-contact list, is never emailed again. One email per company; a company Company Intel
                 outreach already contacted is skipped, and outreach skips a company X Radar emailed.
  apply links    each working apply link of a discovery in X_RADAR_MIN_BUCKET_LINKS (watch) or better → --apply-links,
                 with what the link check already found (source "x")
  Company Intel  each researched company is tagged with the X discoveries that named it (source "x_radar")
"""

from __future__ import annotations

from engine.applylinks.links import classify, host_of, normalize
from engine.radar.score import BUCKET_NAMES

APPLY_KINDS = ("ats", "form", "careers", "job_site", "linkedin_job")
CHECK_FIELDS = ("state", "note", "job", "fits", "fit_roles", "board_roles", "board", "checked_at")
OUTREACH_BUSY = ("sent", "sending", "approved", "gmail_draft", "drafted")


def bucket_at_least(bucket: str | None, minimum: str) -> bool:
    """act_now ≥ worth_a_look ≥ watch ≥ archived."""
    if bucket not in BUCKET_NAMES or minimum not in BUCKET_NAMES:
        return False
    return BUCKET_NAMES.index(bucket) <= BUCKET_NAMES.index(minimum)


def buckets_from(minimum: str) -> list[str]:
    return [b for b in BUCKET_NAMES if bucket_at_least(b, minimum)]


# ── email drafts ────────────────────────────────────────────────


def _checked(emails: list[dict]) -> list[str]:
    return [e["email"] for e in emails or [] if e.get("status") == "public_verified" and e.get("email")]


def email_candidates(posts: list[dict], people: dict[str, dict], min_bucket: str, limit: int,
                     busy_company=None) -> tuple[list[dict], dict[str, int]]:
    """
    ([{post, email, source, domain}], skipped reasons): best discoveries first, one per address and one per company,
    at most `limit`. `busy_company(domain)` says why a company is already being contacted elsewhere (or '').
    """
    chosen: list[dict] = []
    skipped: dict[str, int] = {}
    emails_seen: set[str] = set()
    domains_seen: set[str] = set()

    def skip(why: str) -> None:
        skipped[why] = skipped.get(why, 0) + 1

    for post in sorted(posts, key=lambda p: -float((p.get("scores") or {}).get("priority") or 0)):
        if len(chosen) >= limit:
            break
        if (post.get("analysis") or {}).get("hiring_class") != "confirmed_opening":
            continue
        if not bucket_at_least(post.get("bucket"), min_bucket):
            continue
        if (post.get("handoff") or {}).get("email"):
            continue
        handle = ((post.get("author") or {}).get("handle") or "").lower()
        options = [(e, "post") for e in _checked((post.get("extracted") or {}).get("emails") or [])]
        options += [(e, "author's bio") for e in _checked((people.get(handle) or {}).get("emails") or [])]
        options = [(e, s) for e, s in options if e not in emails_seen]
        if not options:
            skip("no checked email in the post or bio")
            continue
        email, source = options[0]
        domain = (post.get("company") or {}).get("domain") or email.split("@", 1)[1]
        if domain in domains_seen:
            skip("another discovery of the same company is emailed this run")
            continue
        busy = busy_company(domain) if busy_company else ""
        if busy:
            skip(busy)
            continue
        emails_seen.add(email)
        domains_seen.add(domain)
        chosen.append({"post": post, "email": email, "source": source, "domain": domain})
    return chosen, skipped


def email_post_text(post: dict) -> str:
    """What the email writer reads about the opening: the post, plus the role and company the analysis found."""
    a = post.get("analysis") or {}
    job = a.get("job") or {}
    company = (post.get("company") or {}).get("name") or (a.get("author") or {}).get("company_name") or ""
    lines = [post.get("text") or ""]
    if job.get("title"):
        lines.append(f"Role: {job['title']}")
    if company:
        lines.append(f"Company: {company}")
    lines.append(f"Seen on X: {post.get('post_url', '')}")
    return "\n".join(x for x in lines if x)


# ── apply links ─────────────────────────────────────────────────


def apply_link_records(post: dict) -> list[dict]:
    """The --apply-links records of one discovery: its working apply links, with what their check found."""
    out: list[dict] = []
    author = post.get("author") or {}
    company = (post.get("company") or {}).get("name") or ((post.get("analysis") or {}).get("author") or {}).get(
        "company_name") or ""
    why = (post.get("why_it_matters") or {}).get("text") or ""
    for link in (post.get("extracted") or {}).get("links") or []:
        if link.get("dead") or link.get("state") in ("not_apply", "short_unresolved"):
            continue
        url = normalize(link.get("resolved_url") or link.get("url") or "")
        if not url:
            continue
        info = classify(url)
        if info["kind"] not in APPLY_KINDS or any(r["url"] == url for r in out):
            continue
        rec = {"url": url, **info, "host": host_of(url), "hint": "apply", "source": "x",
               "post_url": post.get("post_url") or "", "poster": f"@{author['handle']}" if author.get("handle") else "",
               "company": company, "snippet": (why or (post.get("text") or ""))[:160]}
        if link.get("checked_at"):
            rec.update({k: link[k] for k in CHECK_FIELDS if k in link})
        out.append(rec)
    return out


def collect_apply_links(posts: list[dict], store, profile: str) -> dict[str, int]:
    """Add every discovery's apply links to the --apply-links store (ApplyLinkStore). Re-running adds only new ones."""
    stats = {"discoveries": 0, "links": 0, "new": 0}
    for post in posts:
        recs = apply_link_records(post)
        if not recs:
            continue
        stats["discoveries"] += 1
        for rec in recs:
            stats["links"] += 1
            stats["new"] += int(bool(store.add(rec, profile)))
    return stats


# ── Company Intel ───────────────────────────────────────────────


def company_tags(posts: list[dict]) -> dict[str, dict]:
    """domain → what X Radar knows about it: how many discoveries, the best bucket, the latest post."""
    out: dict[str, dict] = {}
    for post in posts:
        domain = (post.get("company") or {}).get("domain")
        if not domain:
            continue
        cur = out.setdefault(domain, {"discoveries": 0, "best_bucket": ARCHIVED_LAST, "post_urls": []})
        cur["discoveries"] += 1
        if bucket_at_least(post.get("bucket"), cur["best_bucket"]):
            cur["best_bucket"] = post.get("bucket")
        if post.get("post_url") and len(cur["post_urls"]) < 5:
            cur["post_urls"].append(post["post_url"])
    return out


ARCHIVED_LAST = BUCKET_NAMES[-1]
