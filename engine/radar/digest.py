"""
engine/radar/digest.py
The daily digest, the trends and the CSV export, read from the saved discoveries (no browsing, no AI).
Platform-neutral: personal/x/main.py feeds it X Radar's posts and writes the files under exports/.

  digest   act now (confirmed openings that fit you), founders looking for co-founders / collaborators, open-source
           projects looking for contributors, launches, funding and team growth, problems people are stuck on
           (reply chances). Each post appears once, in the first section it fits, best first.
  trends   topics, hashtags and technologies counted per week: the last 7 days against the weekly average of the
           4 weeks before; the fields you search and the companies seen most.
"""

from __future__ import annotations

import csv
import html
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

SECTIONS = (
    ("act_now", "Act now", "confirmed openings that fit you"),
    ("collaborators", "Co-founders and collaborators", "founders and builders looking for people to build with"),
    ("open_source", "Open source", "projects looking for contributors, and new releases"),
    ("launches", "Launches", "new startups and products in your fields"),
    ("funding", "Funding and team growth", "money raised and teams that are growing"),
    ("problems", "Problems people are stuck on", "where a useful reply could start a conversation (--x-engage)"),
)
SECTION_NAMES = tuple(k for k, _, _ in SECTIONS)
TREND_WEEKS = 4


def _aware(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def seen_at(post: dict) -> datetime | None:
    """When the post was written (else first saved)."""
    return _aware(post.get("created_at")) or _aware(post.get("first_seen"))


def section_of(post: dict) -> str:
    """The digest section a discovery belongs to ('' = none)."""
    a = post.get("analysis") or {}
    if a.get("status") != "analysed":
        return ""
    cls = a.get("hiring_class")
    types = set(a.get("post_types") or [])
    wants = {w.get("kind") for w in a.get("wants") or [] if isinstance(w, dict)}
    if cls == "job_seeker" or types & {"self_promo_job_seeker", "spam_or_giveaway"}:
        return ""
    if cls == "confirmed_opening" and post.get("bucket") in ("act_now", "worth_a_look"):
        return "act_now"
    if wants & {"cofounder", "collaborator"} or (cls == "collaboration_request" and "oss_contributors" not in wants):
        return "collaborators"
    if "oss_contributors" in wants or "open_source_release" in types:
        return "open_source"
    if "launch" in types:
        return "launches"
    if types & {"funding", "team_growth"} or cls == "hiring_signal":
        return "funding"
    if "technical_problem" in types or "technical_help" in wants:
        return "problems"
    return ""


def row(post: dict) -> dict:
    """One line of the digest / export."""
    a = post.get("analysis") or {}
    company = post.get("company") or {}
    author = post.get("author") or {}
    ex = post.get("extracted") or {}
    sc = post.get("scores") or {}
    when = seen_at(post)
    return {
        "section": section_of(post), "bucket": post.get("bucket") or "", "priority": sc.get("priority", ""),
        "relevance": sc.get("relevance", ""), "potential": sc.get("potential", ""),
        "hiring_class": a.get("hiring_class") or "", "title": (a.get("job") or {}).get("title") or "",
        "company": company.get("name") or (a.get("author") or {}).get("company_name") or "",
        "domain": company.get("domain") or "", "company_status": company.get("status") or "",
        "author": f"@{author['handle']}" if author.get("handle") else "", "author_name": author.get("name") or "",
        "why": (post.get("why_it_matters") or {}).get("text") or a.get("why") or "",
        "emails": " ".join(e["email"] for e in ex.get("emails") or [] if e.get("status") == "public_verified"),
        "apply": " ".join((ex.get("apply_urls") or [])[:3]), "post_url": post.get("post_url") or "",
        "posted": f"{when:%Y-%m-%d %H:%M}" if when else "", "text": " ".join((post.get("text") or "").split())[:280],
    }


def build(posts: list[dict], now: datetime | None = None, days: float = 1.0, per_section: int = 15) -> dict[str, list]:
    """section → its rows (best first), for the posts written / saved in the last `days`."""
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    out: dict[str, list] = {k: [] for k in SECTION_NAMES}
    for post in posts:
        when = _aware(post.get("first_seen")) or seen_at(post)
        key = section_of(post)
        if key and when is not None and when >= since:
            out[key].append(post)
    for key, items in out.items():
        items.sort(key=lambda p: (-float((p.get("scores") or {}).get("priority") or 0),
                                  -float((p.get("scores") or {}).get("relevance") or 0)))
        out[key] = [row(p) for p in items[:per_section]]
    return out


def _tags(post: dict) -> set[str]:
    from engine.radar.engage import _TECH_RE
    a = post.get("analysis") or {}
    tags = {f"#{h.lower()}" for h in post.get("hashtags") or []}
    tags |= {s.lower() for s in (a.get("job") or {}).get("skills") or [] if isinstance(s, str) and s.strip()}
    tags |= {m.group(1).lower() for m in _TECH_RE.finditer(post.get("text") or "")}
    return {t for t in tags if 2 <= len(t) <= 40}


def trends(posts: list[dict], now: datetime | None = None, top: int = 15) -> dict[str, list]:
    """Rising terms, fields and the companies seen most: the last 7 days against the 4 weeks before."""
    now = now or datetime.now(UTC)
    this: Counter = Counter()
    before: Counter = Counter()
    fields_this: Counter = Counter()
    fields_before: Counter = Counter()
    companies: Counter = Counter()
    for post in posts:
        when = seen_at(post)
        if when is None:
            continue
        age = (now - when).days
        if age < 0 or age >= 7 * (TREND_WEEKS + 1):
            continue
        recent = age < 7
        (this if recent else before).update(_tags(post))
        (fields_this if recent else fields_before).update(set(post.get("topics") or []))
        name = (post.get("company") or {}).get("name") or (post.get("company") or {}).get("domain")
        if recent and name and section_of(post):
            companies[name] += 1

    def change(now_n: int, before_n: int) -> dict:
        avg = before_n / TREND_WEEKS
        return {"this_week": now_n, "weekly_before": round(avg, 1), "change": round((now_n + 1) / (avg + 1), 2)}

    rising = [{"term": t, **change(n, before[t])} for t, n in this.items() if n >= 2]
    rising.sort(key=lambda r: (-r["change"], -r["this_week"], r["term"]))
    fields = [{"field": f, **change(fields_this[f], fields_before[f])} for f in set(fields_this) | set(fields_before)]
    fields.sort(key=lambda r: (-r["this_week"], r["field"]))
    return {"rising": rising[:top], "fields": fields,
            "companies": [{"company": c, "discoveries": n} for c, n in companies.most_common(10)]}


# ── files ───────────────────────────────────────────────────────

CSV_FIELDS = ("section", "bucket", "priority", "relevance", "potential", "hiring_class", "title", "company", "domain",
              "company_status", "author", "author_name", "why", "emails", "apply", "post_url", "posted", "text")


def write_csv(path: Path, rows: list[dict], fields: tuple[str, ...] | list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(fields), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: _csv_safe(r.get(k, "")) for k in fields})
    return path


def _csv_safe(value) -> str:
    """No spreadsheet formulas from third-party text (=, +, -, @ at the start)."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _e(value) -> str:
    return html.escape(str(value or ""), quote=True)


def _link(url: str, label: str = "") -> str:
    if not str(url or "").startswith(("https://", "http://")):
        return _e(label or url)
    return f'<a href="{_e(url)}" rel="noopener noreferrer" target="_blank">{_e(label or url)}</a>'


def render_html(sections: dict[str, list], tr: dict[str, list], title: str, generated: datetime | None = None) -> str:
    """A self-contained HTML page (no scripts, no outside files); every value is escaped."""
    generated = generated or datetime.now()
    parts = [f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{_e(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;max-width:920px;margin:2rem auto;padding:0 1rem;
color:#1f2328;background:#fff}} h1{{font-size:1.5rem;margin-bottom:.2rem}} h2{{margin-top:2rem;font-size:1.15rem}}
.sub{{color:#59636e;margin:0 0 .8rem}} .item{{border:1px solid #d1d9e0;border-radius:8px;padding:.7rem .9rem;
margin:.6rem 0}} .meta{{color:#59636e;font-size:.85rem}} .why{{margin:.3rem 0}} .text{{color:#59636e;font-size:.9rem}}
table{{border-collapse:collapse;width:100%;font-size:.9rem}} td,th{{border-bottom:1px solid #d1d9e0;padding:.3rem .5rem;
text-align:left}} a{{color:#0969da}}
@media (prefers-color-scheme:dark){{body{{background:#0d1117;color:#e6edf3}} .item,td,th{{border-color:#30363d}}
.sub,.meta,.text{{color:#9198a1}} a{{color:#4493f8}}}}
</style></head><body><h1>{_e(title)}</h1><p class="sub">Generated {generated:%d %b %Y %H:%M}</p>"""]
    for key, name, about in SECTIONS:
        rows = sections.get(key) or []
        parts.append(f"<h2>{_e(name)} ({len(rows)})</h2><p class=\"sub\">{_e(about)}</p>")
        if not rows:
            parts.append('<p class="meta">Nothing new.</p>')
        for r in rows:
            head = " · ".join(x for x in [r.get("title"), r.get("company"), r.get("author")] if x)
            meta = " · ".join(x for x in [r.get("bucket"), f"priority {r['priority']}" if r.get("priority") != "" else "",
                                          r.get("posted")] if x)
            extra = []
            if r.get("emails"):
                extra.append("email: " + _e(r["emails"]))
            if r.get("apply"):
                extra.append("apply: " + " ".join(_link(u) for u in r["apply"].split()))
            parts.append(f'<div class="item"><strong>{_e(head) or "Post"}</strong> '
                         f'<span class="meta">{_e(meta)}</span>'
                         + (f'<p class="why">{_e(r["why"])}</p>' if r.get("why") else "")
                         + f'<p class="text">{_e(r.get("text"))}</p>'
                         + (f'<p class="meta">{" · ".join(extra)}</p>' if extra else "")
                         + f'<p class="meta">{_link(r.get("post_url", ""), "Open the post on X")}</p></div>')
    parts.append("<h2>Trends</h2><p class=\"sub\">Last 7 days against the weekly average of the 4 weeks before</p>")
    if tr.get("rising"):
        parts.append("<table><tr><th>Rising</th><th>This week</th><th>Weekly before</th><th>Change</th></tr>"
                     + "".join(f"<tr><td>{_e(r['term'])}</td><td>{r['this_week']}</td><td>{r['weekly_before']}</td>"
                               f"<td>×{r['change']}</td></tr>" for r in tr["rising"]) + "</table>")
    else:
        parts.append('<p class="meta">Not enough posts yet.</p>')
    if tr.get("companies"):
        parts.append("<h2>Companies seen most this week</h2><table><tr><th>Company</th><th>Discoveries</th></tr>"
                     + "".join(f"<tr><td>{_e(c['company'])}</td><td>{c['discoveries']}</td></tr>"
                               for c in tr["companies"]) + "</table>")
    parts.append("</body></html>")
    return "\n".join(parts)
