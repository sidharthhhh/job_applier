"""
tests/test_linkedin_post_leads.py
Unit and end-to-end tests for LinkedIn default-search lead extraction:
job title, poster, experience, location, phones, filtered apply links,
MongoDB persistence, CSV export, and full pipeline ordering.
"""

from __future__ import annotations

import csv
import logging

import engine.core.paths as paths
import personal.linkedin.main as li_main
from engine.core.config import Config
from engine.linkedin.post_leads import (
    build_post_lead,
    export_leads_csv,
    extract_experience_text,
    extract_job_title,
    extract_location,
    extract_phones,
    leads_csv_path,
    log_post_leads,
)


def test_extract_phones_filters_years_urls_and_deduplicates():
    text = (
        "Batch 2024-2026 hiring! Salary 12-18 LPA.\n"
        "Apply at https://www.linkedin.com/jobs/view/4123456789/\n"
        "Call +91 98765 43210 or WhatsApp 9876543210.\n"
        "US line: +1 (415) 555-0199. Fake: 0000000000."
    )
    phones = extract_phones(text)
    assert len(phones) == 2
    assert "98765" in phones[0]
    assert "415" in phones[1]


def test_extract_job_title_experience_and_location():
    text = (
        "Role: Platform Engineer\n"
        "Experience: 3 years of exp\n"
        "Location: Bengaluru (Hybrid)\n"
        "Call +91 98765 43210\n"
        "Apply at https://boards.greenhouse.io/acme/jobs/12345"
    )
    assert extract_job_title(text) == "Platform Engineer"
    assert extract_experience_text(text) == "3 yrs"
    assert "Bengaluru" in extract_location(text)


def test_build_post_lead_filters_social_links_and_extracts_metadata():
    post = {
        "poster_name": "Alex Rivera",
        "poster_profile_url": "https://www.linkedin.com/in/alex-rivera-test/",
        "company": "Acme Cloud",
        "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:999/",
        "search_query": "#devops #hiring",
        "post_text": (
            "We are hiring a DevOps Engineer for our team!\n"
            "Exp: 2-4 years | Remote (India)\n"
            "Send CV to talent@example.com or call +91-98111-22334.\n"
            "Apply here: https://boards.greenhouse.io/acme/jobs/42?utm_source=li\n"
            "Follow us on Instagram: https://instagram.com/acmecloud"
        ),
    }
    lead = build_post_lead(post)
    assert "DevOps Engineer" in lead["job_title"]
    assert lead["poster_name"] == "Alex Rivera"
    assert lead["company"] == "Acme Cloud"
    assert lead["experience_required"] == "2-4 yrs"
    assert "Remote" in lead["location"]
    assert lead["emails"] == ["talent@example.com"]
    assert len(lead["phones"]) == 1
    assert lead["job_links"] == ["https://boards.greenhouse.io/acme/jobs/42"]
    assert lead["link_kinds"] == ["ats (greenhouse)"]


def test_export_leads_csv_deduplicates_and_merges(tmp_path):
    csv_file = tmp_path / "exports" / "linkedin_leads.csv"
    lead1 = build_post_lead({
        "poster_name": "Alex Rivera",
        "company": "Acme",
        "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:1/",
        "post_text": "Role: SRE\nEmail: jobs@example.com\nApply: https://forms.gle/abc123",
    })
    lead2 = build_post_lead({
        "poster_name": "Sam Lee",
        "company": "Beta",
        "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:2/",
        "post_text": "Role: Cloud Engineer\nCall: +91 9876543210",
    })

    export_leads_csv([lead1], csv_file)
    export_leads_csv([lead1, lead2], csv_file)

    with open(csv_file, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 2
    assert rows[0]["job_title"] == "SRE"
    assert rows[0]["job_links"] == "https://forms.gle/abc123"
    assert rows[1]["phones"] == "+91 9876543210"


def test_end_to_end_default_pipeline_logs_saves_db_and_csv_before_emailing(monkeypatch, tmp_path, caplog):
    """End-to-end test of default LinkedIn pipeline: scrape -> leads (log+DB+CSV) -> draft -> send."""
    monkeypatch.setattr(paths, "BASE_DIR", str(tmp_path))
    monkeypatch.setattr(Config, "PROFILE_NAME", "test_profile")
    monkeypatch.setattr(Config, "SCRAPE_MODE", True)
    monkeypatch.setattr(Config, "DRY_RUN", False)
    monkeypatch.setattr(Config, "KUBERNETES_MODE", False)
    monkeypatch.setattr(Config, "TARGET_ROLE_KEYWORDS", ["devops", "sre"])
    monkeypatch.setattr(Config, "EXCLUDE_TITLE_KEYWORDS", ["director"])
    monkeypatch.setattr(Config, "MAX_TARGET_EXPERIENCE", 3.0)
    monkeypatch.setattr(Config, "MAX_EMAILS_PER_DAY", 10)
    monkeypatch.setattr(Config, "SKIP_PERSONAL_EMAILS", False)
    monkeypatch.setattr(Config, "LINKEDIN_HASHTAGS", ["#devops #hiring"])
    monkeypatch.setattr(Config, "LINKEDIN_QUERY_COOLDOWN_HOURS", 0)
    monkeypatch.setattr(Config, "LINKEDIN_INCREMENTAL", False)
    monkeypatch.setattr(Config, "validate", classmethod(lambda cls, **kw: None))
    monkeypatch.setattr(Config, "display", classmethod(lambda cls, **kw: None))

    order: list[str] = []

    class FakeDB:
        def __init__(self):
            self.saved_posts: list[dict] = []
            self.saved_leads: list[dict] = []
            self.saved_emails: list[dict] = []
            self.sent_logs: list[dict] = []

        def save_post(self, post):
            self.saved_posts.append(dict(post))
            return True

        def save_job_lead(self, lead):
            self.saved_leads.append(dict(lead))
            return True

        def save_email(self, rec, waiting=False):
            self.saved_emails.append(dict(rec))
            return True

        def done_waiting(self, emails):
            pass

        def recently_searched(self, hours):
            return set()

        def query_key(self, q):
            return q.lower()

        def mark_query_done(self, q, count):
            pass

        def get_pending_emails(self, only_emails=None, waiting=False):
            return list(self.saved_emails)

        def get_sent_count_today(self):
            return 0

        def mark_email_invalid(self, email, reason):
            pass

        def log_sent_email(self, email, subject, body, post_url, company="", message_id=""):
            self.sent_logs.append({"email": email, "subject": subject, "post_url": post_url, "company": company})

        def update_email_status(self, email, status):
            pass

        def get_stats(self):
            return {
                "total_posts_scraped": len(self.saved_posts),
                "total_emails_extracted": len(self.saved_emails),
                "total_job_leads": len(self.saved_leads),
                "total_sent": len(self.sent_logs),
                "sent_today": len(self.sent_logs),
                "replied": 0,
                "bounced": 0,
                "reply_rate": "0%",
            }

        def close(self):
            pass

    fake_db = FakeDB()
    monkeypatch.setattr(li_main, "MongoHandler", lambda: fake_db)
    monkeypatch.setattr(li_main, "check_llm_status", lambda: {"running": True, "provider": "gemini",
                                                               "configured_model": "fake", "model_available": True})

    class FakeBrowser:
        def close(self):
            pass

    class FakePlaywright:
        def stop(self):
            pass

    monkeypatch.setattr(li_main, "get_authenticated_browser",
                        lambda: (FakePlaywright(), FakeBrowser(), None, object()))

    sample_posts = [{
        "poster_name": "Jordan Blake",
        "poster_profile_url": "https://www.linkedin.com/in/jordan-blake-test/",
        "company": "CloudNine",
        "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:777/",
        "search_query": "#devops #hiring",
        "post_text": (
            "Role: DevOps Engineer\n"
            "Experience: 1-3 years | Location: Remote\n"
            "Email: hiring@example.com | Phone: +91 9876543210\n"
            "Apply: https://jobs.lever.co/cloudnine/11111111-2222-3333-4444-555555555555"
        ),
    }]

    def fake_scraper(page, on_batch=None, **kwargs):
        order.append("scrape")
        if on_batch:
            on_batch(sample_posts)
        return sample_posts

    monkeypatch.setattr(li_main, "run_scraper", fake_scraper)
    monkeypatch.setattr(li_main, "log_post_leads", lambda leads, csv_path=None: (
        order.append("log_leads"),
        log_post_leads(leads, csv_path=csv_path),
    ))
    monkeypatch.setattr(li_main, "verify_email", lambda em: (True, "ok"))

    def fake_gen(post_text, company):
        order.append("draft_email")
        return "Application: DevOps Engineer", "Hello, I saw your DevOps Engineer post."

    monkeypatch.setattr(li_main, "generate_email_content", fake_gen)

    class FakeRegistry:
        def __init__(self, *a, **kw):
            pass

        def mark_extracted_as_sent(self):
            return 0

        def filter_unsent(self, recs):
            return recs, 0

        def close(self):
            pass

    import engine.mail.sent_registry as sr_mod
    monkeypatch.setattr(sr_mod, "SentRegistry", FakeRegistry)

    class FakeMailer:
        registry = object()

        def __init__(self, source="linkedin"):
            pass

        def test_connection(self):
            return True

        def send_batch(self, queue, on_result=None):
            order.append("send_email")
            for item in queue:
                if on_result:
                    on_result(item, {"email": item["email"], "status": "sent",
                                     "post_url": item["post_url"], "company": item["company"]})

    monkeypatch.setattr(li_main, "SMTPHandler", FakeMailer)

    with caplog.at_level(logging.INFO):
        li_main.run_pipeline(scrape_only=False)

    # Verify execution order: scrape -> print/save leads -> draft email -> send email
    assert order == ["scrape", "log_leads", "draft_email", "send_email"]

    # Verify DB received enriched post + job lead + email + sent log
    assert len(fake_db.saved_posts) == 1
    assert fake_db.saved_posts[0]["phones"] == ["+91 9876543210"]
    assert fake_db.saved_posts[0]["job_links"] == [
        "https://jobs.lever.co/cloudnine/11111111-2222-3333-4444-555555555555"
    ]
    assert len(fake_db.saved_leads) == 1
    assert fake_db.saved_leads[0]["job_title"] == "DevOps Engineer"
    assert fake_db.saved_leads[0]["experience_required"] == "1-3 yrs"
    assert fake_db.saved_leads[0]["location"] == "Remote"
    assert len(fake_db.sent_logs) == 1

    # Verify CSV was written
    csv_out = leads_csv_path("test_profile")
    assert csv_out.is_file()
    with open(csv_out, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["poster_name"] == "Jordan Blake"
    assert rows[0]["phones"] == "+91 9876543210"
    assert "lever.co/cloudnine" in rows[0]["job_links"]

    # Verify printed output includes job title, poster, phone, and link
    text_out = caplog.text
    assert "DevOps Engineer" in text_out
    assert "Jordan Blake" in text_out
    assert "+91 9876543210" in text_out
    assert "jobs.lever.co/cloudnine" in text_out
