"""
personal/x/trends.py
X Trends (--x-trends): read X's Top search (the most popular posts first) for topic groups and your keywords, keep
each post's public numbers, and find the patterns: which kinds of post, formats, topics and terms get the most
engagement, and whether people share, save or discuss them.

The bot only reads, on the separate X account, in its visible window. Its own caps: X_TRENDS_SEARCHES searches per
run, X_TRENDS_POSTS_PER_SEARCH per search, X_TRENDS_POSTS_PER_DAY a day. A topic searched in the last
X_TRENDS_COOLDOWN_HOURS is skipped (--rescrape searches again). A captcha / check / rate-limit page stops the run;
what was read is kept.

Posts are saved as Tech Trends items (source "x", in trend_items), so --tech-trends ranks them with Hacker News,
GitHub, dev.to, Lobsters and the news feeds.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

from engine.core.config import Config
from engine.core.log import get_logger
from engine.core.paths import data_path
from engine.trends import x_patterns, x_report
from engine.trends.config import TrendsConfig
from personal.x.config import XConfig
from personal.x.database.mongo_handler import search_key

log = get_logger(__name__)
TAG = "[X Trends]"
TAB = "top"
BLANK_STOP = 2                       # searches in a row that show nothing at all end the run


def _quote(term: str) -> str:
    term = term.strip().strip('"').strip()
    return f'"{term}"' if re.search(r"\s", term) else term


def plan(cfg=XConfig, keywords: str | None = None, hashtags: str | None = None) -> list[dict]:
    """The searches of this run: {name, label, base, query}. --keywords / --hashtags = only those (4 per search);
    else your X_TRENDS_QUERIES, then the topic groups (X_TRENDS_TOPICS, default all)."""
    out: list[dict] = []
    words = [w for w in (keywords or "").split(",") if w.strip()]
    tags = [t.strip().lstrip("#") for t in (hashtags or "").split(",") if t.strip().lstrip("#")]
    if words or tags:
        for i in range(0, len(words), 4):
            chunk = words[i:i + 4]
            out.append({"name": "keywords", "label": "Your keywords: " + ", ".join(w.strip() for w in chunk),
                        "base": "(" + " OR ".join(_quote(w) for w in chunk) + ")"})
        for i in range(0, len(tags), 4):
            chunk = tags[i:i + 4]
            out.append({"name": "hashtags", "label": "Your hashtags: " + ", ".join(f"#{t}" for t in chunk),
                        "base": "(" + " OR ".join(f"#{t}" for t in chunk) + ")"})
    else:
        for entry in cfg.TRENDS_QUERIES:
            label, _, query = entry.partition("|")
            query = query.strip() or label.strip()
            out.append({"name": "yours", "label": label.strip() if query != label.strip() else query[:40],
                        "base": query})
        unknown = [t for t in cfg.TRENDS_TOPICS if t not in x_patterns.X_TOPICS]
        if unknown:
            log.warning(f"{TAG} ⚠️  Unknown X_TRENDS_TOPICS: {', '.join(unknown)} (known: "
                        f"{', '.join(x_patterns.X_TOPICS)})")
        for name in [t for t in cfg.TRENDS_TOPICS if t in x_patterns.X_TOPICS] or list(x_patterns.X_TOPICS):
            label, base = x_patterns.X_TOPICS[name]
            out.append({"name": name, "label": label, "base": base})
    since = (datetime.now(UTC) - timedelta(days=cfg.TRENDS_DAYS)).date().isoformat()
    for s in out:
        extra = [] if "min_faves:" in s["base"] else [f"min_faves:{cfg.TRENDS_MIN_LIKES}"] if cfg.TRENDS_MIN_LIKES else []
        extra += [] if "since:" in s["base"] else [f"since:{since}"]
        extra += [] if "lang:" in s["base"] else ["lang:en"]
        extra += [] if "filter:replies" in s["base"] else ["-filter:replies"]
        s["query"] = " ".join([s["base"], *extra])
    return out


def run_x_trends(args) -> dict | None:
    cfg = XConfig.load()
    tcfg = TrendsConfig.load()
    if getattr(args, "status", False):
        return analyse_saved(tcfg, write=False)
    searches = plan(cfg, getattr(args, "keywords", None), getattr(args, "hashtags", None))
    if getattr(args, "preview_search", False):
        log.info(f"{TAG} {len(searches)} searches on X's Top tab (the first {cfg.TRENDS_SEARCHES} run; nothing is "
                 "opened now):")
        from personal.x.scraper.x_scraper import search_url
        for s in searches:
            log.info(f"{TAG}   {s['label']}: {s['query']}")
            log.info(f"{TAG}     {search_url(s['query'], TAB)}")
        return None
    read = read_top(searches, cfg, rescrape=getattr(args, "rescrape", None) not in (None, False))
    if read is None:
        return None
    return analyse_saved(tcfg, write=True, read=read)


def read_top(searches: list[dict], cfg=XConfig, rescrape: bool = False, reader=None, page=None) -> dict | None:
    """Open the logged-in X browser and read the Top searches inside the caps; posts go to trend_items.
    Returns {searched, read, saved, stopped} (None when nothing could run)."""
    from engine.core.run_lock import hold_run_lock
    from engine.trends.store import TrendStore
    from personal.x.database.mongo_handler import XStore
    from personal.x.scraper.x_scraper import read_search

    reader = reader or read_search
    hold_run_lock("x", Config.PROFILE_NAME)
    xstore = XStore()
    tstore = TrendStore(TrendsConfig.MONGO_URI, TrendsConfig.MONGO_DB)
    playwright = context = None
    summary: dict = {"searched": 0, "read": 0, "saved": 0, "new": 0, "skipped": 0, "stopped": ""}
    try:
        used = int(xstore.usage_today().get("trend_read") or 0)
        left = max(0, cfg.TRENDS_POSTS_PER_DAY - used)
        if left <= 0:
            log.info(f"{TAG} {cfg.TRENDS_POSTS_PER_DAY} posts read today (X_TRENDS_POSTS_PER_DAY): the rest tomorrow. "
                     "--x-trends --status shows the patterns of what was read.")
            return summary
        recent = set() if rescrape else xstore.recently_searched(cfg.TRENDS_COOLDOWN_HOURS)
        todo = [s for s in searches if search_key(TAB, s["base"]) not in recent]
        summary["skipped"] = len(searches) - len(todo)
        if summary["skipped"]:
            log.info(f"{TAG} ⏭️  {summary['skipped']} topics searched in the last {cfg.TRENDS_COOLDOWN_HOURS:g}h skipped "
                     "(--rescrape searches them again)")
        todo = todo[:cfg.TRENDS_SEARCHES]
        if not todo:
            return summary
        if page is None:
            from personal.x.scraper.session_manager import get_authenticated_browser
            from personal.x.scraper.x_scraper import warm_up
            playwright, context, page = get_authenticated_browser(headless=cfg.HEADLESS)
            if cfg.SKIP_MEDIA:
                from personal.x.scraper.session_manager import skip_media
                skip_media(context)
            warm_up(page, cfg.WARMUP_SCROLLS)
        log.info(f"{TAG} 🔭 Reading X's Top posts (popular first) for {len(todo)} topics, up to "
                 f"{cfg.TRENDS_POSTS_PER_SEARCH} each; it only reads")
        blank = 0
        for s in todo:
            limit = min(cfg.TRENDS_POSTS_PER_SEARCH, left)
            if limit <= 0:
                summary["stopped"] = f"{cfg.TRENDS_POSTS_PER_DAY} posts read today (X_TRENDS_POSTS_PER_DAY)"
                break
            log.info(f"{TAG} 🔎 {s['label']} (up to {limit})")
            res = reader(page, s["query"], tab=TAB, limit=limit, known=set(), since_id=0,
                         stop_after_known=10**6, delay=(cfg.DELAY_MIN, cfg.DELAY_MAX))
            summary["searched"] += 1
            if getattr(res, "blank", False) and not res.read:
                log.info(f"{TAG}    0 read — {res.stopped}")
                blank += 1
                if blank >= BLANK_STOP:
                    summary["stopped"] = (f"{BLANK_STOP} searches in a row showed nothing. Look at the bot's window "
                                          "with python scripts/x_login.py --open, then run again.")
                    log.warning(f"{TAG} 🛑 {summary['stopped']}")
                    break
                continue
            blank = 0
            items = [it for it in (x_patterns.x_item(p, s["name"], s["label"], s["base"]) for p in res.items) if it]
            new = tstore.save_items(items)
            with_numbers = sum(1 for it in items if it["score"] or it["extra"]["metrics"]["views"])
            summary["read"] += res.read
            summary["saved"] += len(items)
            summary["new"] += new
            left -= res.read
            xstore.add_usage(trend_read=res.read, trend_searches=1)
            xstore.mark_search(TAB, s["base"], 0, res.read, new)
            log.info(f"{TAG}    {res.read} read, {len(items)} saved ({new} new, {with_numbers} with numbers) — "
                     f"{res.stopped or 'done'}")
            if res.error is not None:
                summary["stopped"] = str(res.error)
                log.warning(f"{TAG} 🛑 {res.error}")
                break
        log.info(f"{TAG} ✅ {summary['searched']} searches, {summary['read']} posts read, {summary['new']} new"
                 + (f" — stopped: {summary['stopped']}" if summary["stopped"] else ""))
        return summary
    finally:
        if context is not None:
            from personal.x.scraper.session_manager import close_browser
            close_browser(playwright, context)
        xstore.close()
        tstore.close()


def _stem() -> str:
    profile = Config.PROFILE_NAME
    suffix = "" if not profile or profile == "default" else f"_{profile}"
    return f"x_trends{suffix}_{datetime.now():%Y-%m-%d}"


def analyse_saved(tcfg=TrendsConfig, write: bool = True, read: dict | None = None) -> dict | None:
    """The patterns of the X posts saved in the last TRENDS_DAYS days: terminal, then HTML + CSV (write)."""
    from engine.trends.store import TrendStore
    store = TrendStore(tcfg.MONGO_URI, tcfg.MONGO_DB)
    try:
        items = store.items_since(tcfg.DAYS, source="x")
        result = x_patterns.analyse_x(items, days=tcfg.DAYS)
        x_report.show(result)
        if result.get("posts") and write:
            files = x_report.write_files(Path(data_path("exports")), _stem(), result)
            log.info("")
            log.info(f"{TAG} 📄 Report: {files['html']}")
            log.info(f"{TAG}    CSV: {files['posts'].name}, {files['patterns'].name}")
            groups = ("kinds", "formats", "topics", "terms", "hashtags")      # as lists: names may hold dots
            snap = {k: ([{"name": n, **g} for n, g in v.items()] if k in groups else v)
                    for k, v in result.items() if k != "examples"}
            store.save_snapshot({"profile": Config.PROFILE_NAME, "days": tcfg.DAYS, "read": read or {}, **snap},
                                kind="x")
            log.info(f"{TAG} ℹ️  These posts also count in --tech-trends (source x).")
        return result
    finally:
        store.close()
