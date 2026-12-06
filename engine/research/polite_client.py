"""
engine/research/polite_client.py  (not http.py: that name hides the standard library's http)
Polite HTTP client: retries with backoff, robots.txt compliance, per-host rate limiting,
size limits. Thread-safe (one instance shared by all worker threads).
"""

from __future__ import annotations

import re
import threading
import time
from urllib import robotparser
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

MAX_BYTES = 2_000_000  # never download more than ~2 MB per page


class PoliteClient:
    def __init__(self, user_agent: str, timeout: int = 15, delay: float = 1.0):
        self.user_agent = user_agent
        self.timeout = timeout
        self.delay = delay
        self._local = threading.local()
        self._robots: dict[str, robotparser.RobotFileParser | None] = {}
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
            known = root in self._robots
            rp = self._robots.get(root)
        if not known:
            rp = robotparser.RobotFileParser()
            try:
                r = self.session.get(root + "/robots.txt", timeout=self.timeout)
                if r.status_code >= 400:
                    rp = None  # no robots.txt → allowed
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            with self._lock:
                self._robots[root] = rp
        return True if rp is None else rp.can_fetch(self.user_agent, url)

    def _throttle(self, host: str) -> None:
        with self._lock:
            wait = self._last_hit.get(host, 0) + self.delay - time.monotonic()
            self._last_hit[host] = max(time.monotonic(), self._last_hit.get(host, 0) + self.delay)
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
            if r.status_code != 200 or "html" not in ctype:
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
            if r.status_code != 200 or not any(t in ctype for t in ("xml", "rss", "atom")):
                r.close()
                return None
            body = r.raw.read(max_bytes, decode_content=True)
            r.close()
            text = body.decode("utf-8", errors="replace")
            return text if re.search(r"<(rss|feed|rdf:RDF)\b", text[:2000], re.I) else None
        except (requests.RequestException, OSError):
            return None

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None):
        """Fetch JSON from a public API (APIs are meant for programmatic access)."""
        self._throttle(urlparse(url).netloc)
        try:
            r = self.session.get(url, params=params, headers=headers, timeout=self.timeout + 15)
            if r.status_code != 200:
                return None
            return r.json()
        except (requests.RequestException, ValueError):
            return None
