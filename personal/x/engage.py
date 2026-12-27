"""
personal/x/engage.py
The --x-engage command: replies on X that add something real (engine/radar/engage.py chooses, writes and checks them).

  python main.py --profile NAME --x-engage                  the AI picks recent saved posts and drafts replies; shows
                                                           the ones waiting for you (review mode posts nothing)
  python main.py --profile NAME --x-engage --approve all    post the waiting replies you approve (or --approve ID,ID)
  python main.py --profile NAME --x-engage --reject ID,ID   drop replies (or --reject all)
  python main.py --profile NAME --x-engage --dry-run        draft and show; nothing is posted

Posting: at most X_COMMENTS_PER_DAY (5) in any 24 hours, 20-60 minutes apart, typed like a person, each reply checked
on the page afterwards. A check page or a "replies limited" notice stops at once and puts replies back in review mode
for a week. X_COMMENT_MODE=auto posts the drafts that pass every check without asking, but only after a week of
replies you approved yourself.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

from engine.core.config import Config
from engine.core.log import get_logger
from personal.x.config import XConfig

log = get_logger(__name__)
TAG = "[X Engage]"


def _generate(prompt: str) -> tuple[str | None, str]:
    from engine.ai.router import generate_with_provider
    return generate_with_provider(prompt, max_tokens=3000, temperature=0.4, purpose="radar", label="X replies")


def _judge(prompt: str) -> tuple[str | None, str]:
    from engine.ai.router import generate_with_provider
    return generate_with_provider(prompt, max_tokens=1500, temperature=0.0, purpose="radar", label="X reply check")


def _ids(value) -> list[str] | None:
    """'all' → None (every one); 'a,b c' → ['a', 'b', 'c']."""
    raw = str(value or "all").strip()
    if raw.lower() == "all":
        return None
    return [x for x in raw.replace(",", " ").split() if x]


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)          # naive UTC, like the rest of the X database


def draft(store, cfg, generate=None, judge=None, now: datetime | None = None) -> list[dict]:
    """Draft replies for recent saved posts (up to X_ENGAGE_DRAFTS waiting). Returns the new records."""
    from engine.radar import engage as en
    from engine.radar.score import split_terms

    room = cfg.ENGAGE_DRAFTS - len(store.replies(["drafted"]))
    if room <= 0:
        log.info(f"{TAG} {cfg.ENGAGE_DRAFTS} replies are already waiting for you: approve or reject them first.")
        return []
    if cfg.ENGAGE_MAX_POSTS <= 0:
        return []
    own = str((store.get_setting("own_handle") or {}).get("value") or "")
    authors = store.engaged_authors(cfg.ENGAGE_AUTHOR_DAYS)
    skipped: dict[str, int] = {}
    posts = []
    for p in store.posts_to_engage(cfg.ENGAGE_MAX_AGE_HOURS, cfg.ENGAGE_MAX_POSTS * 3):
        why = en.skip_reason(p, authors, own, cfg.ENGAGE_MAX_AGE_HOURS, now)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        posts.append(p)
        if len(posts) >= cfg.ENGAGE_MAX_POSTS:
            break
    if skipped:
        log.info(f"{TAG} Not considered: " + ", ".join(f"{k} {v}" for k, v in sorted(skipped.items())))
    if not posts:
        log.info(f"{TAG} No recent saved posts to reply to: run --x-radar first (replies only go to posts from the "
                 f"last {cfg.ENGAGE_MAX_AGE_HOURS:g} hours).")
        return []
    use_judge = (judge or _judge) if cfg.ENGAGE_AI_JUDGE else None
    records = en.draft_comments(posts, en.profile_for_ai(Config), en.profile_text(Config), generate or _generate,
                                store.recent_replies(50), split_terms(getattr(Config, "YOUR_SKILLS", "") or ""),
                                limit=room, batch=min(cfg.AI_BATCH, 8), judge=use_judge)
    store.save_replies(records)
    good = sum(1 for r in records if r["status"] == "drafted")
    log.info(f"{TAG} 💬 The AI looked at {len(posts)} posts: {good} replies passed every check, "
             f"{len(records) - good} did not (kept with the reasons).")
    return records


def show(items: list[dict]) -> None:
    if not items:
        log.info(f"{TAG} No replies waiting for you.")
        return
    log.info(f"\n{TAG} {len(items)} replies waiting for you (best first):")
    for it in items:
        a = it.get("author") or {}
        log.info(f"\n  id {it['post_id']}  @{a.get('handle', '')} — {it.get('angle', '')}, you can add "
                 f"{it.get('can_add', 0)}/10, author {it.get('worth_knowing', 0)}/10")
        log.info(f"    post : {' '.join((it.get('post_text') or '').split())[:180]}")
        log.info(f"    reply: {it.get('text', '')}")
        log.info(f"    {it.get('post_url', '')}")
    log.info("\n  Post them : --x-engage --approve all   (or --approve ID,ID)"
             "\n  Drop them : --x-engage --reject ID,ID  (or --reject all)")


@contextmanager
def _x_browser() -> Iterator[tuple[Callable[[str, str], dict], str]]:
    """(post(url, text) → result, your @handle) on the logged-in X browser; closed afterwards."""
    from engine.core.run_lock import hold_run_lock
    from personal.x.scraper.commenter import post_reply
    from personal.x.scraper.session_manager import close_browser, current_handle, get_authenticated_browser

    hold_run_lock("x", Config.PROFILE_NAME)
    playwright = context = None
    try:
        playwright, context, page = get_authenticated_browser(headless=XConfig.HEADLESS)
        if XConfig.SKIP_MEDIA:
            from personal.x.scraper.session_manager import skip_media
            skip_media(context)
        own = current_handle(page)
        yield (lambda url, text: post_reply(page, url, text, own, (XConfig.DELAY_MIN, XConfig.DELAY_MAX))), own
    finally:
        close_browser(playwright, context)


def post_approved(store, cfg, dry_run: bool = False, browser=None, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Post the approved replies within the caps, spaced out. Returns counts."""
    from engine.radar import engage as en
    from personal.x.scraper.session_manager import XBlockedError
    from personal.x.trial import note_error, track_run

    stats = {"posted": 0, "failed": 0, "expired": 0, "waiting": 0}
    posted_authors = store.posted_authors(cfg.ENGAGE_AUTHOR_DAYS)
    ready = []
    for it in store.replies(["approved"]):
        age = en.age_hours({"created_at": it.get("post_created_at"), "first_seen": it.get("post_first_seen")})
        if age is None or age > cfg.ENGAGE_MAX_AGE_HOURS:
            store.set_reply(it["post_id"], status="expired")
            stats["expired"] += 1
        elif it.get("author_lc") in posted_authors:
            store.set_reply(it["post_id"], status="skipped", problems=["you replied to this author recently"])
        else:
            ready.append(it)
            posted_authors.add(it.get("author_lc"))
    if stats["expired"]:
        log.info(f"{TAG} {stats['expired']} approved replies expired (the post is older than "
                 f"{cfg.ENGAGE_MAX_AGE_HOURS:g} hours now).")
    if not ready:
        return stats
    if dry_run:
        for it in ready:
            log.info(f"{TAG} [dry run] would reply to {it['post_url']}: {it['text']}")
        return stats
    if store.replies_posted_since(24) >= cfg.COMMENTS_PER_DAY:
        stats["waiting"] = len(ready)
        log.info(f"{TAG} {cfg.COMMENTS_PER_DAY} replies posted in the last 24 hours (X_COMMENTS_PER_DAY): the "
                 f"{len(ready)} approved ones wait for the next run.")
        return stats

    with track_run("engage", store) as rec, (browser() if browser else _x_browser()) as (post, own):
        if own:
            store.set_setting("own_handle", own)
        for i, it in enumerate(ready):
            _first, last = store.reply_times()
            wait = en.wait_seconds(store.replies_posted_since(24), cfg.COMMENTS_PER_DAY, last, cfg.COMMENT_GAP_MIN)
            if wait is None:
                stats["waiting"] = len(ready) - i
                log.info(f"{TAG} {cfg.COMMENTS_PER_DAY} replies in 24 hours reached: {stats['waiting']} approved "
                         "replies wait for the next run.")
                break
            if stats["posted"] > 0:
                wait = max(wait, en.next_gap(cfg.COMMENT_GAP_MIN, cfg.COMMENT_GAP_MAX))
            if wait > 0:
                at = datetime.now() + timedelta(seconds=wait)
                log.info(f"{TAG} ⏳ Next reply at {at:%H:%M} (replies are {cfg.COMMENT_GAP_MIN:g}-"
                         f"{cfg.COMMENT_GAP_MAX:g} min apart). Keep this running; Ctrl+C stops, and the approved "
                         "replies wait for the next run.")
                sleep(wait)
            log.info(f"{TAG} ✍️  Replying to {it['post_url']}")
            try:
                res = post(it["post_url"], it["text"])
            except XBlockedError as err:
                note_error(rec, err)                     # the live trial counts it as a check
                store.set_reply(it["post_id"], status="failed", error=str(err)[:300])
                store.set_setting("forced_review", True, reason=str(err)[:300])
                stats["failed"] += 1
                rec["failed"] = stats["failed"]
                stats["waiting"] = len(ready) - i - 1
                log.warning(f"{TAG} 🛑 {err} Replies are back in review mode for {en.TRIAL_DAYS} days; nothing more "
                            "is posted this run.")
                break
            if res.get("status") == "posted":
                store.set_reply(it["post_id"], status="posted", posted_at=_utcnow(), comment_url=res.get("comment_url"))
                stats["posted"] += 1
                rec["posted"] = stats["posted"]
                log.info(f"{TAG} ✅ Posted: {res.get('comment_url')}")
            else:
                store.set_reply(it["post_id"], status="failed", error=str(res.get("error") or "")[:300])
                stats["failed"] += 1
                rec["failed"] = stats["failed"]
                log.info(f"{TAG} ❌ Not posted: {res.get('error')}")
    return stats


def run_x_engage(args, generate=None, judge=None, browser=None, sleep: Callable[[float], None] = time.sleep) -> dict:
    """The --x-engage command (see the module docstring)."""
    from engine.radar import engage as en
    from personal.x.config import use_assisted_for_radar
    from personal.x.database.mongo_handler import XStore
    if getattr(args, "profile", None) and args.profile != Config.PROFILE_NAME:
        Config.load(args.profile)                 # this profile's login folder, database and settings
    cfg = XConfig.load()
    use_assisted_for_radar()
    dry_run = bool(getattr(args, "dry_run", False))
    store = XStore()
    try:
        if getattr(args, "reject", None):
            items = store.replies(["drafted", "approved"], _ids(args.reject))
            for it in items:
                store.set_reply(it["post_id"], status="rejected")
            log.info(f"{TAG} {len(items)} replies dropped.")
            return {"rejected": len(items)}
        if getattr(args, "approve", None) is not None:
            items = store.replies(["drafted"], _ids(args.approve))
            for it in items:
                store.set_reply(it["post_id"], status="approved", approved_at=_utcnow(), approved_by="you")
            if items:
                log.info(f"{TAG} {len(items)} replies approved.")
            elif not store.replies(["approved"]):
                log.info(f"{TAG} No waiting replies with those ids (see them with --x-engage).")
            return post_approved(store, cfg, dry_run, browser, sleep)

        if generate is None:                     # posts saved but not analysed yet (a run that ended early)
            from personal.x.main import analyse_saved
            analyse_saved()
        new = draft(store, cfg, generate, judge)
        first, _last = store.reply_times()
        forced = store.get_setting("forced_review") or {}
        ok, why = en.auto_allowed(cfg.COMMENT_MODE, first, forced.get("updated_at") if forced.get("value") else None)
        if ok and not dry_run:
            fresh = [r["post_id"] for r in new if r["status"] == "drafted"]
            for pid in fresh:
                store.set_reply(pid, status="approved", approved_at=_utcnow(), approved_by="auto")
            log.info(f"{TAG} Auto mode: {len(fresh)} replies that passed every check are posted.")
            return {"drafted": len(new), **post_approved(store, cfg, dry_run, browser, sleep)}
        if cfg.COMMENT_MODE == "auto":
            log.info(f"{TAG} X_COMMENT_MODE=auto, but not yet: {why}. These wait for your approval.")
        show(store.replies(["drafted"]))
        return {"drafted": len(new)}
    finally:
        store.close()
