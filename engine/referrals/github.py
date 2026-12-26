"""
engine/referrals/github.py — your GitHub network: the people you follow and who follow you (public API; YOUR_GITHUB
in profile.env, REFERRAL_GITHUB=false to turn it off).

Each person's public name, company and job title (the first line of their bio) are saved in referral_people
(source "github") and looked up again after REFERRAL_GITHUB_REFRESH_DAYS; nothing else of theirs is kept. Their email is never
taken: GitHub's rules forbid using its data for unsolicited email, and you send every ask yourself anyway. Without
GITHUB_TOKEN GitHub allows 60 requests an hour, so a big network fills in over a few runs (at most
REFERRAL_GITHUB_MAX_LOOKUPS profile lookups per run); someone you no longer follow, and who doesn't follow you,
stops being suggested.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import requests

from engine.core.log import get_logger
from engine.referrals.companies import company_key
from engine.referrals.people import split_headline

log = get_logger("referrals")

API = "https://api.github.com"
SOURCE = "github"
MAX_PAGES = 5                                   # 500 followers and 500 followed, at most
_LOGIN = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")


def _age_days(value) -> float | None:
    if not isinstance(value, datetime):
        return None
    return (datetime.now(UTC) - (value if value.tzinfo else value.replace(tzinfo=UTC))).total_seconds() / 86400


class RateLimited(Exception):
    pass


class NotFound(Exception):
    pass


def github_login(value: str) -> str:
    """'https://github.com/jane-doe' / '@jane-doe' / 'jane-doe' → 'jane-doe' ('' when it isn't a GitHub login)."""
    text = str(value or "").strip()
    m = re.search(r"github\.com/([^/?#\s]+)", text, re.I)
    login = (m.group(1) if m else text).lstrip("@").strip("/")
    return login if _LOGIN.match(login) else ""


class GitHub:
    """GET requests to api.github.com, with the hourly allowance tracked (`remaining`)."""

    def __init__(self, token: str = "", session=None, timeout: float = 15):
        self.session = session or requests.Session()
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                        "User-Agent": "job-applier-referrals"}
        if token:
            self.headers["Authorization"] = f"Bearer {token}"
        self.timeout = timeout
        self.remaining: int | None = None

    def get(self, path: str, params: dict | None = None):
        r = self.session.get(API + path, headers=self.headers, params=params, timeout=self.timeout,
                             allow_redirects=False)
        try:
            self.remaining = int(r.headers.get("X-RateLimit-Remaining", ""))
        except ValueError:
            pass
        if r.status_code == 404:
            raise NotFound(path)
        if r.status_code in (403, 429) and (self.remaining == 0 or "rate limit" in r.text.lower()):
            raise RateLimited(path)
        if r.status_code != 200:
            return None
        return r.json()


def _logins(gh: GitHub, path: str) -> tuple[set[str], bool]:
    """(logins, complete) from a followers / following list."""
    found: set[str] = set()
    for page in range(1, MAX_PAGES + 1):
        batch = gh.get(path, {"per_page": 100, "page": page})
        if not isinstance(batch, list):
            return found, False
        found |= {str(u.get("login")) for u in batch if isinstance(u, dict) and _LOGIN.match(str(u.get("login") or ""))}
        if len(batch) < 100:
            return found, True
    return found, False


def network(gh: GitHub, login: str) -> tuple[dict[str, str], bool]:
    """({login: 'mutual' | 'follows_you' | 'you_follow'}, complete)."""
    followers, done1 = _logins(gh, f"/users/{login}/followers")
    following, done2 = _logins(gh, f"/users/{login}/following")
    net = dict.fromkeys(followers & following, "mutual")
    net.update(dict.fromkeys(followers - following, "follows_you"))
    net.update(dict.fromkeys(following - followers, "you_follow"))
    net.pop(login, None)
    return net, done1 and done2


def _company(field: str, bio: str) -> str:
    """GitHub's company field ('@razorpay', 'Razorpay | ex-Zeta'), else the bio's 'at …' part."""
    first = re.split(r"\s*[|,•·/]\s*|\s+and\s+", str(field or "").strip())[0].strip()
    first = first.split()[0].lstrip("@") if first.startswith("@") else first.lstrip("@")
    return first[:80] or split_headline(bio)[1]


def person_from(user: dict, follow: str) -> dict:
    login = str(user.get("login") or "")
    name = " ".join(str(user.get("name") or "").split())[:80]
    bio = " ".join(str(user.get("bio") or "").split())[:200]
    company = _company(str(user.get("company") or ""), bio)
    parts = name.split()
    tie = _tie(follow)
    return {"key": f"gh:{login.lower()}", "name": name, "first_name": parts[0] if parts else "",
            "last_name": " ".join(parts[1:]), "url": f"https://github.com/{login}", "email": "",
            "company": company, "company_key": company_key(company), "title": split_headline(bio)[0][:120],
            "follow": follow, "ties": [tie], "source": SOURCE, "gh_checked_at": datetime.now(UTC)}


def _tie(follow: str) -> dict:
    return {"kind": "github_mutual"} if follow == "mutual" else {"kind": "github", "detail": follow}


def sync_github(store, login: str, token: str = "", max_lookups: int = 50, refresh_days: int = 30,
                gh: GitHub | None = None) -> dict:
    """Bring your GitHub network up to date in referral_people. Counts: people, looked_up, waiting, gone."""
    gh = gh or GitHub(token)
    try:
        net, complete = network(gh, login)
    except NotFound:
        log.warning(f"[Referrals] GitHub: no user '{login}' (YOUR_GITHUB): skipped")
        return {}
    except RateLimited:
        log.warning("[Referrals] GitHub's hourly limit is used up: your GitHub network is updated next run "
                    "(a GITHUB_TOKEN raises the limit)")
        return {"rate_limited": True}
    except requests.RequestException as err:
        log.warning(f"[Referrals] GitHub not reachable ({type(err).__name__}): your GitHub network is updated next run")
        return {}
    saved = {p["key"]: p for p in store.all_people(with_gone=True, source=SOURCE)}
    looked = waiting = 0
    stopped = False                                     # the hourly limit, or GitHub stopped answering
    for other, follow in sorted(net.items()):
        old = saved.get(f"gh:{other.lower()}")
        age = _age_days(old.get("gh_checked_at")) if old else None
        fresh = old is not None and age is not None and age < refresh_days
        can_look = not stopped and looked < max_lookups and (gh.remaining is None or gh.remaining > 2)
        if old is not None and (fresh or not can_look):
            if old.get("follow") != follow or old.get("gone"):     # back in your network: suggested again
                store.save_person({**old, "follow": follow, "ties": [_tie(follow)]})
            waiting += not fresh
            continue
        if not can_look:
            waiting += 1
            continue
        try:
            user = gh.get(f"/users/{other}")
        except NotFound:
            continue
        except (RateLimited, requests.RequestException):
            stopped, waiting = True, waiting + 1
            continue
        looked += 1
        if isinstance(user, dict):
            store.save_person(person_from(user, follow))
    gone = store.mark_gone({f"gh:{u.lower()}" for u in net}, source=SOURCE) if complete else 0
    with_company = sum(1 for p in store.all_people(source=SOURCE) if p.get("company_key"))
    log.info(f"[Referrals] 🐙 GitHub: {len(net)} people you follow or who follow you ({with_company} show a company)"
             + (f" · {looked} looked up" if looked else "")
             + (f" · {waiting} more next run (hourly limit; a GITHUB_TOKEN raises it)" if waiting else "")
             + (f" · {gone} no longer in your network" if gone else ""))
    return {"people": len(net), "looked_up": looked, "waiting": waiting, "gone": gone}
