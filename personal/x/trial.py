"""
personal/x/trial.py — the one-week live trial (plan phase 11): every run on the X account is recorded, and
`--x-radar --trial` scores the last 7 days against the bar for turning on auto replies.

    with track_run("radar", store) as rec:     # x_runs: when, how long, searches, posts read, why it stopped, checks
        rec.update(searched=3, read=60)
    trial_command()                            # per day: runs, searches, posts read, useful finds, checks, replies

The bar (all must hold before X_COMMENT_MODE=auto):
  length      7 days since the first recorded run, with a run on at least 5 of them
  caps        posts read never above X_MAX_POSTS_PER_DAY on a day, searches never above X_MAX_SEARCHES_PER_RUN
  useful      at least 10 useful finds a day on average (posts first seen that day that reached act_now or
              worth_a_look; stamped once, so a score that drops as the post ages doesn't take it back)
  no checks   no captcha, "unusual activity", login wall or limit page on any run (also on an author profile), and
              no run where X showed nothing for several searches in a row
  replies     at least 10 drafted replies reviewed by you, 80% or more approved as written (there is no edit step,
              so approving means you'd post it as it is)
Days are UTC days, like the daily caps. The scorecard only reads the database: it never opens the browser.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Any

from engine.core.config import Config
from engine.core.log import get_logger

log = get_logger(__name__)
TAG = "[X Trial]"

TRIAL_DAYS = 7
MIN_RUN_DAYS = 5
MIN_USEFUL_PER_DAY = 10
MIN_REVIEWED = 10
MIN_APPROVED_SHARE = 0.8
USEFUL_BUCKETS = ("act_now", "worth_a_look")
_CURRENT: ContextVar[dict | None] = ContextVar("x_trial_current_run", default=None)


def _utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _day(when: datetime) -> str:
    return when.strftime("%Y-%m-%d")


@contextmanager
def track_run(command: str, store) -> Iterator[dict]:
    """Record one run on the X account in x_runs (radar / trends / engage), also when it fails or is stopped.
    Writes through `store` (an XStore); a store that can't save never breaks the run."""
    from personal.x.scraper.session_manager import XBlockedError, XLoginError

    rec: dict = {"command": command, "profile": (Config.PROFILE_NAME or "default").lower(),
                 "started_at": _utcnow(), "searched": 0, "read": 0, "new_posts": 0, "new_people": 0,
                 "posted": 0, "failed": 0, "stopped": "", "blocked": False, "check": "", "error": ""}
    token = _CURRENT.set(rec)
    try:
        yield rec
    except (XBlockedError, XLoginError) as err:            # a check page or a login wall: the trial counts it
        rec.update(blocked=True, check=str(err)[:300])
        raise
    except KeyboardInterrupt:
        rec["stopped"] = rec["stopped"] or "stopped by you (Ctrl+C)"
        raise
    except Exception as err:
        rec["error"] = f"{type(err).__name__}: {str(err)[:240]}"
        raise
    finally:
        _CURRENT.reset(token)
        rec["ended_at"] = _utcnow()
        rec["seconds"] = round((rec["ended_at"] - rec["started_at"]).total_seconds())
        touched = rec.pop("touched", True)                 # False: X was never opened (cap used, nothing to do)
        try:
            if touched or rec["blocked"] or rec["error"]:
                store.save_run(rec)
        except Exception as err:                           # the record is a bonus: never a reason to fail a run
            log.debug(f"{TAG} run not recorded: {type(err).__name__}")


def note_error(rec: dict, err) -> None:
    """A search that ended on an error: a check page or login wall counts as a check, a markup change as an error."""
    from personal.x.scraper.session_manager import XBlockedError, XLoginError

    if err is None:
        return
    if isinstance(err, (XBlockedError, XLoginError)):
        rec.update(blocked=True, check=str(err)[:300])
    else:
        rec["error"] = f"{type(err).__name__}: {str(err)[:240]}"


def note_current(err=None, check: str = "") -> None:
    """Mark the run in progress from code deep inside it: `err` (a caught XSessionError), or `check` (X showed nothing
    for several searches in a row, a soft block). Does nothing outside a recorded run."""
    rec = _CURRENT.get()
    if rec is None:
        return
    if err is not None:
        note_error(rec, err)
    elif check:
        rec.update(blocked=True, check=check[:300])


def scorecard(runs: list[dict], usage: dict[str, dict], useful: dict[str, int], replies: list[dict],
              today: datetime, max_posts: int, max_searches: int) -> dict:
    """The last TRIAL_DAYS UTC days of runs → {'rows', 'checks', 'ready', 'day', 'first'}. usage: day → {'read',
    'trend_read'} (x_usage); useful: day → useful finds first seen that day; replies: x_engagement docs."""
    start = (today - timedelta(days=TRIAL_DAYS - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    days = [_day(start + timedelta(days=i)) for i in range(TRIAL_DAYS)]
    in_window = [r for r in runs if isinstance(r.get("started_at"), datetime) and r["started_at"] >= start]
    first = min((r["started_at"] for r in runs if isinstance(r.get("started_at"), datetime)), default=None)

    rows: list[dict[str, Any]] = []
    for d in days:
        mine = [r for r in in_window if _day(r["started_at"]) == d]
        radar = [r for r in mine if r.get("command") == "radar"]
        drafted = [x for x in replies if isinstance(x.get("created_at"), datetime) and _day(x["created_at"]) == d]
        rows.append({
            "day": d, "runs": len(mine), "radar_runs": len(radar),
            "searches": sum(int(r.get("searched") or 0) for r in mine if r.get("command") != "engage"),
            "max_searches": max((int(r.get("searched") or 0) for r in radar), default=0),
            "read": int((usage.get(d) or {}).get("read") or 0),
            "trend_read": int((usage.get(d) or {}).get("trend_read") or 0), "useful": int(useful.get(d, 0)),
            "checks": sum(1 for r in mine if r.get("blocked")), "errors": sum(1 for r in mine if r.get("error")),
            "drafted": len(drafted), "posted": sum(int(r.get("posted") or 0) for r in mine),
        })

    reviewed = [x for x in replies if isinstance(x.get("created_at"), datetime) and x["created_at"] >= start
                and (x.get("status") == "rejected" or x.get("approved_by") == "you")]
    approved = sum(1 for x in reviewed if x.get("approved_by") == "you" and x.get("status") != "rejected")
    run_days = [r for r in rows if r["runs"]]
    radar_days = [r for r in rows if r["radar_runs"]]
    day_no = (today.date() - first.date()).days + 1 if first else 0
    avg_useful = sum(r["useful"] for r in radar_days) / len(radar_days) if radar_days else 0.0
    share = approved / len(reviewed) if reviewed else 0.0
    over_posts = [r["day"] for r in rows if r["read"] > max_posts]
    over_searches = [r["day"] for r in rows if r["max_searches"] > max_searches]
    checks = sum(r["checks"] for r in rows)

    def status(ok: bool, waiting: bool = False) -> str:
        return "pass" if ok else "wait" if waiting else "fail"

    length_ok = day_no >= TRIAL_DAYS and len(run_days) >= MIN_RUN_DAYS
    results = [
        ("length", status(length_ok, waiting=True),
         f"day {min(day_no, TRIAL_DAYS)} of {TRIAL_DAYS}, runs on {len(run_days)} day(s) (needs {MIN_RUN_DAYS})"),
        ("caps", status(not over_posts and not over_searches),
         f"at most {max_posts} posts a day and {max_searches} searches a run"
         + (f"; over on {', '.join(over_posts + over_searches)}" if over_posts or over_searches else "")),
        ("useful", status(avg_useful >= MIN_USEFUL_PER_DAY, waiting=not radar_days),
         f"{avg_useful:.1f} useful finds a day on average (needs {MIN_USEFUL_PER_DAY})"),
        ("no checks", status(checks == 0), f"{checks} run(s) stopped by an X check page or login wall"),
        ("replies", status(len(reviewed) >= MIN_REVIEWED and share >= MIN_APPROVED_SHARE,
                           waiting=len(reviewed) < MIN_REVIEWED),
         f"{len(reviewed)} reviewed, {share:.0%} approved as written (needs {MIN_REVIEWED} reviewed and "
         f"{MIN_APPROVED_SHARE:.0%})"),
    ]
    return {"rows": rows, "checks": results, "ready": all(s == "pass" for _, s, _ in results), "day": day_no,
            "first": first}


_ICON = {"pass": "✅", "wait": "⏳", "fail": "❌"}
_HINT = {
    "useful": "too few finds: run --x-radar --preview-search and sharpen X_KEYWORDS / X_HASHTAGS, or "
              "--calibrate so the scores learn what you like",
    "no checks": "X showed a check: solve it in the window, then slow down (fewer runs a day, X_DELAY_MIN / "
                 "X_DELAY_MAX up) and let the account rest a day before the next run",
    "caps": "a cap was passed: check X_MAX_POSTS_PER_DAY / X_MAX_SEARCHES_PER_RUN in your profile.env",
    "replies": "replies you drop show what to fix: --x-engage --reject keeps the reasons; edit YOUR_SKILLS / "
               "YOUR_PROJECTS so the AI has real things to say",
}


def show(card: dict, max_posts: int) -> None:
    first = card["first"]
    log.info(f"\n{TAG} One-week live trial — profile {Config.PROFILE_NAME}"
             + (f", first recorded run {first:%d %b %Y} (day {card['day']})" if first else ", no run recorded yet"))
    log.info(f"  {'day (UTC)':<11}{'runs':>5}{'searches':>10}{f'read/{max_posts}':>10}{'useful':>8}{'checks':>8}"
             f"{'errors':>8}{'replies drafted/posted':>24}")
    for r in card["rows"]:
        day = datetime.strptime(r["day"], "%Y-%m-%d").strftime("%a %d %b")
        read = f"{r['read']}+{r['trend_read']}" if r.get("trend_read") else str(r["read"])   # + X Trends' own reads
        log.info(f"  {day:<11}{r['runs']:>5}{r['searches']:>10}{read:>10}{r['useful']:>8}{r['checks']:>8}"
                 f"{r['errors']:>8}{str(r['drafted']) + ' / ' + str(r['posted']):>24}")
    log.info("")
    for name, state, detail in card["checks"]:
        log.info(f"  {_ICON[state]} {name:<10} {detail}")
        if state == "fail" and name in _HINT:
            log.info(f"               → {_HINT[name]}")
    if any(r.get("trend_read") for r in card["rows"]):
        log.info("  (read: X Radar's posts, which the daily cap counts, + X Trends' own reads)")
    if card["ready"]:
        log.info(f"\n{TAG} ✅ The trial passed. To let replies that pass every check post without asking, set "
                 "X_COMMENT_MODE=auto in your profile.env (it still waits until a week after your first posted "
                 "reply, and goes back to review for a week after any X check).")
    elif not first:
        log.info(f"\n{TAG} Start it with one run a day: --x-radar (searches), then --x-engage (reply drafts to "
                 "review). This scorecard fills in as you go.")
    else:
        log.info(f"\n{TAG} Not yet: keep X_COMMENT_MODE=review and one --x-radar + one --x-engage a day. "
                 "Run --x-radar --trial again tomorrow.")


def trial_command(store=None, today: datetime | None = None) -> dict:
    """--x-radar --trial: read the last 7 days from the database and print the scorecard (never opens X)."""
    from personal.x.config import XConfig
    from personal.x.database.mongo_handler import XStore

    cfg = XConfig.load()
    own = store is None
    store = store or XStore()
    today = today or _utcnow()
    since = (today - timedelta(days=TRIAL_DAYS - 1)).replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        card = scorecard(store.all_runs(), store.read_by_day(since), store.useful_by_day(since),
                         store.replies_since(since), today, cfg.MAX_POSTS_PER_DAY, cfg.MAX_SEARCHES_PER_RUN)
    finally:
        if own:
            store.close()
    show(card, cfg.MAX_POSTS_PER_DAY)
    return card
