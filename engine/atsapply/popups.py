"""
engine/atsapply/popups.py — keep ads and pop-ups out of the way on career sites.

    block_ads(context)              # once per browser: requests to ad networks are dropped
    tidy(page)                      # each step: ad tabs closed, cookie banners / newsletter / offer pop-ups dismissed

A pop-up is dismissed only when it is plainly not part of applying: no file, password or sign-in box, no
application / job / verification / security-check words, and at most one text box (a newsletter's email).
Cookie banners get "Reject all" / "Only necessary" when offered, else "Accept". Captchas and "confirm you're
human" checks are never touched.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from engine.core.log import get_logger

log = get_logger("ats_apply")

AD_HOSTS = re.compile(
    r"(?:^|\.)(?:doubleclick\.net|googlesyndication\.com|googleadservices\.com|adservice\.google\.[a-z.]+|"
    r"amazon-adsystem\.com|taboola\.com|outbrain\.com|criteo\.(?:com|net)|adnxs\.com|pubmatic\.com|"
    r"rubiconproject\.com|openx\.net|popads\.net|popcash\.net|propellerads\.com|adsterra\.com|exoclick\.com|"
    r"mgid\.com|revcontent\.com|media\.net|zedo\.com|onclickads\.net|adcash\.com|hilltopads\.net|"
    r"juicyads\.com|trafficjunky\.net|adform\.net|smartadserver\.com|yieldmo\.com|33across\.com|"
    r"moatads\.com|sharethrough\.com|teads\.tv|inmobi\.com|vdo\.ai|izooto\.com|pushengage\.com|onesignal\.com)$",
    re.I)
_AD_URL = re.compile(r"^https?://([^/:]+)", re.I)

# Returns how many pop-ups it dismissed. Runs in the page; never clicks inside a form that asks for an application,
# a sign-in or a check.
_TIDY_JS = r"""() => {
  const KEEP = new RegExp(['application', 'apply (?:now|for|manually)', 'submit', 'resume', '\\bcv\\b', 'upload',
    'sign ?in', 'log ?in', 'password', 'verif', 'security', 'captcha', 'human', 'robot', '\\botp\\b', 'one.time'].join('|'), 'i');
  const POPUP = new RegExp(['cookie', 'consent', 'newsletter', 'subscribe', 'job alert', 'talent (?:community|network)',
    'notification', 'offer', 'discount', '% off', 'coupon', 'download (?:our|the) app', 'get the app', 'advert',
    'sponsored', 'promo', 'webinar', 'limited time', 'deal'].join('|'), 'i');
  const COOKIE = /cookie|consent|gdpr|privacy preferences/i;
  const visible = e => { const r = e.getBoundingClientRect(), st = getComputedStyle(e);
    return r.width > 40 && r.height > 20 && st.visibility !== 'hidden' && st.display !== 'none' && +st.opacity !== 0; };
  const label = e => (e.innerText || e.value || e.getAttribute('aria-label') || e.title || '').trim();
  const BTN = 'button, [role="button"], a, input[type="button"], .close, [class*="close" i], [aria-label]';
  const buttons = root => [...root.querySelectorAll(BTN)]
    .filter(b => { const r = b.getBoundingClientRect(); return r.width > 4 && r.height > 4; });
  const pick = (root, patterns) => {
    for (const p of patterns) {
      const b = buttons(root).find(x => p.test(label(x)) && label(x).length < 40);
      if (b) return b;
    }
    return null;
  };
  const SEL = ['[role="dialog"]', '[role="alertdialog"]', '[aria-modal="true"]', 'dialog[open]', '[id*="cookie" i]',
    '[class*="cookie" i]', '[id*="consent" i]', '[class*="consent" i]', '[class*="popup" i]', '[class*="modal" i]',
    '[id*="popup" i]', '[class*="newsletter" i]', '[id*="onetrust" i]'].join(', ');
  const candidates = new Set(document.querySelectorAll(SEL));
  for (const e of document.body.querySelectorAll('div, section, aside')) {     // fixed overlays on top of the page
    const st = getComputedStyle(e);
    if ((st.position === 'fixed' || st.position === 'sticky') && +st.zIndex >= 100 && visible(e)) candidates.add(e);
  }
  const SKIP = 'iframe[src*="captcha"], iframe[src*="challenges.cloudflare"], input[type="file"], input[type="password"]';
  const FIELDS = 'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]), textarea, select';
  let n = 0;
  for (const box of candidates) {
    if (!box.isConnected || !visible(box) || box.querySelector(SKIP)) continue;
    const text = (box.innerText || '').slice(0, 1500);
    const inputs = box.querySelectorAll(FIELDS).length;
    const cookie = COOKIE.test(text) || /cookie|consent|onetrust/i.test(box.id + ' ' + box.className);
    if (!cookie && (inputs > 1 || KEEP.test(text) || !POPUP.test(text))) continue;
    if (cookie && inputs > 2) continue;
    const btn = cookie
      ? pick(box, [/^(?:reject all|reject|decline|only necessary|necessary only|essential only|use necessary)/i,
                   /^(?:accept all|accept|allow all|i agree|agree|got it|ok|okay)\b/i, /^(?:close|×|✕|x)$/i])
      : pick(box, [/^(?:×|✕|✖|x|close|no,? thanks|no thank you|not now|maybe later|skip|dismiss|later)$/i]);
    const closeIcon = btn || [...box.querySelectorAll('[aria-label*="close" i], [aria-label*="dismiss" i], [class*="close" i]')]
      .find(b => { const r = b.getBoundingClientRect(); return r.width > 4 && r.height > 4; });
    if (closeIcon) { closeIcon.click(); n++; }
  }
  return n;
}"""


def is_ad_url(url: str) -> bool:
    m = _AD_URL.match(url or "")
    return bool(m and AD_HOSTS.search(m.group(1)))


def block_ads(context) -> None:
    """Drop requests to ad networks for the whole browser (fewer pop-ups and ad tabs; pages load faster)."""
    try:
        context.route(lambda url: is_ad_url(url), lambda route: route.abort())
    except Exception as err:
        log.debug(f"ad blocking not set up: {err}")


def close_ad_tabs(context, keep) -> int:
    """Close tabs an ad opened (on an ad network, or a blank pop-up), never `keep` or the first tab."""
    closed = 0
    pages = list(getattr(context, "pages", []) or [])
    for p in pages[1:]:
        if p is keep or p.is_closed():
            continue
        url = p.url or ""
        if is_ad_url(url) or (url in ("about:blank", "") and p.opener() is not None):
            try:
                p.close()
                closed += 1
            except Exception:
                pass
    return closed


def tidy(page) -> int:
    """Close ad tabs and dismiss pop-ups on `page`. Returns how many were closed."""
    n = close_ad_tabs(page.context, page)
    try:
        n += int(page.evaluate(_TIDY_JS) or 0)
    except Exception:
        pass
    if n:
        log.info(f"[ATS Apply]     🧹 Closed {n} ad / pop-up(s)")
    return n


def new_tab_is_ad(tab) -> bool:
    """A tab a click opened that is an ad, not the next page of the application."""
    try:
        host = urlparse(tab.url or "").netloc
    except Exception:
        return False
    return bool(host and AD_HOSTS.search(host))
