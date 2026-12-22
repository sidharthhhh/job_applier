"""
engine/applylinks/enrich.py
Check one apply link, politely (robots.txt, per-site pace, blocked sites left alone):
  short link    followed hop by hop to where it really goes (never lnkd.in / linkedin.com: LinkedIn's robots.txt
                forbids automated access, so those stay for you to open)
  job board     the company's public job feed (Greenhouse, Lever, Ashby, Workable, …) is read once per board:
                the linked job's title, location, work mode, date, whether it is still open and whether it fits you;
                a link to the whole board lists the roles on it that fit you
  careers page  the page is read once: a job board it links to is checked as above, else its own job data
Nothing is submitted anywhere; only public pages and feeds are read.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from engine.applylinks.links import NO_AUTOMATION_HOSTS, classify, host_of, normalize
from engine.core.log import get_logger
from engine.research.enrichers import JOB_FETCHERS, jobs_from_jsonld, relevant_jobs
from engine.research.extractors import detect_ats

log = get_logger(__name__)

MAX_HOPS = 5
MAX_FIT_ROLES = 5


def _blocked_by_linkedin(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in NO_AUTOMATION_HOSTS)


def resolve_short(client, url: str) -> tuple[str | None, str]:
    """(final URL, note). The final URL is None when the link can't or mustn't be followed."""
    current = url
    for _ in range(MAX_HOPS):
        if _blocked_by_linkedin(current):
            return None, "LinkedIn short link: open it yourself (LinkedIn does not allow automated access)"
        target = client.redirect_target(current)
        if not target:
            return None, "could not follow it (not allowed by the site's robots.txt, or no redirect)"
        clean = normalize(target)
        if not clean:
            return None, "it points to something that is not a web page"
        if classify(clean)["kind"] != "short":
            return clean, ""
        current = clean
    return None, "too many redirects"


def _job_view(job: dict, keywords: list[str], max_exp: float) -> dict:
    return {"title": job.get("title", ""), "location": job.get("location", ""), "workplace": job.get("workplace") or
            ("remote" if job.get("remote") else ""), "posted_at": str(job.get("posted_at") or "")[:10],
            "url": job.get("url") or "", "salary": job.get("salary") or "",
            "fits": bool(relevant_jobs([job], keywords, max_exp))}


class BoardCache:
    """One read per job board per run, however many links point to it."""

    def __init__(self, client):
        self.client = client
        self._jobs: dict[tuple[str, str], list[dict] | None] = {}
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()

    def jobs(self, ats: str, token: str) -> list[dict] | None:
        key = (ats, token.lower())
        with self._guard:
            lock = self._locks.setdefault(key, threading.Lock())
        with lock:                            # parallel checks of one board wait for a single read
            if key not in self._jobs:
                try:
                    self._jobs[key] = JOB_FETCHERS[ats](self.client, token)
                except Exception as err:      # one bad feed never stops the run
                    log.info(f"[ApplyLinks] ⚠️  {ats}/{token}: feed not readable ({err})")
                    self._jobs[key] = None
            return self._jobs[key]


def check_board_link(info: dict, url: str, boards: BoardCache, keywords: list[str], max_exp: float) -> dict:
    """Job details for a job-board link whose feed can be read."""
    jobs = boards.jobs(info["ats"], info["token"])
    if jobs is None:
        return {"state": "unchecked", "note": "the job board's public feed did not answer"}
    if info.get("job_id"):
        jid = info["job_id"].lower()
        job = next((j for j in jobs if jid in str(j.get("url") or "").lower()), None)
        if job is None and getattr(jobs, "partial", False):
            return {"state": "unchecked", "note": "the company's job board is too big to read whole: open the link"}
        if job is None:
            return {"state": "closed", "note": "this job is no longer on the company's job board"}
        view = _job_view(job, keywords, max_exp)
        return {"state": "open", "job": view, "fits": view["fits"]}
    fit = relevant_jobs(jobs, keywords, max_exp)
    return {"state": "open" if jobs else "closed", "board_roles": len(jobs), "fits": bool(fit),
            "fit_roles": [_job_view(j, keywords, max_exp) for j in fit[:MAX_FIT_ROLES]],
            "note": "" if jobs else "the job board has no open roles"}


def check_page(client, url: str, boards: BoardCache, keywords: list[str], max_exp: float) -> dict:
    """A careers / company page: its job board if it links one, else the job data the page publishes itself."""
    page = client.get_page(url)
    if not page:
        return {"state": "unchecked", "note": "page not readable (robots.txt, blocked or not HTML)"}
    final_url, html = page
    for ats, token in detect_ats(html).items():
        if ats in JOB_FETCHERS:
            out = check_board_link({"ats": ats, "token": token, "job_id": ""}, final_url, boards, keywords, max_exp)
            return {**out, "board": f"{ats}/{token}"}
    jobs = jobs_from_jsonld(html)
    if jobs:
        fit = relevant_jobs(jobs, keywords, max_exp)
        return {"state": "open", "board_roles": len(jobs), "fits": bool(fit),
                "fit_roles": [_job_view(j, keywords, max_exp) for j in fit[:MAX_FIT_ROLES]]}
    return {"state": "page", "note": "no job board or job data found on the page: open it to see"}


def check_link(rec: dict, client, boards: BoardCache, keywords: list[str], max_exp: float) -> dict:
    """The fields to store for one link after checking it (never raises)."""
    out: dict = {"checked_at": datetime.now(UTC)}
    url, info = rec["url"], {k: rec.get(k, "") for k in ("kind", "ats", "token", "job_id")}
    try:
        if info["kind"] == "short":
            final, note = resolve_short(client, url)
            if not final:
                return {**out, "state": "short_unresolved", "note": note}
            info = classify(final)
            out.update(resolved_url=final, resolved_kind=info["kind"], resolved_ats=info["ats"])
            url = final
            if info["kind"] == "social":
                return {**out, "state": "not_apply", "note": "the short link leads to a social / chat page"}
        if info["kind"] == "ats" and info["ats"] in JOB_FETCHERS and info.get("token"):
            return {**out, **check_board_link(info, url, boards, keywords, max_exp)}
        if info["kind"] in ("careers", "company"):
            return {**out, **check_page(client, url, boards, keywords, max_exp)}
        notes = {"form": "application form: open it to apply", "job_site": "job portal listing: open it to apply",
                 "linkedin_job": "LinkedIn job: apply on LinkedIn", "document": "shared document (often the job description)",
                 "ats": "job board without a public feed: open it to apply"}
        return {**out, "state": "listed", "note": notes.get(info["kind"], "")}
    except Exception as err:                   # a link never breaks the run
        return {**out, "state": "unchecked", "note": f"check failed: {err}"[:200]}
