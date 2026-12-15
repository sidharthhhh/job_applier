"""
engine/research/polite_client.py  (not http.py: that name hides the standard library's http)
Polite HTTP client: retries with backoff, robots.txt compliance, per-host rate limiting,
size limits. Thread-safe (one instance shared by all worker threads).

robots.txt (RFC 9309): a missing file (404/410) allows everything; a server error or an unreachable site means
"disallow everything"; 401/403/429 (usually an anti-bot wall) also means stop. Crawl-delay is honoured (max 60 s).
A site that answers a page with 401/403/429 is left alone for the rest of the run: blocks are never worked around.
"""

from __future__ import annotations

import re
import threading
import time
from urllib import robotparser
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

MAX_BYTES = 2_000_000  # never download more than ~2 MB per page
ROBOTS_MAX_BYTES = 512_000  # RFC 9309: parse at least 500 KiB
MAX_CRAWL_DELAY = 60.0
BLOCKED_STATUSES = (401, 403, 429)
# Hosts that ask for a slower pace than the default (seconds between requests)
HOST_DELAYS = {"apply.workable.com": 5.0, "api.gdeltproject.org": 5.0}


class PoliteClient:
    def __init__(self, user_agent: str, timeout: int = 15, delay: float = 1.0):
        self.user_agent = user_agent
        self.timeout = timeout
        self.delay = delay
        self._local = threading.local()
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}
        self._crawl_delay: dict[str, float] = {}
        self.blocked: set[str] = set()          # hosts that refused us this run (never retried)
        self._last_hit: dict[str, float] = {}
        self._lock = threading.Lock()

    # One requests.Session per thread (Session is not guaranteed thread-safe)
    @property
    def session(self) -> requests.Session:
        s = getattr(self._local, "session", None)
        if s is None:
            s = requests.Session()
            retry = Retry(total=3, backoff_factor=1.0, status_forcelist=(429, 500, 502, 503, 504),
                          allowed_methods=("GET", "HEAD"), respect_retry_after_header=True)
            adapter = HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=10)
            s.mount("http://", adapter)
            s.mount("https://", adapter)
            s.headers.update({"User-Agent": self.user_agent, "Accept-Language": "en-US,en;q=0.9"})
            self._local.session = s
        return s

    # ── robots.txt ──────────────────────────────────────────
    def allowed(self, url: str) -> bool:
        parts = urlparse(url)
        root = f"{parts.scheme}://{parts.netloc}"
        with self._lock:
            if parts.netloc in self.blocked:
                return False
            known = root in self._robots
            rp = self._robots.get(root)
        if not known:
            rp = self._read_robots(root, parts.netloc)
            with self._lock:
                self._robots[root] = rp
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    def _read_robots(self, root: str, host: str) -> robotparser.RobotFileParser | None:
        """The site's rules; None = no robots.txt (everything allowed)."""
        deny = robotparser.RobotFileParser()
        deny.parse(["User-agent: *", "Disallow: /"])
        try:
            r = self.session.get(root + "/robots.txt", timeout=self.timeout)
        except requests.RequestException:
            return deny                               # unreachable: assume complete disallow (RFC 9309)
        if r.status_code in BLOCKED_STATUSES or r.status_code >= 500:
            return deny                               # server error or an anti-bot wall: stay away
        if r.status_code >= 400:
            return None                               # no robots.txt: allowed
        rp = robotparser.RobotFileParser()
        rp.parse(r.text[:ROBOTS_MAX_BYTES].splitlines())
        delay = rp.crawl_delay(self.user_agent) or rp.crawl_delay("*")
        if delay:
            with self._lock:
                self._crawl_delay[host] = min(float(delay), MAX_CRAWL_DELAY)
        return rp

    def _refused(self, host: str, status: int) -> bool:
        """A 401/403/429 on a page: leave the whole site alone for the rest of the run."""
        if status in BLOCKED_STATUSES:
            with self._lock:
                self.blocked.add(host)
            return True
        return False

    def _throttle(self, host: str) -> None:
        with self._lock:
            delay = max(self.delay, HOST_DELAYS.get(host, 0.0), self._crawl_delay.get(host, 0.0))
            wait = self._last_hit.get(host, 0) + delay - time.monotonic()
            self._last_hit[host] = max(time.monotonic(), self._last_hit.get(host, 0) + delay)
        if wait > 0:
            time.sleep(wait)

    # ── fetching ────────────────────────────────────────────
    def get_page(self, url: str) -> tuple[str, str] | None:
        """Fetch an HTML page from a company site (robots.txt-checked). Returns (final_url, html) or None."""
        if not self.allowed(url):
            return None
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.get(url, timeout=self.timeout, stream=True, allow_redirects=True)
            ctype = r.headers.get("content-type", "")
            if self._refused(urlparse(url).netloc, r.status_code) or r.status_code != 200 or "html" not in ctype:
                r.close()
                return None
            body = r.raw.read(MAX_BYTES, decode_content=True)
            r.close()
            # requests assumes ISO-8859-1 when no charset is sent; nearly all modern sites are UTF-8
            try:
                text = body.decode("utf-8")
            except UnicodeDecodeError:
                text = body.decode(r.encoding or "latin-1", errors="replace")
            return r.url, text
        except requests.exceptions.RetryError as err:   # still failing after the retries
            if "429" in str(err):                       # rate-limited: leave the site alone for the run
                with self._lock:
                    self.blocked.add(urlparse(url).netloc)
            return None
        except (requests.RequestException, OSError):
            return None

    def get_feed(self, url: str, max_bytes: int = 1_000_000) -> str | None:
        """Fetch an RSS/Atom feed from a company site (robots.txt-checked, size-capped). Returns XML text or None."""
        if not self.allowed(url):
            return None
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.get(url, timeout=self.timeout, stream=True, allow_redirects=True)
            ctype = r.headers.get("content-type", "").lower()
            if self._refused(urlparse(url).netloc, r.status_code) or r.status_code != 200 or \
                    not any(t in ctype for t in ("xml", "rss", "atom")):
                r.close()
                return None
            body = r.raw.read(max_bytes, decode_content=True)
            r.close()
            text = body.decode("utf-8", errors="replace")
            return text if re.search(r"<(rss|feed|rdf:RDF)\b", text[:2000], re.I) else None
        except (requests.RequestException, OSError):
            return None

    def get_text(self, url: str, max_bytes: int = 64_000) -> str | None:
        """Fetch a small plain-text file such as /.well-known/security.txt (robots.txt-checked, size-capped)."""
        if not self.allowed(url):
            return None
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.get(url, timeout=self.timeout, stream=True, allow_redirects=True)
            if self._refused(urlparse(url).netloc, r.status_code) or r.status_code != 200 or \
                    "text/plain" not in r.headers.get("content-type", "").lower():
                r.close()
                return None
            body = r.raw.read(max_bytes, decode_content=True)
            r.close()
            return body.decode("utf-8", errors="replace")
        except (requests.RequestException, OSError):
            return None

    def get_xml(self, url: str, params: dict | None = None, max_bytes: int = 3_000_000) -> str | None:
        """Fetch an XML job feed from a public API (like get_json: meant for programmatic access). Size-capped."""
        if urlparse(url).netloc in self.blocked:
            return None
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.get(url, params=params, timeout=self.timeout + 15, stream=True, allow_redirects=True)
            ctype = r.headers.get("content-type", "").lower()
            if self._refused(urlparse(url).netloc, r.status_code) or r.status_code != 200 or "xml" not in ctype:
                r.close()
                return None
            body = r.raw.read(max_bytes, decode_content=True)
            r.close()
            return body.decode("utf-8", errors="replace")
        except (requests.RequestException, OSError):
            return None

    def redirect_target(self, url: str) -> str | None:
        """
        Where a short link points (its Location header), without following it or reading a page.
        robots.txt-checked like every other request; None when not allowed, refused or not a redirect.
        """
        if not self.allowed(url):
            return None
        host = urlparse(url).netloc
        self._throttle(host)
        for method in ("HEAD", "GET"):          # some shorteners answer HEAD with 405 / 200
            try:
                r = self.session.request(method, url, timeout=self.timeout, allow_redirects=False, stream=True)
                r.close()
            except (requests.RequestException, OSError):
                return None
            if self._refused(host, r.status_code):
                return None
            location = r.headers.get("location")
            if 300 <= r.status_code < 400 and location:
                return urljoin(url, location)
        return None

    def status_of(self, url: str) -> int | None:
        """
        The HTTP status a page answers with (redirects followed, body not read), 0 when the site does not answer
        at all (domain not found, connection refused), None when robots.txt does not allow it or we were refused.
        """
        if not self.allowed(url):
            return None
        host = urlparse(url).netloc
        self._throttle(host)
        for method in ("HEAD", "GET"):          # some sites answer HEAD with 405 / 403
            try:
                r = self.session.request(method, url, timeout=self.timeout, allow_redirects=True, stream=True)
                r.close()
            except requests.exceptions.RetryError:
                return None
            except requests.exceptions.ConnectionError:
                return 0
            except (requests.RequestException, OSError):
                return None
            if method == "HEAD" and r.status_code in (403, 405, 501):
                continue
            if self._refused(host, r.status_code):
                return None
            return r.status_code
        return None

    def post_json(self, url: str, payload: dict, headers: dict | None = None):
        """POST JSON to a public API (web-search providers). Not retried: a POST may cost a paid credit."""
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.post(url, json=payload, headers=headers, timeout=self.timeout + 15)
            if r.status_code != 200:
                return None
            return r.json()
        except (requests.RequestException, ValueError):
            return None

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None,
                 timeout: float | None = None, retry: bool = True):
        """Fetch JSON from a public API (APIs are meant for programmatic access).
        retry=False: one attempt only, for slow APIs where a timed-out retry would only double the wait."""
        if urlparse(url).netloc in self.blocked:
            return None
        self._throttle(urlparse(url).netloc)
        try:
            if retry:
                r = self.session.get(url, params=params, headers=headers, timeout=timeout or self.timeout + 15)
            else:
                r = requests.get(url, params=params, headers={"User-Agent": self.user_agent, **(headers or {})},
                                 timeout=timeout or self.timeout + 15)
            if self._refused(urlparse(url).netloc, r.status_code) or r.status_code != 200:
                return None
            return r.json()
        except (requests.RequestException, ValueError):
            return None
