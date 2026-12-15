"""
personal/x/scraper/commenter.py
Post one approved reply on X, like a person: open the post, click Reply, type the text at a human pace, send. Then check
that the reply shows up. The bot never likes, follows, reposts or sends messages.

  - Every selector is in COMMENT_SELECTORS: X changes its page markup often.
  - A captcha / check / locked-account page, or a notice that replies are limited, raises XReplyLimited (an
    XBlockedError). The caller stops at once and switches replies back to review.
  - A reply that was sent but can't be seen afterwards is reported as failed with "check it on X", and never
    retried on its own, so it is never posted twice.
"""

from __future__ import annotations

import random
import re
import time

from playwright.sync_api import Page

from engine.browser.chrome import resilient_goto, show_status
from engine.core.log import get_logger
from personal.x.scraper.session_manager import XBlockedError, ensure_not_blocked

log = get_logger(__name__)
TAG = "[X]"

# The old page code (data-testid) and X's new one (Dec 2026: the post page shows the reply box inline)
COMMENT_SELECTORS = {
    "post": 'article[data-testid="tweet"], [role="article"][data-href*="/status/"]',
    "reply_button": '[data-testid="reply"]',
    "textbox": '[data-testid="tweetTextarea_0"], textarea[placeholder="Post your reply"], '
               'textarea[aria-label="Post your reply"]',
    "send": '[data-testid="tweetButton"], [data-testid="tweetButtonInline"]',
    "send_label": "Reply",                       # the new page code: the button named exactly "Reply"
    "toast": '[data-testid="toast"]',
    "text": '[data-testid="tweetText"], div[dir="auto"][lang]',
    "user_name": '[data-testid="User-Name"]',
}
# Notices that mean "stop replying now" (read from the reply box, a toast or the page, never from a post's text)
_LIMITED = re.compile(
    r"over the daily limit|you are over the|this request looks like it might be automated|"
    r"to protect our users from spam|your account is temporarily (?:limited|restricted)|"
    r"you can'?t reply|can'?t reply to this|replies are limited|limited who can reply|"
    r"something went wrong\.?\s*try (?:again|reloading)",
    re.IGNORECASE)


class XReplyLimited(XBlockedError):
    """X limited replies or showed a check: stop, and go back to review mode."""


def _pause(low: float, high: float) -> None:
    if high > 0:
        time.sleep(random.uniform(low, max(low, high)))


def _notices(page: Page) -> str:
    """Text of the toasts and dialogs on the page (where X shows its limits), not of the posts."""
    out = []
    for sel in (COMMENT_SELECTORS["toast"], '[role="alertdialog"]', '[role="alert"]', '[data-testid="sheetDialog"]'):
        try:
            loc = page.locator(sel)
            for i in range(min(loc.count(), 3)):
                out.append(loc.nth(i).inner_text(timeout=500))
        except Exception:
            continue
    return "\n".join(out)


def _check(page: Page) -> None:
    ensure_not_blocked(page)
    m = _LIMITED.search(_notices(page))
    if m:
        raise XReplyLimited(f"X says \"{m.group(0)}\". Replies stopped and switched back to review.")


def _type_like_a_person(page: Page, text: str) -> None:
    for word in re.split(r"(\s+)", text):
        if word:
            page.keyboard.type(word, delay=random.randint(45, 140))
        if word.strip() and random.random() < 0.08:
            _pause(0.4, 1.4)                         # a short think now and then


def _find_reply(page: Page, own_handle: str, text: str) -> str:
    """The link of your reply on the open page ('' = not seen)."""
    handle = own_handle.lstrip("@").lower()
    start = re.sub(r"\s+", " ", text).strip()[:40].lower()
    try:
        cards = page.evaluate("""(sel) => Array.from(document.querySelectorAll(sel.post)).map((a) => {
            const t = a.querySelector('time'); const l = t ? t.closest('a') : null;
            const ids = (a.getAttribute('aria-labelledby') || '').split(/\\s+/);
            const tid = ids.find((i) => i.endsWith('-text'));
            const x = (tid && document.getElementById(tid)) || a.querySelector(sel.text);
            return {href: l ? l.getAttribute('href') : (a.getAttribute('data-href') || ''), text: x ? x.innerText : ''};
        })""", COMMENT_SELECTORS)
    except Exception:
        return ""
    for c in cards:
        href = c.get("href") or ""
        m = re.match(r"^/([A-Za-z0-9_]{1,15})/status/(\d+)", href)
        if not m or (handle and m.group(1).lower() != handle):
            continue
        if start and start in re.sub(r"\s+", " ", c.get("text") or "").lower():
            return f"https://x.com{m.group(0)}"
    return ""


def post_reply(page: Page, post_url: str, text: str, own_handle: str = "", delay: tuple[float, float] = (3.0, 8.0),
               confirm_s: float = 20.0) -> dict:
    """
    {'status': 'posted', 'comment_url'} or {'status': 'failed', 'error'}. Raises XReplyLimited / XBlockedError when
    X limits replies or shows a check (the caller stops).
    """
    if not resilient_goto(page, post_url, timeout_ms=45000, tag=TAG):
        return {"status": "failed", "error": "the post did not load"}
    show_status(page, "X Engage ✍️ replying to this post with the reply you approved")
    _pause(*delay)
    _check(page)
    post_id = post_url.rstrip("/").rsplit("/", 1)[-1]
    article = page.locator(f'article[data-testid="tweet"]:has(a[href$="/status/{post_id}"]), '
                           f'[role="article"][data-href$="/status/{post_id}"]').first
    for _ in range(20):                              # the new page code builds the post a moment after loading
        if article.count():
            break
        time.sleep(0.5)
    if not article.count():
        return {"status": "failed", "error": "the post is not on its page (deleted, hidden or protected)"}
    box = page.locator(COMMENT_SELECTORS["textbox"]).first
    if not box.count():                              # the old page code: the box opens from the post's Reply button
        button = article.locator(COMMENT_SELECTORS["reply_button"]).first
        if not button.count() or button.is_disabled():
            return {"status": "failed", "error": "this post doesn't take replies from you"}
        button.click()
    try:
        box.wait_for(state="visible", timeout=10000)
    except Exception:
        _check(page)
        return {"status": "failed", "error": "the reply box did not open"}
    box.click()
    _pause(0.6, 1.6)
    show_status(page, "X Engage ⌨️ typing your approved reply")
    _type_like_a_person(page, text)
    _pause(1.0, 2.5)
    _check(page)
    send = page.locator(COMMENT_SELECTORS["send"]).first
    if not send.count():
        send = page.get_by_role("button", name=COMMENT_SELECTORS["send_label"], exact=True).last
    if not send.count() or send.is_disabled():
        return {"status": "failed", "error": "X did not let the reply be sent (the Reply button stayed off)"}
    show_status(page, "X Engage 📨 sending, then checking the reply shows up")
    send.click()

    deadline = time.monotonic() + confirm_s
    url = ""
    while time.monotonic() < deadline:
        time.sleep(1.0)
        _check(page)
        try:
            link = page.locator(f'{COMMENT_SELECTORS["toast"]} a[href*="/status/"]').first
            if link.count():
                href = link.get_attribute("href") or ""
                url = href if href.startswith("http") else f"https://x.com{href}"
                break
        except Exception:
            pass
        boxes = page.locator(COMMENT_SELECTORS["textbox"])
        if not boxes.count():
            break                                   # the reply box closed: sent
        try:
            if boxes.first.evaluate("(e) => e.tagName === 'TEXTAREA' && !e.value"):
                break                               # the inline box emptied itself: sent
        except Exception:
            pass
    if not url:
        _pause(1.5, 3.0)
        url = _find_reply(page, own_handle, text)          # X usually shows the new reply under the post at once
    if not url:
        _pause(2.0, 4.0)
        resilient_goto(page, post_url, timeout_ms=45000, tag=TAG)
        _pause(2.0, 4.0)
        _check(page)
        url = _find_reply(page, own_handle, text)
    if url:
        return {"status": "posted", "comment_url": url}
    return {"status": "failed", "error": "sent, but the reply could not be seen afterwards: check the post on X "
                                         "(it is not posted again on its own)"}
