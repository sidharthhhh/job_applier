"""
engine/radar/extract.py
Contacts and links from a post's text, links and the author's bio, each with how far it was checked.
Only what is written there is saved: no address or number is ever guessed, built from a name or looked up elsewhere.

  emails   found in the text (also "jobs [at] acme [dot] com"), then checked: syntax, system / throwaway
           addresses, the domain's mail server (MX), and your do-not-contact list
             public_verified    written publicly and the domain takes mail
             public_unverified  written publicly; the check could not run
             no_mail_server     the domain has no mail server (mail would bounce)
             invalid            not a usable address (system / throwaway / bad syntax)
             do_not_contact     on your do-not-contact list: never emailed
  phones   written with a phone word next to them ("call / WhatsApp / ph"), or in a phone's shape (+country code,
           or an Indian mobile number); stored as +country digits. valid / invalid (wrong length for its country).
           Saved for you to see only: nothing in this app calls or messages a number.
  links    the post's links (X's own t.co links are followed to where they go), then checked politely by the
           apply-link checker (robots.txt, per-site pace): job board → still open?, careers page → its board,
           form / job site → listed. A page that no longer exists (404 / 410) or a site that does not answer is
           flagged dead, and so is a job that is no longer on the company's board.

Platform-neutral: X Radar calls it with the posts it saved; other sources can too.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import UTC, datetime

from engine.applylinks.links import NO_AUTOMATION_HOSTS, classify, host_of, normalize
from engine.research.extractors import classify_email, extract_emails

VERSION = 1
PRIORITY_CLASSES = ("confirmed_opening", "hiring_signal", "collaboration_request")
APPLY_KINDS = ("ats", "form", "careers", "job_site", "linkedin_job")

# ── Emails ──────────────────────────────────────────────────────


def find_emails(text: str) -> list[str]:
    """Addresses written in the text (plain or "[at] / [dot]"), lower-case, in order. Nothing else."""
    return extract_emails(text or "")


def email_records(text: str, source: str, verify: Callable[[str], tuple[bool, str]] | None,
                  blocked: Callable[[str], str | None] | None, company_domain: str = "") -> list[dict]:
    """
    Each address in `text` with its status. `verify(email) -> (ok, reason)` is the pre-send check (syntax, system /
    throwaway addresses, MX); `blocked(email)` returns the do-not-contact entry that covers it.
    """
    out = []
    for email in find_emails(text):
        rec = {"email": email, "source": source, "kind": classify_email(email, company_domain) if company_domain
               else "", "status": "public_unverified", "note": ""}
        hit = blocked(email) if blocked else None
        if hit:
            rec.update(status="do_not_contact", note=f"on your do-not-contact list ({hit})")
        elif verify is not None:
            try:
                ok, reason = verify(email)
            except Exception as err:                       # DNS down etc.: keep it, unverified
                ok, reason = None, f"check failed: {err}"[:120]
            if ok:
                rec["status"] = "public_verified"
            elif ok is None:
                rec["note"] = reason
            else:
                rec["status"] = "no_mail_server" if "mx" in reason.lower() else "invalid"
                rec["note"] = reason[:120]
        out.append(rec)
    return out


# ── Phones ──────────────────────────────────────────────────────
_URLS = re.compile(r"(?:https?://|www\.)\S+|\b[\w.-]+\.[a-z]{2,24}/\S*|\S+@\S+", re.I)
_PHONE = re.compile(r"(?<![\w/#@$₹.,])(\+|00)?[\s(]*\d[\d\s\-.()]{6,18}\d(?![\w/%]|\.\d|,\d)")
_PHONE_WORDS = re.compile(r"\b(?:call|calls|phone|ph|mob|mobile|cell|whats\s?app|wa|tel|telephone|contact|text|"
                          r"sms|reach)\b\W{0,3}(?:me|us|at|on|no\.?|number|:)?\W{0,3}$|[📞☎📱]\W*$", re.I)
_YEARS = re.compile(r"^(?:19|20)\d\d\s*[-–]\s*(?:19|20)\d\d$")
_COUNTRY_LENGTHS = {"91": (10,), "1": (10,), "44": (9, 10), "61": (9,), "65": (8,), "971": (8, 9), "49": (6, 11)}


def _e164(digits: str, plus: bool, region: str) -> tuple[str, bool]:
    """(+digits, valid?) for the digits of a number; '' when it is not a phone number at all."""
    if plus:
        for code, lengths in _COUNTRY_LENGTHS.items():
            if digits.startswith(code):
                rest = digits[len(code):]
                ok = len(rest) in lengths if code != "49" else lengths[0] <= len(rest) <= lengths[1]
                if code == "91":
                    ok = ok and rest[:1] in tuple("23456789")          # Indian numbers never start with 0 / 1
                return f"+{digits}", ok
        return f"+{digits}", 8 <= len(digits) <= 15                  # E.164 length for other countries
    if region.upper() == "IN":
        if len(digits) == 10 and digits[0] in "6789":
            return f"+91{digits}", True
        if len(digits) == 11 and digits[0] == "0" and digits[1] in "23456789":    # 0 + mobile, or STD + landline
            return f"+91{digits[1:]}", True
        if len(digits) == 12 and digits.startswith("91") and digits[2] in "6789":
            return f"+{digits}", True
    return "", False


def find_phones(text: str, source: str, region: str = "IN") -> list[dict]:
    """
    Phone numbers written in the text: {number (+country digits), shown, source, status valid / invalid}.
    A number counts when it has a +country code, is an Indian mobile number (region IN), or has a phone word
    right before it; links, emails, years and amounts are skipped. Never guessed or completed.
    """
    clean = _URLS.sub(lambda m: " " * len(m.group(0)), text or "")     # same positions, no digits from links
    out: list[dict] = []
    for m in _PHONE.finditer(clean):
        shown = m.group(0).strip(" (")
        digits = re.sub(r"\D", "", shown)
        plus = shown.startswith(("+", "00"))
        if plus and shown.startswith("00"):
            digits = digits[2:]
        if not 7 <= len(digits) <= 15 or _YEARS.match(shown) or len(set(digits)) == 1:
            continue
        number, valid = _e164(digits, plus, region)
        worded = bool(_PHONE_WORDS.search(clean[max(0, m.start() - 30):m.start()]))
        if not number and not worded:
            continue                                                    # just a long number (ids, counts)
        number = number or digits
        if any(p["number"] == number for p in out):
            continue
        out.append({"number": number, "shown": shown, "source": source, "status": "valid" if valid else "invalid"})
    return out


# ── Links ───────────────────────────────────────────────────────


def link_records(post: dict) -> list[dict]:
    """The post's links (each once), cleaned and labelled by kind. X's display text is kept as `shown`."""
    out: list[dict] = []
    for lk in post.get("links") or []:
        url = normalize((lk or {}).get("url") or "")
        if not url or any(r["url"] == url for r in out):
            continue
        out.append({"url": url, "shown": (lk.get("shown") or "")[:200], "host": host_of(url), **classify(url)})
    return out


def _no_automation(url: str) -> bool:
    host = host_of(url)
    return any(host == h or host.endswith("." + h) for h in NO_AUTOMATION_HOSTS)


def dead_reason(client, url: str) -> str:
    """Why a link is dead ('' when it is not, or when we can't tell): 404 / 410, or the site does not answer."""
    if _no_automation(url) or not hasattr(client, "status_of"):
        return ""
    code = client.status_of(url)
    if code == 0:
        return "the site does not answer (domain not found or down)"
    if code in (404, 410):
        return f"the page no longer exists ({code})"
    return ""


class LinkChecker:
    """Checks links within a per-run budget; the same link is checked once per run, however many posts share it."""

    def __init__(self, client, keywords: list[str], max_exp: float, budget: int,
                 check: Callable[..., dict] | None = None, boards=None):
        from engine.applylinks.enrich import BoardCache, check_link
        self.client = client
        self.keywords = keywords
        self.max_exp = max_exp
        self.budget = budget
        self.check = check or check_link
        self.boards = boards if boards is not None else BoardCache(client)
        self.cache: dict[str, dict] = {}
        self.checked = 0

    def __call__(self, rec: dict) -> dict:
        """`rec` with the check's fields added (state, note, resolved_url, job, dead …). Never raises."""
        if rec["url"] in self.cache:
            return {**rec, **self.cache[rec["url"]]}
        if rec["kind"] == "social":
            fields: dict = {"state": "not_apply", "note": "social / profile link", "dead": False}
            return {**rec, **fields}
        if self.checked >= self.budget:
            return {**rec, "state": "unchecked", "note": "link check limit for this run reached (next run)",
                    "dead": False}
        self.checked += 1
        try:
            fields = dict(self.check(rec, self.client, self.boards, self.keywords, self.max_exp))
            final = fields.get("resolved_url") or rec["url"]
            state = fields.get("state")
            if state in ("unchecked", "listed", "page") or (state == "short_unresolved" and not _no_automation(final)):
                reason = dead_reason(self.client, final)
                if reason:
                    fields.update(state="dead", note=reason)
            fields["dead"] = fields.get("state") in ("dead", "closed")
        except Exception as err:                                       # one link never stops the run
            fields = {"state": "unchecked", "note": f"check failed: {err}"[:200], "dead": False}
        fields.setdefault("checked_at", datetime.now(UTC))
        self.cache[rec["url"]] = fields
        return {**rec, **fields}


def resolve_website(client, url: str) -> str:
    """Where a profile's website link (often a t.co short link) really goes; '' when it can't be followed."""
    from engine.applylinks.enrich import resolve_short
    clean = normalize(url or "")
    if not clean:
        return ""
    if classify(clean)["kind"] != "short":
        return clean
    try:
        final, _ = resolve_short(client, clean)
    except Exception:
        return ""
    return final or ""


# ── One post ────────────────────────────────────────────────────


def extract_post(post: dict, verify=None, blocked=None, links: LinkChecker | None = None,
                 region: str = "IN") -> dict:
    """
    The `extracted` record for one saved post: emails and phones from its text, its links (checked when `links` is
    given and the post is about hiring or collaboration), and the apply links / careers page among them.
    """
    analysis = post.get("analysis") or {}
    company_domain = ((analysis.get("author") or {}).get("company_domain") or "").lower()
    text = post.get("text") or ""
    records = link_records(post)
    worth_checking = analysis.get("hiring_class") in PRIORITY_CLASSES
    if links is not None and worth_checking:
        records = [links(r) for r in records]
    else:
        records = [{**r, "state": "unchecked", "dead": False,
                    "note": "not checked: the post is not about an opening" if links is not None else ""}
                   for r in records]
    apply_urls, careers = [], ""
    for r in records:
        kind = r.get("resolved_kind") or r["kind"]
        final = r.get("resolved_url") or r["url"]
        if r.get("dead") or r.get("state") in ("not_apply", "short_unresolved"):
            continue
        if kind == "careers" and not careers:
            careers = final
        if kind in APPLY_KINDS and final not in apply_urls:
            apply_urls.append(final)
    return {"version": VERSION, "at": datetime.now(UTC),
            "emails": email_records(text, "post", verify, blocked, company_domain),
            "phones": find_phones(text, "post", region),
            "links": records, "apply_urls": apply_urls, "careers_page": careers,
            "dead_links": sum(1 for r in records if r.get("dead")),
            "links_checked": bool(links is not None and worth_checking)}


def person_contacts(bio: str, verify=None, blocked=None, region: str = "IN") -> dict:
    """Emails and phones written in a person's bio (checked like a post's)."""
    return {"emails": email_records(bio or "", "bio", verify, blocked),
            "phones": find_phones(bio or "", "bio", region)}
