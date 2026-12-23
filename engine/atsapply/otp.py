"""
engine/atsapply/otp.py — type in a one-time code a site emailed you (sign-in, sign-up or an application check).

    if asks_for_code(page):
        ok = fill_email_code(page, inbox, {"acme.com"}, since=clicked_at, names=("Acme",))

The code is read from your own mailbox (inbox.py: read-only, only mail that arrived after `since`, only from the
site / company). Codes sent by SMS, and anything that is not your email, are left to you. Postal / PIN / referral /
promo code boxes are never treated as an OTP box.
"""

from __future__ import annotations

import re
import time
from datetime import datetime

from engine.core.log import get_logger

log = get_logger("ats_apply")

OTP_ASKED = re.compile(r"\botp\b|one[- ]time (?:password|code|passcode|pin)|(?:verification|security|confirmation|"
                       r"access|login|sign[- ]?in) code|enter (?:the )?(?:\d[- ]digit )?code|"
                       r"code (?:has been |was |we )?sent|sent (?:you )?(?:a|an|the) (?:\d[- ]digit )?code", re.I)
_BY_SMS = re.compile(r"(?:sent|texted) (?:it |a code |an otp |the code )?to (?:your )?(?:mobile|phone|cell|number|\+?\d)"
                     r"|\bsms\b|text message", re.I)
_BY_EMAIL = re.compile(r"e-?mail|inbox", re.I)
CODE_BOXES = ('input[autocomplete="one-time-code"]', 'input[id^="security-input"]', 'input[name*="otp" i]',
              'input[id*="otp" i]', 'input[name*="code" i]', 'input[id*="code" i]', 'input[placeholder*="code" i]',
              'input[placeholder*="otp" i]', 'input[aria-label*="code" i]', 'input[aria-label*="digit" i]')
_NOT_OTP = re.compile(r"postal|zip|pin.?code|country|dial|phone|area|referr|promo|coupon|voucher|discount|source|"
                      r"invite|gift|currency|lang|reason|job|req|post", re.I)
_BOX_JS = """e => { const r = e.getBoundingClientRect(), st = getComputedStyle(e);
    return r.width >= 8 && r.height >= 8 && st.visibility !== 'hidden' && st.opacity !== '0' && !e.disabled &&
        !e.readOnly && !['hidden', 'checkbox', 'radio', 'file', 'submit', 'button', 'password', 'email'].includes(e.type); }"""


def code_boxes(page) -> list:
    """The visible one-time-code boxes on the page, in page order (several when it is one box per character)."""
    seen, out = set(), []
    for sel in CODE_BOXES:
        try:
            for el in page.query_selector_all(sel):
                attrs = " ".join(str(el.get_attribute(a) or "") for a in ("name", "id", "placeholder", "aria-label"))
                if _NOT_OTP.search(attrs) and "otp" not in attrs.lower() and "security-input" not in attrs:
                    continue
                key = el.evaluate("e => { if (!e.dataset.jaOtp) e.dataset.jaOtp = String(Math.random()); return e.dataset.jaOtp; }")
                if key in seen or not el.evaluate(_BOX_JS):
                    continue
                seen.add(key)
                out.append(el)
        except Exception:
            continue
    if len(out) > 1:                      # page order
        try:
            out.sort(key=lambda e: (e.bounding_box() or {}).get("y", 0) * 10000 + (e.bounding_box() or {}).get("x", 0))
        except Exception:
            pass
    return out


def asks_for_code(page, text: str = "") -> str:
    """'email' when the page asks for an emailed one-time code, 'sms' when it was sent to a phone, else ''."""
    try:
        text = text or page.inner_text("body", timeout=3000)[:4000]
    except Exception:
        return ""
    if not OTP_ASKED.search(text) or not code_boxes(page):
        return ""
    return "sms" if _BY_SMS.search(text) and not _BY_EMAIL.search(text) else "email"


def fill_code(page, code: str, boxes: list | None = None) -> bool:
    """Type the code: one character per box when the page splits it, else into the first box."""
    boxes = boxes if boxes is not None else code_boxes(page)
    if not boxes or not code:
        return False
    try:
        if len(boxes) >= len(code) and all((b.get_attribute("maxlength") or "") in ("1", "") for b in boxes[:len(code)]) \
                and len(boxes) > 1:
            for box, ch in zip(boxes, code, strict=False):
                box.click(timeout=3000)
                box.fill("")
                box.type(ch, delay=40)
        else:
            boxes[0].click(timeout=3000)
            boxes[0].fill("")
            boxes[0].type(code, delay=40)
        return True
    except Exception:
        return False


def fill_email_code(page, inbox, domains: set[str], since: datetime, names: tuple[str, ...] = (),
                    timeout: int = 180) -> bool:
    """Wait for the emailed one-time code and type it in. False when there is no mailbox, no code came, or no box."""
    if inbox is None:
        return False
    log.info("[ATS Apply]     ✉️  The site sent a one-time code: reading it from your mailbox…")
    found = inbox.wait_for(domains, since, names=names, timeout=timeout, want="code")
    if not found or not found.get("code"):
        log.info("[ATS Apply]     ✉️  No code arrived in time")
        return False
    if not fill_code(page, str(found["code"])):
        return False
    log.info("[ATS Apply]     ✉️  One-time code from your email entered")
    time.sleep(1)
    return True
