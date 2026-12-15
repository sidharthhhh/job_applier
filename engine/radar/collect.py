"""
engine/radar/collect.py
The platform-neutral half of `--x-radar`: which searches a profile's settings give, in which order, how a run's
search slots are shared, and the preview. The X bot (personal/x/main.py: run_x_radar) reads them in the browser,
marks each post with the prefilter and saves it. Later phases add the AI analysis, scores and hand-offs on top.

  python main.py --profile NAME --x-radar                   Jobs (post searches) + People, within the caps
  python main.py --profile NAME --x-radar --jobs            only hiring searches
  python main.py --profile NAME --x-radar --people          only People searches
  python main.py --profile NAME --x-radar --preview-search  print every search and its URL, open nothing
  python main.py --profile NAME --x-radar --rescrape        search again (ignore the cooldown), top N each
  python main.py --profile NAME --x-radar --status          what is saved, today's caps, drop reasons
"""

from __future__ import annotations

from engine.core.config import Config
from engine.core.log import get_logger
from engine.radar import domains as dm

log = get_logger(__name__)
TAG = "[X Radar]"


def plan_searches(cfg, jobs: bool, people: bool) -> tuple[list[dm.Search], list[dm.Search], list[str]]:
    """(post searches, People searches, warnings) from the X_* settings (`cfg`: DOMAINS, INTENTS, SEARCH_QUERIES,
    PEOPLE_QUERIES)."""
    warnings = []
    domains, bad = dm.resolve(cfg.DOMAINS or list(dm.DEFAULT_DOMAINS), dm.pack_names(), "domain")
    if bad:
        warnings.append(f"X_DOMAINS: unknown {', '.join(bad)} (known: {', '.join(dm.pack_names())})")
    if not domains:
        domains = list(dm.DEFAULT_DOMAINS)
    intents, bad = dm.resolve(cfg.INTENTS or dm.intent_names(), dm.intent_names(), "intent")
    if bad:
        warnings.append(f"X_INTENTS: unknown {', '.join(bad)} (known: {', '.join(dm.intent_names())})")
    if jobs and not people:                      # --jobs: hiring searches only (and your own)
        intents = ["hiring"]
    intents = intents or dm.intent_names()
    mine = dm.keyword_searches(getattr(cfg, "KEYWORDS", []), getattr(cfg, "HASHTAGS", []))
    posts = (dm.post_searches(domains, intents, cfg.SEARCH_QUERIES) + mine) if jobs else []
    persons = dm.people_searches(domains, cfg.PEOPLE_QUERIES) if people else []
    return posts, persons, warnings


def chosen_domains(cfg) -> list[str]:
    return dm.resolve(cfg.DOMAINS or list(dm.DEFAULT_DOMAINS), dm.pack_names(), "domain")[0] or list(dm.DEFAULT_DOMAINS)


def modes(args) -> tuple[bool, bool]:
    """(post searches, People searches): --jobs / --people pick one, neither = both."""
    jobs, people = bool(getattr(args, "jobs", False)), bool(getattr(args, "people", False))
    return (True, True) if not (jobs or people) else (jobs, people)


def slots(cfg, jobs: bool, people: bool) -> dict[str, int]:
    """Search slots per tab inside X_MAX_SEARCHES_PER_RUN."""
    total = cfg.MAX_SEARCHES_PER_RUN
    if jobs and people:
        p = min(cfg.PEOPLE_SEARCHES_PER_RUN, total)
        return {"latest": total - p, "people": p}
    return {"latest": total if jobs else 0, "people": total if people else 0}


def ordered(cfg, args, last_run: dict | None = None, key=None) -> tuple[list[dm.Search], list[str]]:
    """Every search for this run in run order (posts first, then People), and the settings warnings."""
    once = one_off(args)
    if once:                                  # --keywords / --hashtags: only those, this run
        return once, []
    jobs, people = modes(args)
    posts, persons, warnings = plan_searches(cfg, jobs, people)
    return dm.order_searches(posts, last_run, key) + dm.order_searches(persons, last_run, key), warnings


def one_off(args) -> list[dm.Search]:
    """The searches of --keywords / --hashtags on the command line (comma-separated), or [] without them."""
    return dm.keyword_searches(dm.split_list(getattr(args, "keywords", None) or ""),
                               dm.split_list(getattr(args, "hashtags", None) or ""))


def preview(cfg, args) -> list[dm.Search]:
    """Print every search (in run order) and its URL. Opens nothing, saves nothing."""
    jobs, people = modes(args)
    searches, warnings = ordered(cfg, args)
    for w in warnings:
        log.warning(f"{TAG} ⚠️  {w}")
    sl = slots(cfg, jobs, people)
    n_posts = sum(1 for s in searches if s.tab == "latest")
    log.info(f"{TAG} {n_posts} post searches + {len(searches) - n_posts} People searches for profile "
             f"{Config.PROFILE_NAME}. A run opens up to {cfg.MAX_SEARCHES_PER_RUN} (posts {sl['latest']}, People "
             f"{sl['people']}), oldest-run first; at most {cfg.MAX_POSTS_PER_DAY} posts a day.")
    for i, s in enumerate(searches, 1):
        label = s.intent if s.intent != "custom" else "your search / keywords / hashtags"
        log.info(f"\n{i:>3}. [{s.tab} · {label}{' · ' + s.domain if s.domain else ''}] ({len(s.query)} chars)\n"
                 f"     {s.query}\n     {s.url}")
    return searches
