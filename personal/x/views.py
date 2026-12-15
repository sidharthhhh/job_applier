"""
personal/x/views.py
X Radar's read-only views and data upkeep (no browsing, no AI):

  --x-radar --digest          today's digest + the trends: HTML and CSV under exports/
  --x-radar --trends          rising topics and technologies, fields, companies seen most
  --x-radar --entity NAME     everything about a company (domain or name) or a person (@handle)
  --x-radar --export          CSV files: discoveries, people, emails, phones, links
  --x-radar --forget HANDLE   delete a person and their posts, and never save them again
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from engine.core.config import Config
from engine.core.log import get_logger
from engine.core.paths import data_path
from personal.x.config import XConfig

log = get_logger(__name__)
TAG = "[X Radar]"


def _export_dir() -> Path:
    return Path(data_path("exports"))


def _stem(name: str, day: datetime | None = None) -> str:
    profile = Config.PROFILE_NAME if Config.PROFILE_NAME not in ("", "default") else ""
    return f"x_radar{'_' + profile if profile else ''}_{name}_{(day or datetime.now()):%Y-%m-%d}"


def digest_command(out_dir: Path | None = None, now=None) -> dict:
    """Write today's digest (HTML + CSV) and print a short summary. Returns the paths and counts."""
    from engine.radar import digest as dg
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    store = XStore()
    try:
        recent = store.posts_since(max(cfg.DIGEST_DAYS, 7 * (dg.TREND_WEEKS + 1)))
    finally:
        store.close()
    sections = dg.build(recent, now, cfg.DIGEST_DAYS)
    tr = dg.trends(recent, now)
    folder = out_dir or _export_dir()
    folder.mkdir(parents=True, exist_ok=True)
    html_path = folder / f"{_stem('digest')}.html"
    html_path.write_text(dg.render_html(sections, tr, f"X Radar digest — {Config.PROFILE_NAME}"), encoding="utf-8")
    csv_path = dg.write_csv(folder / f"{_stem('digest')}.csv", [r for k in dg.SECTION_NAMES for r in sections[k]],
                            dg.CSV_FIELDS)
    counts = {k: len(v) for k, v in sections.items()}
    log.info(f"{TAG} 📰 Digest of the last {cfg.DIGEST_DAYS:g} day(s): "
             + ", ".join(f"{name} {counts[k]}" for k, name, _ in dg.SECTIONS))
    log.info(f"{TAG}    {html_path}\n{TAG}    {csv_path}")
    return {"html": html_path, "csv": csv_path, "counts": counts, "trends": tr}


def trends_command(now=None) -> dict:
    from engine.radar import digest as dg
    from personal.x.database.mongo_handler import XStore

    store = XStore()
    try:
        tr = dg.trends(store.posts_since(7 * (dg.TREND_WEEKS + 1)), now)
    finally:
        store.close()
    log.info(f"\n{TAG} Trends: the last 7 days against the weekly average of the {dg.TREND_WEEKS} weeks before")
    if not tr["rising"]:
        log.info("  Not enough posts yet (a term needs 2 posts this week).")
    for r in tr["rising"]:
        log.info(f"  {r['term']:<28} {r['this_week']:>3} this week, {r['weekly_before']:>4} a week before  ×{r['change']}")
    if tr["fields"]:
        log.info("\n  Your fields: " + ", ".join(f"{f['field']} {f['this_week']} (was {f['weekly_before']}/week)"
                                               for f in tr["fields"]))
    if tr["companies"]:
        log.info("\n  Companies seen most this week: " + ", ".join(f"{c['company']} {c['discoveries']}"
                                                                for c in tr["companies"]))
    return tr


def _company_research(domain: str) -> tuple[dict | None, dict | None]:
    """(Company Intel's profile, its outreach record) for a domain; (None, None) when the store can't be opened."""
    try:
        from engine.research.config import CompanyIntelConfig as CI
        from engine.research.outreach.storage import OutreachStore
        from personal.x.main import _company_db
        cdb = _company_db()
    except Exception:
        return None, None
    try:
        prof = cdb.col.find_one({"domain": domain}, {"_id": 0})
        outreach = OutreachStore(cdb.client[CI.MONGO_DB]).get(domain)
        return prof, outreach
    except Exception:
        return None, None
    finally:
        cdb.close()


def _post_line(p: dict) -> str:
    a = p.get("analysis") or {}
    sc = p.get("scores") or {}
    ho = ((p.get("handoff") or {}).get("email") or {}).get("status")
    bits = [p.get("bucket") or "", a.get("hiring_class") or "", (a.get("job") or {}).get("title") or "",
            f"priority {sc['priority']}" if sc.get("priority") is not None else "", f"email {ho}" if ho else ""]
    return f"  - {' · '.join(b for b in bits if b)}\n    {p.get('post_url', '')}"


def entity_command(name: str) -> dict:
    """Print everything saved about one company or person."""
    from personal.x.database.mongo_handler import XStore

    key = (name or "").strip()
    store = XStore()
    try:
        if key.startswith("@"):
            handle = key[1:]
            person = store.person(handle)
            posts = store.posts_by_author(handle)
            replies = store.replies_to(handle)
            if not (person or posts):
                log.info(f"{TAG} Nothing saved about {key}.")
                return {}
            log.info(f"\n{TAG} {key} — {(person or {}).get('name') or (posts[0].get('author') or {}).get('name', '')}")
            if person:
                if person.get("bio"):
                    log.info(f"  Bio      : {' '.join(person['bio'].split())[:300]}")
                site = person.get("website") or {}
                if site:
                    log.info(f"  Website  : {site.get('resolved') or site.get('url') or site}")
                for e in person.get("emails") or []:
                    log.info(f"  Email    : {e.get('email')} ({e.get('status')})")
                for ph in person.get("phones") or []:
                    log.info(f"  Phone    : {ph.get('e164') or ph.get('number')} ({ph.get('status')})")
                log.info(f"  Found by : {', '.join((person.get('found_by') or [])[:5])}")
            log.info(f"  Posts    : {len(posts)}")
            for p in posts[:10]:
                log.info(_post_line(p))
            for r in replies[:10]:
                log.info(f"  Reply    : {r.get('status')} — {r.get('text', '')[:120]}"
                         + (f" ({r['comment_url']})" if r.get("comment_url") else ""))
            return {"person": person, "posts": posts, "replies": replies}

        entity = store.company_entity(key)
        posts = store.posts_by_company((entity or {}).get("key") or key)
    finally:
        store.close()
    if not (entity or posts):
        log.info(f"{TAG} Nothing saved about {key}. Use a domain (acme.dev), a company name, or @handle for a person.")
        return {}
    domain = (entity or {}).get("key") or ((posts[0].get("company") or {}).get("domain") if posts else "") or key
    prof, outreach = _company_research(domain)
    log.info(f"\n{TAG} {(entity or {}).get('name') or domain} ({domain})")
    if entity:
        log.info(f"  Seen     : {len(entity.get('post_ids') or [])} discoveries, by "
                 f"{', '.join('@' + h for h in (entity.get('handles') or [])[:5]) or 'unknown'}; status "
                 f"{entity.get('status') or 'unknown'}")
    if prof:
        from engine.radar.enrich import company_summary
        s = company_summary(prof)
        facts = ", ".join(f"{k.replace('_', ' ')} {s[k]}" for k in ("team_size", "stage", "location", "founded")
                          if s.get(k))
        log.info(f"  Research : {s.get('description', '')}" + (f" ({facts})" if facts else ""))
        log.info(f"  Fit      : {(s.get('fit') or {}).get('score', 'unknown')}; {s.get('open_roles', 0)} open roles, "
                 f"matching: {', '.join(s.get('matching_roles') or []) or 'none'}; sources "
                 f"{', '.join(prof.get('sources') or [])}")
        if (prof.get("x_radar") or {}).get("emailed_at"):
            log.info(f"  Emailed  : from X Radar on {prof['x_radar']['emailed_at']:%d %b %Y}"
                     if isinstance(prof["x_radar"]["emailed_at"], datetime) else "  Emailed  : from X Radar")
    if outreach:
        log.info(f"  Outreach : {outreach.get('status')} (Company Intel)")
    log.info(f"  Posts    : {len(posts)}")
    for p in posts[:10]:
        log.info(_post_line(p))
    return {"entity": entity, "posts": posts, "profile": prof, "outreach": outreach}


PEOPLE_FIELDS = ("handle", "name", "bio", "website", "followers", "emails", "phones", "found_by", "first_seen",
                 "last_seen")
EMAIL_FIELDS = ("email", "status", "where", "handle", "post_url")
PHONE_FIELDS = ("phone", "status", "country", "where", "handle", "post_url")
LINK_FIELDS = ("url", "resolved_url", "kind", "dead", "state", "handle", "post_url")


def export_command(out_dir: Path | None = None, days: float = 3650) -> dict[str, Path]:
    """CSV files of what X Radar saved (your local data folder; never commit them)."""
    from engine.radar import digest as dg
    from personal.x.database.mongo_handler import XStore

    store = XStore()
    try:
        posts = store.posts_since(days)
        people = store.people_all()
    finally:
        store.close()
    emails, phones, links = [], [], []
    for p in posts:
        handle = (p.get("author") or {}).get("handle") or ""
        ex = p.get("extracted") or {}
        for e in ex.get("emails") or []:
            emails.append({**e, "where": "post", "handle": handle, "post_url": p.get("post_url")})
        for ph in ex.get("phones") or []:
            phones.append({"phone": ph.get("e164") or ph.get("number"), "status": ph.get("status"),
                           "country": ph.get("country"), "where": "post", "handle": handle,
                           "post_url": p.get("post_url")})
        for lk in ex.get("links") or []:
            links.append({**lk, "dead": lk.get("dead") or "", "handle": handle, "post_url": p.get("post_url")})
    people_rows = []
    for person in people:
        site = person.get("website") or {}
        people_rows.append({**person, "website": site.get("resolved") or site.get("url") if isinstance(site, dict)
                            else site, "emails": " ".join(e.get("email", "") for e in person.get("emails") or []),
                            "phones": " ".join(str(ph.get("e164") or ph.get("number") or "")
                                               for ph in person.get("phones") or []),
                            "found_by": "; ".join((person.get("found_by") or [])[:5])})
        for e in person.get("emails") or []:
            emails.append({**e, "where": "bio", "handle": person.get("handle"), "post_url": ""})
        for ph in person.get("phones") or []:
            phones.append({"phone": ph.get("e164") or ph.get("number"), "status": ph.get("status"),
                           "country": ph.get("country"), "where": "bio", "handle": person.get("handle"),
                           "post_url": ""})
    folder = out_dir or _export_dir()
    files = {
        "discoveries": dg.write_csv(folder / f"{_stem('discoveries')}.csv", [dg.row(p) for p in posts], dg.CSV_FIELDS),
        "people": dg.write_csv(folder / f"{_stem('people')}.csv", people_rows, PEOPLE_FIELDS),
        "emails": dg.write_csv(folder / f"{_stem('emails')}.csv", emails, EMAIL_FIELDS),
        "phones": dg.write_csv(folder / f"{_stem('phones')}.csv", phones, PHONE_FIELDS),
        "links": dg.write_csv(folder / f"{_stem('links')}.csv", links, LINK_FIELDS),
    }
    log.info(f"{TAG} 📤 Exported {len(posts)} discoveries, {len(people_rows)} people, {len(emails)} emails, "
             f"{len(phones)} phones, {len(links)} links to {folder} (personal data: keep it private).")
    return files


def forget_command(handle: str) -> dict:
    from personal.x.database.mongo_handler import XStore

    key = (handle or "").strip().lstrip("@")
    if not key:
        log.error(f"{TAG} --forget needs a handle, e.g. --forget @someone")
        return {}
    store = XStore()
    try:
        out = store.forget(key, reason="--forget")
    finally:
        store.close()
    log.info(f"{TAG} 🧹 Forgot @{key}: {out['people']} person, {out['posts']} posts, {out['replies']} reply drafts "
             "deleted; they are never saved again. Emails already sent stay in the send ledger, so they are never "
             "emailed again either.")
    return out
