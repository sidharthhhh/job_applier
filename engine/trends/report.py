"""
engine/trends/report.py
The Tech Trends report: in the terminal, and as HTML + CSV under exports/ (self-contained page, every value escaped,
CSV cells safe from spreadsheet formulas).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from engine.core.log import get_logger
from engine.radar.digest import _e, _link, write_csv
from engine.trends.analyse import CATEGORIES, CATEGORY_LABELS, headlines

log = get_logger(__name__)
TAG = "[Tech Trends]"
ARROW = {"new": "🆕", "rising": "📈", "steady": "➖", "cooling": "📉"}
TREND_FIELDS = ("rank", "term", "kind", "category", "momentum", "score", "mentions", "sources", "hashtag",
                "example_title", "example_url")
ITEM_FIELDS = ("section", "title", "source", "feed", "score", "comments", "date", "url")
COMPANY_FIELDS = ("name", "kind", "why", "domain", "date", "url")


def sections(trends: list[dict], items: list[dict], top: int, days: int) -> dict[str, dict]:
    """Per category: its strongest trends and headlines."""
    out = {}
    for cat in CATEGORIES:
        ts = [t for t in trends if t["category"] == cat or cat in t.get("categories", [])][:top]
        out[cat] = {"trends": ts, "headlines": headlines(items, cat, min(top, 10), days=days)}
    return out


def show(trends: list[dict], secs: dict[str, dict], companies: list[dict], uses: dict, days: int, top: int) -> None:
    log.info("")
    log.info(f"{TAG} 🔥 Top trends of the last {days} days")
    for i, t in enumerate(trends[:top], 1):
        log.info(f"{TAG}  {i:>2}. {ARROW.get(t['momentum'], '')} {t['term']}  [{CATEGORY_LABELS.get(t['category'], t['category'])}] "
                 f"score {t['score']:g}, {t['mentions']} mentions in {', '.join(t['sources'])}")
    for cat in CATEGORIES:
        if cat == "skills":
            continue
        rows = secs[cat]["headlines"][:5]
        if not rows:
            continue
        log.info("")
        log.info(f"{TAG} {CATEGORY_LABELS[cat]}")
        for it in rows:
            log.info(f"{TAG}   • {it['title'][:110]}  ({(it.get('extra') or {}).get('feed') or it['source']}, "
                     f"{it['created_at']:%d %b})")
    if companies:
        log.info("")
        log.info(f"{TAG} 🏢 {len(companies)} companies behind the news (Company Intel: --company-intel --source trends)")
        for c in companies[:10]:
            log.info(f"{TAG}   • {c['name']}: {c['why']}")
    log.info("")


SOURCE_NAMES = {"hn": "Hacker News", "github": "GitHub", "devto": "dev.to", "lobsters": "Lobsters",
                "news": "news feeds", "x": "X (popular posts from --x-trends)"}


def _sources(trends: list[dict]) -> str:
    used = {s for t in trends for s in t.get("sources", [])}
    return ", ".join(SOURCE_NAMES.get(s, s) for s in SOURCE_NAMES if s in used) or "-"


def render_html(trends: list[dict], secs: dict[str, dict], companies: list[dict], uses: dict, days: int, top: int,
                title: str, generated: datetime | None = None) -> str:
    generated = generated or datetime.now()
    p = [f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{_e(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;max-width:980px;margin:2rem auto;padding:0 1rem;
color:#1f2328;background:#fff}} h1{{font-size:1.5rem;margin-bottom:.2rem}} h2{{margin-top:2rem;font-size:1.15rem}}
.sub{{color:#59636e;margin:0 0 .8rem}} table{{border-collapse:collapse;width:100%;font-size:.9rem;margin:.4rem 0}}
td,th{{border-bottom:1px solid #d1d9e0;padding:.3rem .5rem;text-align:left;vertical-align:top}} a{{color:#0969da}}
.tag{{display:inline-block;border:1px solid #d1d9e0;border-radius:10px;padding:0 .5rem;margin:.1rem;font-size:.85rem}}
@media (prefers-color-scheme:dark){{body{{background:#0d1117;color:#e6edf3}} td,th,.tag{{border-color:#30363d}}
.sub{{color:#9198a1}} a{{color:#4493f8}}}}
</style></head><body><h1>{_e(title)}</h1>
<p class="sub">Last {days} days · generated {generated:%d %b %Y %H:%M} · sources: {_e(_sources(trends))}</p>"""]
    p.append("<h2>🔥 Top trends</h2><table><tr><th>#</th><th>Trend</th><th>Section</th><th>Momentum</th>"
             "<th>Score</th><th>Mentions</th><th>Example</th></tr>")
    for i, t in enumerate(trends[:top * 2], 1):
        ex = (t.get("examples") or [{}])[0]
        p.append(f"<tr><td>{i}</td><td><b>{_e(t['term'])}</b> <span class=\"sub\">{_e(t.get('hashtag'))}</span></td>"
                 f"<td>{_e(CATEGORY_LABELS.get(t['category'], t['category']))}</td>"
                 f"<td>{ARROW.get(t['momentum'], '')} {_e(t['momentum'])}</td><td>{t['score']:g}</td>"
                 f"<td>{t['mentions']} ({_e(', '.join(t['sources']))})</td>"
                 f"<td>{_link(ex.get('url', ''), (ex.get('title') or '')[:90])}</td></tr>")
    p.append("</table>")
    for cat in CATEGORIES:
        sec = secs[cat]
        p.append(f"<h2>{_e(CATEGORY_LABELS[cat])}</h2>")
        if sec["trends"]:
            p.append("<p>" + " ".join(f'<span class="tag">{ARROW.get(t["momentum"], "")} {_e(t["term"])}</span>'
                                      for t in sec["trends"][:12]) + "</p>")
        if not sec["headlines"]:
            p.append('<p class="sub">Nothing in this window yet (news feeds fill up over a few runs).</p>')
            continue
        p.append("<table>")
        for it in sec["headlines"]:
            src = (it.get("extra") or {}).get("feed") or it["source"]
            pts = f" · {int(it['score'])} {'★' if it['source'] == 'github' else 'points'}" if it.get("score") else ""
            p.append(f"<tr><td>{_link(it['url'], it['title'])}</td><td class=\"sub\">{_e(src)}{pts} · "
                     f"{it['created_at']:%d %b}</td></tr>")
        p.append("</table>")
    p.append(f"<h2>🏢 Companies behind the news ({len(companies)})</h2>")
    if companies:
        p.append('<p class="sub">Research them (website, jobs, fit) with <code>--company-intel --source trends</code>.</p>'
                 "<table><tr><th>Company</th><th>Why</th><th>Website</th><th>Date</th></tr>")
        for c in companies:
            site = f"https://{c['domain']}" if c.get("domain") else ""
            p.append(f"<tr><td>{_link(c.get('url', ''), c['name'])}</td><td>{_e(c['why'])}</td>"
                     f"<td>{_link(site, c.get('domain', ''))}</td><td>{_e(c.get('date'))}</td></tr>")
        p.append("</table>")
    else:
        p.append('<p class="sub">None found in this window.</p>')
    p.append("<h2>What the other tools search for</h2><ul>")
    x_words = ", ".join(uses.get("x_keywords", []) + uses.get("x_hashtags", []))
    p.append(f"<li>X Radar: {_e(x_words or 'nothing (TRENDS_FOR_X=false)')}</li>")
    p.append(f"<li>LinkedIn: {_e(', '.join(uses.get('linkedin', [])) or 'nothing (TRENDS_FOR_LINKEDIN=false)')}</li></ul>")
    p.append("</body></html>")
    return "\n".join(p)


def write_files(folder: Path, stem: str, trends: list[dict], secs: dict[str, dict], companies: list[dict],
                uses: dict, days: int, top: int) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    html_path = folder / f"{stem}.html"
    html_path.write_text(render_html(trends, secs, companies, uses, days, top, "Tech Trends"), encoding="utf-8")
    rows = []
    for i, t in enumerate(trends, 1):
        ex = (t.get("examples") or [{}])[0]
        rows.append({**t, "rank": i, "sources": ", ".join(t["sources"]), "example_title": ex.get("title", ""),
                     "example_url": ex.get("url", "")})
    trends_csv = write_csv(folder / f"{stem}_trends.csv", rows, TREND_FIELDS)
    items = [{"section": CATEGORY_LABELS[cat], "title": it["title"], "source": it["source"],
              "feed": (it.get("extra") or {}).get("feed", ""), "score": int(it.get("score") or 0),
              "comments": it.get("comments", 0), "date": f"{it['created_at']:%Y-%m-%d}", "url": it["url"]}
             for cat in CATEGORIES for it in secs[cat]["headlines"]]
    items_csv = write_csv(folder / f"{stem}_headlines.csv", items, ITEM_FIELDS)
    companies_csv = write_csv(folder / f"{stem}_companies.csv", companies, COMPANY_FIELDS)
    return {"html": html_path, "trends": trends_csv, "headlines": items_csv, "companies": companies_csv}
