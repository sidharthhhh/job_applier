"""
engine/linkedin/profile_email.py
The browser-free half of --find-email: which inputs are LinkedIn profiles, which emails a profile shows, and a guarded
fetch of the person's own website. Nothing is guessed: an email is kept only where it is written.

Security:
  - Only https://www.linkedin.com/in/<name>/ is ever opened in the logged-in browser: any other link, a company page,
    a post or a look-alike domain is refused, so a pasted link can't take your LinkedIn session anywhere else.
  - A website comes from the person's own Contact info, so it is treated as untrusted: http(s) only, standard ports,
    public addresses only (no localhost, private, link-local or cloud metadata addresses), every redirect checked
    the same way, robots.txt respected, HTML only, size-capped. No LinkedIn cookies are ever sent to it.
  - Beyond the profile, only pages the person or their company published are read: the company's LinkedIn page
    (https://www.linkedin.com/company/<name>/about/, its name checked like a profile's), the company's own website
    (the same guarded fetch) and GitHub's public user API (a fixed address, no key, no redirects).
  - Logs show emails and phones masked (j***@acme.com, *******123); the full ones are shown in the console and saved in
    your database. Phones are never called or messaged by the tool.
"""

from __future__ import annotations

import html as html_lib
import ipaddress
import json
import re
import socket
from urllib.parse import quote, unquote, urljoin, urlparse

from engine.mail.email_verifier import PERSONAL_DOMAINS

_SLUG = re.compile(r"^[A-Za-z0-9\-_.%À-ɏ]{3,100}$")
_PROFILE_URL = re.compile(r"^(?:https?://)?(?:[a-z]{2,3}\.|www\.)?linkedin\.com/in/([^/?#\s]+)/?", re.IGNORECASE)
_EMAIL = re.compile(r"(?<![\w.%+-])([A-Za-z0-9][A-Za-z0-9._%+-]{0,63}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
                    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.[A-Za-z]{2,24})(?![\w-])")
_OBFUSCATED = re.compile(r"\b([A-Za-z0-9._%+-]{1,64})\s*(?:\[at\]|\(at\)|\s+at\s+)\s*([A-Za-z0-9-]{1,63})\s*"
                         r"(?:\[dot\]|\(dot\)|\s+dot\s+|\.)\s*([A-Za-z]{2,24})\b", re.IGNORECASE)
_IGNORED_LOCAL = {"noreply", "no-reply", "donotreply", "do-not-reply", "example", "test", "email", "name", "your",
                  "yourname", "user", "username"}
_IGNORED_DOMAINS = {"example.com", "example.org", "domain.com", "email.com", "linkedin.com", "sentry.io",
                    "wixpress.com", "sentry-next.wixpress.com"}
_FILE_EXT = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|ico|css|js|pdf)$", re.IGNORECASE)
# Links in Contact info that are someone else's site, not the person's own
_NOT_OWN_SITE = ("linkedin.com", "lnkd.in", "x.com", "twitter.com", "facebook.com", "instagram.com", "youtube.com",
                 "youtu.be", "tiktok.com", "wa.me", "whatsapp.com", "t.me", "telegram.me", "google.com", "bit.ly",
                 "linktr.ee", "github.com", "gitlab.com", "calendly.com", "cal.com", "topmate.io", "zcal.co",
                 "tidycal.com")       # GitHub, booking pages… are kept as ways to reach them, not read as a site
MAX_PAGE_BYTES = 600_000


# ── Inputs ──────────────────────────────────────────────────────
def normalize_profile(value: str) -> str | None:
    """'jane-doe', 'linkedin.com/in/jane-doe', 'https://in.linkedin.com/in/jane-doe/?x=1' →
    'https://www.linkedin.com/in/jane-doe/'. None for anything else (a company page, a post, another site)."""
    v = (value or "").strip().strip("'\"<>").strip()
    if not v:
        return None
    m = _PROFILE_URL.match(v)
    if m:
        slug = m.group(1)
    elif "/" in v or ("." in v and not _SLUG.match(v)):
        return None
    else:
        slug = v.lstrip("@")
    slug = unquote(slug).strip()
    if not _SLUG.match(slug) or slug.lower() in {"in", "me", "feed", "company", "school", "jobs"}:
        return None
    return f"https://www.linkedin.com/in/{slug}/"


def slug_of(profile_url: str) -> str:
    m = _PROFILE_URL.match(profile_url or "")
    return unquote(m.group(1)).lower() if m else ""


def read_inputs(values: list[str] | None, file_text: str | None = None, limit: int = 500) -> tuple[list[str], list[str]]:
    """(profile URLs in order, each once; inputs that are not LinkedIn profiles). Values may hold several links
    separated by commas or spaces; a file has one per line (commas also split; # starts a comment; a line with
    spaces in an entry is not a profile)."""
    raw: list[str] = []
    for v in values or []:
        raw += [x for x in re.split(r"[,\s]+", v or "") if x]
    for line in (file_text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            raw += [x.strip() for x in line.split(",") if x.strip()]
    good: dict[str, str] = {}
    bad: list[str] = []
    for item in raw:
        url = None if re.search(r"\s", item) else normalize_profile(item)
        if url:
            good.setdefault(slug_of(url), url)
        else:
            bad.append(item[:120])
    return list(good.values())[:limit], bad


# ── Emails ──────────────────────────────────────────────────────
def mask(email: str) -> str:
    """For logs: 'jane.doe@acme.com' → 'j***@acme.com'."""
    local, _, domain = (email or "").partition("@")
    return f"{local[:1]}***@{domain}" if domain else "***"


def clean_email(value: str) -> str:
    e = unquote((value or "").strip()).split("?", 1)[0].strip().strip(".,;:()[]<>\"'").lower()
    if e.startswith("mailto:"):
        e = e[7:]
    if e.count("@") != 1 or len(e) > 254:
        return ""
    local, domain = e.split("@")
    if (not local or local in _IGNORED_LOCAL or domain in _IGNORED_DOMAINS or _FILE_EXT.search(e)
            or "." not in domain or ".." in e):
        return ""
    return e


def emails_in_text(text: str) -> list[str]:
    found = [m.group(1) for m in _EMAIL.finditer(text or "")]
    found += [f"{u}@{d}.{t}" for u, d, t in _OBFUSCATED.findall(text or "")]
    out: dict[str, None] = {}
    for e in found:
        c = clean_email(e)
        if c:
            out.setdefault(c)
    return list(out)


def emails_from_contact(payload: dict | None) -> list[str]:
    """The emails in LinkedIn's Contact info dialog: its mailto links; only when there are none, any written in it
    (a dialog's text runs link labels together, so a text match next to a mailto link can be a wrong one)."""
    if not payload:
        return []
    out: dict[str, None] = {}
    for link in payload.get("links") or []:
        href = (link.get("href") or "").strip()
        if href.lower().startswith("mailto:"):
            c = clean_email(href)
            if c:
                out.setdefault(c)
    if out:
        return list(out)
    return emails_in_text(payload.get("text") or "")


def own_websites(payload: dict | None, limit: int = 2) -> list[str]:
    """The person's own websites listed in Contact info (not LinkedIn, social networks or link shorteners)."""
    out: list[str] = []
    for link in (payload or {}).get("links") or []:
        href = (link.get("href") or "").strip()
        p = urlparse(href)
        host = (p.hostname or "").lower()
        if p.scheme not in ("http", "https") or not host:
            continue
        if any(host == d or host.endswith("." + d) for d in _NOT_OWN_SITE):
            continue
        root = f"{p.scheme}://{p.netloc}"
        url = href if p.path not in ("", "/") else root + "/"
        if all(urlparse(u).hostname != host for u in out):          # one per site: its pages are read anyway
            out.append(url)
        if len(out) >= limit:
            break
    return out


# ── The person's own website, fetched safely ────────────────────
def public_host(host: str) -> bool:
    """True when every address the host resolves to is a public one (no localhost / private / link-local /
    metadata / reserved addresses)."""
    host = (host or "").strip().lower().rstrip(".")
    if not host or host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan", ".home")):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except (OSError, UnicodeError):
        return False
    addrs = {str(info[4][0]) for info in infos}
    if not addrs:
        return False
    for a in addrs:
        try:
            ip = ipaddress.ip_address(a.split("%", 1)[0])
        except ValueError:
            return False
        if not ip.is_global or ip.is_multicast:
            return False
    return True


def _safe_url(url: str) -> bool:
    p = urlparse(url or "")
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password:
        return False
    if p.port not in (None, 80, 443):
        return False
    return public_host(p.hostname)


def safe_fetch(client, url: str, max_hops: int = 3) -> tuple[str, str] | None:
    """(final URL, HTML) of a page on someone's own site, or None. `client` is a PoliteClient (robots.txt, pacing):
    redirects are followed one by one, each target checked like the first."""
    for _ in range(max_hops + 1):
        if not _safe_url(url) or not client.allowed(url):
            return None
        host = urlparse(url).netloc
        client._throttle(host)
        try:
            r = client.session.get(url, timeout=client.timeout, stream=True, allow_redirects=False)
        except Exception:
            return None
        try:
            if r.is_redirect or r.status_code in (301, 302, 303, 307, 308):
                nxt = r.headers.get("location", "")
                if not nxt:
                    return None
                url = urljoin(url, nxt)
                continue
            if r.status_code != 200 or "html" not in r.headers.get("content-type", "").lower():
                return None
            body = r.raw.read(MAX_PAGE_BYTES, decode_content=True)
        except Exception:
            return None
        finally:
            r.close()
        try:
            return url, body.decode("utf-8")
        except UnicodeDecodeError:
            return url, body.decode("latin-1", errors="replace")
    return None


def _same_site(email_domain: str, site_host: str) -> bool:
    site = site_host.lower()
    site = site[4:] if site.startswith("www.") else site
    return email_domain == site or email_domain.endswith("." + site) or site.endswith("." + email_domain)


def emails_on_page(html: str, page_url: str, limit: int = 3) -> list[str]:
    """Emails on the person's own page: mailto links, then emails written on it, only on the site's own domain or a
    personal webmail domain (a page also carries theme authors', hosts' and others' addresses)."""
    host = urlparse(page_url).hostname or ""
    found: dict[str, None] = {}
    for href in re.findall(r"""href\s*=\s*["']\s*mailto:([^"'?\s]+)""", html or "", re.IGNORECASE):
        c = clean_email(html_lib.unescape(href))
        if c:
            found.setdefault(c)
    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html or "", flags=re.IGNORECASE | re.DOTALL)
    text = html_lib.unescape(re.sub(r"<[^>]+>", " ", text))
    for e in emails_in_text(text):
        found.setdefault(e)
    keep = [e for e in found if _same_site(e.split("@")[1], host) or e.split("@")[1] in PERSONAL_DOMAINS]
    return keep[:limit]


def site_pages(url: str) -> list[str]:
    """The pages read on someone's own site: the listed page, its home page, /contact and /about."""
    p = urlparse(url)
    root = f"{p.scheme}://{p.netloc}"
    pages = [url, root + "/", root + "/contact", root + "/about"]
    return list(dict.fromkeys(pages))


# ── Phones and other ways to reach someone (only as they published them) ──────
def phones_in_text(text: str, source: str, region: str = "IN") -> list[dict]:
    """Phone numbers written in the text ({number, shown, source, status valid / invalid}); never completed or guessed."""
    from engine.radar.extract import find_phones
    return find_phones(text or "", source, region)


def mask_phone(number: str) -> str:
    digits = re.sub(r"\D", "", number or "")
    return ("+" if (number or "").startswith("+") else "") + "*" * max(0, len(digits) - 3) + digits[-3:]


_GH_RESERVED = {"features", "about", "pricing", "login", "join", "sponsors", "topics", "orgs", "settings", "marketplace",
                "explore", "enterprise", "collections", "trending", "apps", "site", "security", "customer-stories"}
_REACH = (
    ("github", re.compile(r"^https?://(?:www\.)?github\.com/([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))/?(?:[?#].*)?$", re.I)),
    ("x", re.compile(r"^https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/([A-Za-z0-9_]{1,15})/?(?:[?#].*)?$", re.I)),
    ("whatsapp", re.compile(r"^https?://(?:wa\.me/\+?|(?:api|web)\.whatsapp\.com/send/?\?phone=\+?)(\d{7,15})", re.I)),
    ("telegram", re.compile(r"^https?://(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,32})/?$", re.I)),
    ("booking", re.compile(r"^https?://(?:www\.)?(?:calendly\.com|cal\.com|topmate\.io|zcal\.co|tidycal\.com)/(\S+)$",
                           re.I)),
    ("instagram", re.compile(r"^https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]{1,30})/?(?:[?#].*)?$", re.I)),
    ("youtube", re.compile(r"^https?://(?:www\.)?youtube\.com/(@[A-Za-z0-9_.\-]{2,60})/?$", re.I)),
)
_URL_IN_TEXT = re.compile(r"https?://[^\s<>\"')\]]{4,300}", re.I)
_X_SKIP = {"intent", "share", "home", "hashtag", "search", "i", "explore", "settings"}


def urls_in_text(text: str) -> list[str]:
    return [u.rstrip(".,;:!?") for u in _URL_IN_TEXT.findall(text or "")]


def reach_links(urls: list[str]) -> list[dict]:
    """The person's other channels among the links they listed: GitHub, X, WhatsApp, Telegram, a booking page
    (Calendly, Topmate…), Instagram, YouTube. [{kind, handle, url}]"""
    out: list[dict] = []
    for raw in urls or []:
        url = (raw or "").strip()
        for kind, pat in _REACH:
            m = pat.match(url)
            if not m:
                continue
            handle = m.group(1)
            if (kind == "github" and handle.lower() in _GH_RESERVED) or (kind == "x" and handle.lower() in _X_SKIP):
                break
            if not any(r["kind"] == kind and r["handle"].lower() == handle.lower() for r in out):
                out.append({"kind": kind, "handle": handle, "url": url[:300]})
            break
    return out


def whatsapp_phones(reach: list[dict], region: str = "IN") -> list[dict]:
    out = []
    for r in reach:
        if r["kind"] == "whatsapp":
            out += phones_in_text("+" + r["handle"], "WhatsApp link", region)
    return out


# ── The company they work at (its LinkedIn page and its own website) ──────────
_COMPANY_URL = re.compile(r"^https?://(?:[a-z]{2,3}\.|www\.)?linkedin\.com/company/([A-Za-z0-9\-_.%]{2,100})/?", re.I)


def company_slug(href: str) -> str:
    m = _COMPANY_URL.match((href or "").strip())
    slug = unquote(m.group(1)) if m else ""
    return slug if re.fullmatch(r"[A-Za-z0-9\-_.À-ɏ]{2,100}", slug or "") and slug not in ("setup", "unavailable") \
        else ""


def company_about_url(slug: str) -> str:
    return f"https://www.linkedin.com/company/{quote(slug, safe='-_.')}/about/"


def external_url(href: str) -> str:
    """A link on a LinkedIn page as the site it points to (LinkedIn wraps some in /redir/redirect?url=…); '' for a
    LinkedIn or social link."""
    p = urlparse(href or "")
    host = (p.hostname or "").lower()
    if host.endswith("linkedin.com") and "/redir/" in p.path:
        href = unquote(dict(x.split("=", 1) for x in p.query.split("&") if "=" in x).get("url", ""))
        p = urlparse(href)
        host = (p.hostname or "").lower()
    if p.scheme not in ("http", "https") or not host:
        return ""
    if any(host == d or host.endswith("." + d) for d in _NOT_OWN_SITE):
        return ""
    return f"{p.scheme}://{p.netloc}/"


def website_from_text(value: str) -> str:
    """'acme.io' / 'https://www.acme.io/about' (the Website line of a company page) → 'https://www.acme.io/'."""
    v = (value or "").strip()
    if not v or " " in v:
        return ""
    if not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    return external_url(v) if re.search(r"\.[a-z]{2,24}(?::\d+)?(?:/|$)", v, re.I) else ""


def company_pages(url: str) -> list[str]:
    p = urlparse(url)
    root = f"{p.scheme}://{p.netloc}"
    return [root + "/", root + "/contact", root + "/contact-us", root + "/careers", root + "/about"]


def company_emails(html: str, page_url: str, person_name: str = "") -> list[tuple[str, str]]:
    """Emails on a company's own site that help reach this person: the company's own addresses (careers@, hr@,
    hello@…) and an address on the company domain that carries the person's name. [(email, kind)]"""
    from engine.research.extractors import ROLE_LOCALPARTS
    host = urlparse(page_url).hostname or ""
    tokens = [t for t in re.split(r"[^a-z]+", (person_name or "").lower()) if len(t) >= 3]
    out: list[tuple[str, str]] = []
    for e in emails_on_page(html, page_url, limit=10):
        local, domain = e.split("@")
        if not _same_site(domain, host):
            continue
        base = re.split(r"[+.\-_]", local)[0]
        if base in ROLE_LOCALPARTS:
            out.append((e, "company address"))
        elif tokens and any(t in local for t in tokens):
            out.append((e, "work"))
    return out


def email_kind(email: str, company_site: str = "", own_sites: list[str] | tuple = ()) -> str:
    """personal (Gmail…), work (their company's domain), company address (careers@ / hr@ on it), own site, or ''."""
    from engine.research.extractors import ROLE_LOCALPARTS
    local, _, domain = (email or "").partition("@")
    if domain in PERSONAL_DOMAINS:
        return "personal"
    chost = urlparse(company_site).hostname or ""
    if chost and _same_site(domain, chost):
        return "company address" if re.split(r"[+.\-_]", local)[0] in ROLE_LOCALPARTS else "work"
    if any(_same_site(domain, urlparse(s).hostname or "") for s in own_sites or ()):
        return "own site"
    return ""


# ── GitHub's public profile (the email a developer chose to make public there) ─
_GH_USER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def github_public(session, user: str, timeout: float = 10) -> dict:
    """{email, blog, twitter} from GitHub's public user API (no key, no login): only what the person made public.
    Fixed address, no redirects, size-capped."""
    if not _GH_USER.match(user or "") or user.lower() in _GH_RESERVED:
        return {}
    try:
        r = session.get(f"https://api.github.com/users/{user}", timeout=timeout, allow_redirects=False, stream=True,
                        headers={"Accept": "application/vnd.github+json"})
    except Exception:
        return {}
    try:
        if r.status_code != 200:
            return {}
        data = json.loads(r.raw.read(200_000, decode_content=True) or b"{}")
    except Exception:
        return {}
    finally:
        r.close()
    if not isinstance(data, dict):
        return {}
    blog = str(data.get("blog") or "").strip()
    if blog and not re.match(r"^https?://", blog, re.I):
        blog = "https://" + blog
    return {"email": clean_email(str(data.get("email") or "")), "blog": blog[:300],
            "twitter": str(data.get("twitter_username") or "")[:15]}


# ── The best way to approach them ────────────────────────────────
def best_way(doc: dict) -> str:
    """One line: the most direct channel the person published, in order: their own email, a company address,
    a LinkedIn message, a booking page, phone / WhatsApp, X, a connection request."""
    emails = [r for r in doc.get("emails") or [] if r.get("valid") and "do-not-contact" not in (r.get("note") or "")]
    own = [r for r in emails if r.get("kind") != "company address"]
    if own:
        return f"Email {own[0]['email']} ({own[0].get('kind') or own[0]['source']})"
    if emails:
        name = doc.get("name") or "them"
        return f"Email {emails[0]['email']} (the company's address) and ask for {name} by name"
    if doc.get("degree") == "1st":
        return "Message them on LinkedIn: you are connected"
    if doc.get("can_message"):
        return "Message them on LinkedIn (their profile shows a Message button)"
    unsure = [r for r in doc.get("emails") or [] if not r.get("valid") and "do-not-contact" not in (r.get("note") or "")]
    reach = {r["kind"]: r for r in doc.get("reach") or []}
    if "booking" in reach:
        return f"Book a slot they offer: {reach['booking']['url']}"
    phones = [p for p in doc.get("phones") or [] if p.get("status") == "valid"]
    if phones:
        return f"Phone / WhatsApp {phones[0]['number']} ({phones[0]['source']}): a short, polite message first"
    if "x" in reach:
        return f"Reply to or DM @{reach['x']['handle']} on X"
    if unsure:
        return f"Email {unsure[0]['email']} (written by them, but its check failed: it may bounce)"
    if doc.get("can_connect") or doc.get("degree") in ("2nd", "3rd", "3rd+"):
        return "Send a LinkedIn connection request with a short note; their email may show once they accept"
    return "Follow them on LinkedIn and comment on their posts first"
