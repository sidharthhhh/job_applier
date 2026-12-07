"""
SMTPHandler.send_email failure reporting: no network, no database (the handler is built without __init__).
"""

import smtplib
from types import SimpleNamespace

from engine.mail.smtp_handler import SMTPHandler


def test_bounce_reason_is_stored_as_text_not_bytes(monkeypatch):
    """smtplib gives the 550 reason as bytes; it is saved as the address's invalid reason, so it must read as text."""

    class Server:
        def sendmail(self, *_args):
            raise smtplib.SMTPResponseException(550, b"5.1.1 The email account that you tried to reach does not exist")

    handler = SMTPHandler.__new__(SMTPHandler)
    handler.registry = SimpleNamespace(already_sent=lambda _email: False, blocked=lambda _email: None)
    handler._sent_this_run, handler._sent_count, handler.email = set(), 0, "me@example.com"
    monkeypatch.setattr(handler, "_build_message", lambda *_a: SimpleNamespace(as_bytes=lambda: b""), raising=False)
    monkeypatch.setattr(handler, "_connect", Server, raising=False)

    res = handler.send_email("hr@acme.dev", "Application", "Hello, I would like to apply.")
    assert res["permanent_failure"] is True
    assert res["error"] == "(550) 5.1.1 The email account that you tried to reach does not exist"
