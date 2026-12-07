"""Company Intel signals: news, funding feeds, DNS profile, domain age, Tranco rank and job trends (offline)."""

import io
import os
import time
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.research import open_signals as osig


class FakeClient:
    def __init__(self, json=None, feeds=None):
        self.json, self.feeds, self.calls = json or {}, feeds or {}, []

    def get_json(self, url, params=None, headers=None, **_):
        self.calls.append((url, params))
        return next((v for k, v in self.json.items() if k in url), None)

    def get_feed(self, url):
        self.calls.append((url, None))
        return self.feeds.get(url)


# ── News ────────────────────────────────────────────────────
def test_gdelt_keeps_headlines_that_name_the_company():
    client = FakeClient(json={"gdeltproject": {"articles": [
        {"title": "Acme Robotics raises Series A", "url": "https://news.example/1", "domain": "news.example",
         "seendate": "20261120T101500Z"},
        {"title": "Acme Robotics raises Series A", "url": "https://copy.example/1", "seendate": "20261120T111500Z"},
        {"title": "Unrelated story about robots", "url": "https://news.example/2", "seendate": "20261119T000000Z"},
    ]}})
    got = osig.gdelt_news(client, "Acme Robotics")
    assert [a["url"] for a in got] == ["https://news.example/1"] and got[0]["date"] == "2026-11-20"
    assert client.calls[0][1]["timespan"] == "3m"
    assert osig.gdelt_news(client, "AI") == []                  # too short to match safely: no request
    assert len(client.calls) == 1


RSS = """<rss><channel>
<item><title>Acme Robotics raises $5M seed</title><link>https://inc42.com/acme</link>
<pubDate>Mon, 30 Nov 2026 09:00:00 +0000</pubDate></item>
<item><title>Why acme.dev bet on agents</title><link>https://yourstory.com/x</link><pubDate>Sun, 29 Nov 2026 09:00:00 +0000</pubDate></item>
<item><title>Acmer Labs closes round</title><link>https://inc42.com/acmer</link><pubDate>Sat, 28 Nov 2026 09:00:00 +0000</pubDate></item>
</channel></rss>"""


def test_funding_feeds_are_read_once_and_matched_by_name_or_domain():
    client = FakeClient(feeds={"https://feed.example/funding": RSS})
    index = osig.FundingNews({"Example": "https://feed.example/funding", "Down": "https://down.example/rss"})
    titles = [i["title"] for i in index.for_company(client, "Acme Robotics", "acme.dev")]
    assert titles == ["Acme Robotics raises $5M seed", "Why acme.dev bet on agents"]          # not "Acmer Labs"
    assert index.for_company(client, "Nobody Corp", "nobody.io") == []
    assert len(client.calls) == 2                                                              # one read per feed, per run
    assert set(osig.FUNDING_FEEDS) == {"TechCrunch", "Inc42", "Entrackr", "YourStory", "Crunchbase News"}


# ── DNS profile ─────────────────────────────────────────────
def test_dns_profile_names_mail_and_saas_services():
    records = {
        ("acme.dev", "MX"): ["1 aspmx.l.google.com.", "5 alt1.aspmx.l.google.com."],
        ("acme.dev", "TXT"): ['"v=spf1 include:_spf.google.com include:sendgrid.net ~all"',
                              '"google-site-verification=abc"', '"atlassian-domain-verification=xyz"'],
        ("_dmarc.acme.dev", "TXT"): ['"v=DMARC1; p=quarantine; rua=mailto:d@acme.dev"'],
    }
    got = osig.dns_profile("acme.dev", lambda name, rtype: records.get((name, rtype), []))
    assert got == {"mail_provider": "Google Workspace", "spf_services": ["Google Workspace", "SendGrid"],
                   "dmarc": "quarantine", "verified_services": ["Google", "Atlassian"]}
    assert osig.dns_profile("nothing.dev", lambda name, rtype: []) == {}


# ── Domain age (RDAP) ───────────────────────────────────────
@pytest.mark.parametrize(("host", "reg"), [("about.gitlab.com", "gitlab.com"), ("shop.acme.co.in", "acme.co.in"),
                                           ("acme.dev", "acme.dev"), ("www.acme.co.uk", "acme.co.uk")])
def test_registrable_domain(host, reg):
    assert osig.registrable_domain(host) == reg


def test_domain_age_from_the_registry():
    client = FakeClient(json={
        "data.iana.org": {"services": [[["com", "net"], ["https://rdap.verisign.com/com/v1/"]], [["in"], ["https://rdap.in/"]]]},
        "rdap.verisign.com/com/v1/domain/gitlab.com": {"events": [{"eventAction": "last changed", "eventDate": "2026-01-01T00:00:00Z"},
                                                                  {"eventAction": "registration", "eventDate": "2011-10-11T00:00:00Z"}]},
    })
    ages = osig.DomainAge()
    got = ages.lookup(client, "about.gitlab.com")
    assert got["registered"] == "2011-10-11" and got["age_years"] > 14
    assert ages.lookup(client, "acme.io") == {}                                 # .io is not in the bootstrap file
    assert sum(1 for url, _ in client.calls if "iana" in url) == 1               # bootstrap read once


# ── Tranco ──────────────────────────────────────────────────
def _tranco_zip(rows: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("top-1m.csv", rows)
    return buf.getvalue()


def test_tranco_is_downloaded_once_a_day_and_read_locally(tmp_path):
    path = str(tmp_path / "cache" / "tranco.zip")
    downloads = []

    def download(url):
        downloads.append(url)
        return _tranco_zip("1,google.com\n2,gitlab.com\n3,acme.dev\n")

    assert osig.refresh_tranco(path, download) and osig.refresh_tranco(path, download)
    assert len(downloads) == 1                                                  # fresh copy reused
    assert osig.tranco_ranks(path, {"about.gitlab.com", "acme.dev", "missing.io"}) == {"about.gitlab.com": 2, "acme.dev": 3}
    old = time.time() - 2 * 86400
    os.utime(path, (old, old))
    assert osig.refresh_tranco(path, lambda url: None) is True                  # failed refresh keeps yesterday's list
    assert osig.refresh_tranco(str(tmp_path / "none.zip"), lambda url: b"not a zip") is False


def test_tranco_ranks_are_added_to_profiles(tmp_path):
    from engine.research.main import add_tranco_ranks

    profiles = [{"domain": "acme.dev"}, {"domain": "tiny.io"}]
    assert add_tranco_ranks(profiles, None, str(tmp_path / "t.zip"), lambda url: _tranco_zip("7,acme.dev\n")) == 1
    assert profiles[0]["signals"]["tranco_rank"] == 7 and "signals" not in profiles[1]


# ── Collect ─────────────────────────────────────────────────
def test_collect_runs_only_switched_on_signals_and_records_failures():
    profile = {"domain": "acme.dev", "name": "Acme Robotics", "errors": []}
    funding = osig.FundingNews({})
    broken_ages = SimpleNamespace(lookup=lambda client, domain: 1 / 0)
    cfg = SimpleNamespace(USE_DNS_PROFILE=True, USE_RDAP=True, USE_FUNDING_FEEDS=True, USE_NEWS=False)
    got = osig.collect(FakeClient(), profile, cfg, funding=funding, ages=broken_ages,
                       dns_resolve=lambda name, rtype: ["10 mx.zoho.in."] if rtype == "MX" else [])
    assert got == {"dns": {"mail_provider": "Zoho Mail"}}
    assert profile["errors"] == ["domain_age: division by zero"]
    assert osig.collect(FakeClient(), {"domain": "acme.dev"}, SimpleNamespace()) == {}   # no switches → nothing runs


# ── Job snapshots & trend ───────────────────────────────────
@pytest.fixture
def intel_db():
    from pymongo import MongoClient
    from pymongo.errors import PyMongoError

    from engine.research.database import CompanyIntelDB

    uri = os.environ.get("MONGO_TEST_URI", "mongodb://localhost:27017")
    try:
        MongoClient(uri, serverSelectionTimeoutMS=1500).admin.command("ping")
    except PyMongoError:
        pytest.skip(f"MongoDB not reachable at {uri}")
    name = f"job_applier_test_{uuid.uuid4().hex[:8]}"
    db = CompanyIntelDB(uri, name)
    yield db
    db.client.drop_database(name)
    db.close()


def test_job_snapshots_show_growth_over_time(intel_db):
    from engine.research.main import trend_text

    start = datetime(2026, 10, 1, 12, tzinfo=UTC)
    jobs = [{"title": f"Role {i}", "url": f"https://acme.dev/jobs/{i}"} for i in range(3)]
    assert intel_db.record_jobs("acme.dev", jobs, 1, now=start) == {}                     # first sighting: no trend
    assert intel_db.record_jobs("acme.dev", jobs, 1, now=start + timedelta(hours=3)) == {}  # same day
    later = jobs[1:] + [{"title": f"New {i}", "url": f"https://acme.dev/jobs/new{i}"} for i in range(4)]
    trend = intel_db.record_jobs("acme.dev", later, 2, now=start + timedelta(days=20))
    assert trend == {"open_now": 6, "open_before": 3, "since": "2026-10-01", "new_roles": 4}
    assert trend_text(trend) == "3 → 6 open roles since 2026-10-01 (4 new)"
    seen = intel_db.jobs_seen.find_one({"domain": "acme.dev", "key": "https://acme.dev/jobs/1"})
    assert seen["first_seen"].date().isoformat() == "2026-10-01" and seen["last_seen"].date().isoformat() == "2026-10-21"
    # snapshots older than 90 days are ignored: with nothing else in the window there is no trend yet
    assert intel_db.record_jobs("acme.dev", later, 2, now=start + timedelta(days=200)) == {}


def test_signal_columns_in_the_export():
    from engine.research.main import CSV_FIELDS, _flat_signals

    p = {"job_trend": {"open_now": 5, "open_before": 2, "since": "2026-11-01", "new_roles": 0},
         "signals": {"dns": {"mail_provider": "Microsoft 365", "dmarc": "reject", "spf_services": ["HubSpot"]},
                     "domain_age": {"age_years": 3.2}, "tranco_rank": 51234,
                     "funding_news": [{"date": "2026-11-30", "title": "Acme raises", "site": "Inc42", "url": "https://inc42.com/a"}]}}
    row = _flat_signals(p)
    assert set(row) <= set(CSV_FIELDS)
    assert row["open_roles_trend"] == "2 → 5 open roles since 2026-11-01" and row["mail_provider"] == "Microsoft 365"
    assert row["funding_news"] == "2026-11-30 Acme raises (Inc42) → https://inc42.com/a" and row["news"] == ""
