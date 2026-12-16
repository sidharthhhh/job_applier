"""
engine/trends/x_report.py
The X Trends report: what goes viral on X and what people engage with most, in the terminal and as HTML + CSV under
exports/ (self-contained page, every value escaped, CSV cells safe from spreadsheet formulas).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from engine.core.log import get_logger
from engine.radar.digest import _e, _link, write_csv
from engine.trends.report import ARROW
from engine.trends.x_patterns import FORMAT_LABELS, KIND_LABELS

log = get_logger(__name__)
TAG = "[X Trends]"
POST_FIELDS = ("rank", "engagement", "likes", "reposts", "replies", "quotes", "bookmarks", "views", "handle",
               "followers", "topic", "kinds", "formats", "date", "title", "url")
GROUP_FIELDS = ("group", "name", "posts", "median", "lift", "rate", "viral", "reposts_vs_avg", "bookmarks_vs_avg",
                "replies_vs_avg", "momentum")


def _n(value: int) -> str:
    v = int(value or 0)
    return f"{v / 1e6:.1f}M" if v >= 1e6 else f"{v / 1e3:.1f}K" if v >= 1e4 else f"{v:,}"


def _label(group: str, key: str) -> str:
    return KIND_LABELS.get(key, key) if group == "kinds" else FORMAT_LABELS.get(key, key) if group == "formats" else key


def show(r: dict, top: int = 10) -> None:
    if not r.get("posts"):
        log.info(f"{TAG} No X posts with numbers in the last {r.get('days')} days yet: run python main.py "
                 "--x-trends first.")
        return
    log.info("")
    rate = f", {r['rate']:g}% of views engage" if r.get("rate") is not None else ""
    log.info(f"{TAG} 📊 {r['posts']} popular posts of the last {r['days']} days: the typical post gets "
             f"{_n(r['median'])} engagements{rate}; viral = {_n(r['viral_cut'])}+ ({r['viral']} posts)")
    log.info("")
    log.info(f"{TAG} 💡 What people want more")
    for line in r.get("insights") or ["Not enough posts yet to compare: read more with --x-trends."]:
        log.info(f"{TAG}   • {line}")
    for group, title in (("kinds", "Kinds of post"), ("formats", "Formats"), ("topics", "Topics searched"),
                         ("searches", "Keys searched")):
        rows = list((r.get(group) or {}).items())[:top]
        if not rows:
            continue
        log.info("")
        log.info(f"{TAG} {title} (× the typical post)")
        for k, g in rows:
            log.info(f"{TAG}   {g['lift']:>5.2f}×  {_label(group, k)}  ({g['posts']} posts, {g['viral']} viral)")
    terms = list(r["terms"].items())[:top]
    if terms:
        log.info("")
        log.info(f"{TAG} Terms that go furthest")
        for k, g in terms:
            log.info(f"{TAG}   {g['lift']:>5.2f}×  {ARROW.get(g.get('momentum', ''), '')} {k}  ({g['posts']} posts)")
    log.info("")
    log.info(f"{TAG} 🔥 Most engaging posts")
    for p in r["top_posts"][:top]:
        log.info(f"{TAG}   {_n(p['engagement']):>7}  @{p['handle']}: {p['title'][:90]}  ({p['url']})")


def render_html(r: dict, title: str, generated: datetime | None = None) -> str:
    generated = generated or datetime.now()
    p = [f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{_e(title)}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
body{{font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;max-width:1040px;margin:2rem auto;padding:0 1rem;
color:#1f2328;background:#fff}} h1{{font-size:1.5rem;margin-bottom:.2rem}} h2{{margin-top:2rem;font-size:1.15rem}}
.sub{{color:#59636e;margin:0 0 .8rem}} table{{border-collapse:collapse;width:100%;font-size:.9rem;margin:.4rem 0}}
td,th{{border-bottom:1px solid #d1d9e0;padding:.3rem .5rem;text-align:left;vertical-align:top}} a{{color:#0969da}}
td.n{{text-align:right;font-variant-numeric:tabular-nums}} li{{margin:.25rem 0}}
.bar{{display:inline-block;height:.6rem;background:#0969da;border-radius:3px;vertical-align:middle}}
@media (prefers-color-scheme:dark){{body{{background:#0d1117;color:#e6edf3}} td,th{{border-color:#30363d}}
.sub{{color:#9198a1}} a{{color:#4493f8}} .bar{{background:#4493f8}}}}
</style></head><body><h1>{_e(title)}</h1>"""]
    if not r.get("posts"):
        p.append(f'<p class="sub">No X posts with numbers in the last {r.get("days")} days yet.</p></body></html>')
        return "\n".join(p)
    rate = f" · {r['rate']:g}% of views engage" if r.get("rate") is not None else ""
    p.append(f'<p class="sub">{r["posts"]} popular posts from X\'s Top search, last {r["days"]} days · generated '
             f'{generated:%d %b %Y %H:%M} · typical post {_n(r["median"])} engagements{rate} · viral = '
             f'{_n(r["viral_cut"])}+ ({r["viral"]} posts)</p>')
    p.append("<h2>💡 What people want more</h2><ul>")
    p += [f"<li>{_e(line)}</li>" for line in r.get("insights") or ["Not enough posts yet to compare."]]
    p.append("</ul>")
    p.append('<p class="sub">Engagement = likes + reposts + replies + quotes + bookmarks. × = a group\'s median '
             "engagement against the median of all posts. Shared / saved / discussed = that group's share of reposts, "
             "bookmarks and replies against all posts.</p>")
    top_lift = max([g["lift"] for grp in ("kinds", "formats", "topics") for g in r[grp].values()] or [1]) or 1
    for group, title in (("kinds", "Kinds of post"), ("formats", "Formats"), ("topics", "Topics searched"),
                         ("searches", "Keys searched"), ("terms", "Terms (skills, tags, names)"),
                         ("hashtags", "Hashtags")):
        rows = list((r.get(group) or {}).items())[:25]
        if not rows:
            continue
        p.append(f"<h2>{_e(title)}</h2><table><tr><th>Group</th><th>×</th><th></th><th>Posts</th><th>Viral</th>"
                 "<th>Median</th><th>Shared</th><th>Saved</th><th>Discussed</th>"
                 + ("<th>Momentum</th>" if group == "terms" else "") + "</tr>")
        for k, g in rows:
            v = g["vs_mix"]
            width = max(2, int(120 * min(g["lift"], top_lift) / top_lift))
            mom = (f"<td>{ARROW.get(g.get('momentum', ''), '')} {_e(g.get('momentum', ''))}</td>"
                   if group == "terms" else "")
            p.append(f"<tr><td>{_e(_label(group, k))}</td><td class=\"n\">{g['lift']:g}×</td>"
                     f"<td><span class=\"bar\" style=\"width:{width}px\"></span></td><td class=\"n\">{g['posts']}</td>"
                     f"<td class=\"n\">{g['viral']}</td><td class=\"n\">{_n(g['median'])}</td>"
                     f"<td class=\"n\">{v.get('reposts', 0):g}×</td><td class=\"n\">{v.get('bookmarks', 0):g}×</td>"
                     f"<td class=\"n\">{v.get('replies', 0):g}×</td>{mom}</tr>")
        p.append("</table>")
    p.append("<h2>🔥 Most engaging posts</h2>")
    p.append(_posts_table(r["top_posts"]))
    if r.get("small_viral"):
        p.append(f"<h2>🌱 Viral from small accounts (under 5,000 followers: {r.get('small_viral_count', 0)})</h2>")
        p.append(_posts_table(r["small_viral"]))
    p.append("</body></html>")
    return "\n".join(p)


def _posts_table(rows: list[dict]) -> str:
    out = ["<table><tr><th>Post</th><th>Engagement</th><th>Likes</th><th>Reposts</th><th>Replies</th>"
           "<th>Saves</th><th>Views</th><th>Kind</th></tr>"]
    for x in rows:
        kinds = ", ".join(KIND_LABELS.get(k, k) for k in x.get("kinds", [])[:3])
        out.append(f"<tr><td>{_link(x['url'], x['title'][:120])}<br><span class=\"sub\">@{_e(x['handle'])} · "
                   f"{_n(x['followers'])} followers · {_e(x['date'])}</span></td><td class=\"n\">{_n(x['engagement'])}"
                   f"</td><td class=\"n\">{_n(x['likes'])}</td><td class=\"n\">{_n(x['reposts'])}</td>"
                   f"<td class=\"n\">{_n(x['replies'])}</td><td class=\"n\">{_n(x['bookmarks'])}</td>"
                   f"<td class=\"n\">{_n(x['views'])}</td><td>{_e(kinds)}</td></tr>")
    out.append("</table>")
    return "\n".join(out)


def write_files(folder: Path, stem: str, r: dict) -> dict[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    html_path = folder / f"{stem}.html"
    html_path.write_text(render_html(r, "X Trends: what people engage with"), encoding="utf-8")
    posts = [{**x, "rank": i, "kinds": ", ".join(x.get("kinds", [])), "formats": ", ".join(x.get("formats", []))}
             for i, x in enumerate(r.get("top_posts") or [], 1)]
    posts_csv = write_csv(folder / f"{stem}_posts.csv", posts, POST_FIELDS)
    groups = []
    for group in ("kinds", "formats", "topics", "searches", "terms", "hashtags"):
        for k, g in (r.get(group) or {}).items():
            v = g["vs_mix"]
            groups.append({"group": group, "name": _label(group, k), "posts": g["posts"], "median": g["median"],
                           "lift": g["lift"], "rate": g["rate"] if g["rate"] is not None else "", "viral": g["viral"],
                           "reposts_vs_avg": v.get("reposts"), "bookmarks_vs_avg": v.get("bookmarks"),
                           "replies_vs_avg": v.get("replies"), "momentum": g.get("momentum", "")})
    groups_csv = write_csv(folder / f"{stem}_patterns.csv", groups, GROUP_FIELDS)
    return {"html": html_path, "posts": posts_csv, "patterns": groups_csv}
