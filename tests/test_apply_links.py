"""
Apply links from saved LinkedIn posts (`--apply-links`). Hermetic: fake web client, in-memory store. No network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from engine.applylinks import enrich, links
from engine.applylinks import main as al

GH_JOBS = [
    {"title": "DevOps Engineer", "location": "Bengaluru", "url": "https://job-boards.greenhouse.io/acme/jobs/4001",
     "remote": False, "workplace": "onsite", "posted_at": "2026-12-01T00:00:00Z", "min_experience": 2},
    {"title": "Senior Staff SRE", "location": "Remote", "url": "https://job-boards.greenhouse.io/acme/jobs/4002",
     "remote": True, "workplace": "remote", "posted_at": "2026-11-20", "min_experience": 8},
    {"title": "Account Executive", "location": "Pune", "url": "https://job-boards.greenhouse.io/acme/jobs/4003",
     "remote": False, "workplace": None, "posted_at": None, "min_experience": None},
]
KEYWORDS, MAX_EXP = ["devops", "sre", "platform engineer"], 3.0


# ── finding and labelling links ──────────────────────────────────────────────
@pytest.mark.parametrize("url,kind,ats", [
    ("https://boards.greenhouse.io/acme/jobs/4001", "ats", "greenhouse"),
    ("https://jobs.lever.co/acme/0a1b2c3d-4e5f-6789-abcd-ef0123456789", "ats", "lever"),
    ("https://jobs.ashbyhq.com/acme/0a1b2c3d-4e5f-6789-abcd-ef0123456789", "ats", "ashby"),
    ("https://apply.workable.com/acme/j/AB12CD34EF", "ats", "workable"),
    ("https://acme.keka.com/careers/jobdetails/123", "ats", "keka"),
    ("https://acme.wd3.myworkdayjobs.com/en-US/careers/job/123", "ats", "workday"),
    ("https://forms.gle/AbCdEf123", "form", ""),
    ("https://docs.google.com/forms/d/e/1FAIpQL/viewform", "form", ""),
    ("https://acme.typeform.com/to/xyz", "form", ""),
    ("https://tally.so/r/abc", "form", ""),
    ("https://docs.google.com/document/d/123/edit", "document", ""),
    ("https://acme.com/careers", "careers", ""),
    ("https://careers.acme.com", "careers", ""),
    ("https://www.amazon.jobs/en/jobs/123", "careers", ""),
    ("https://acme.com", "company", ""),
    ("https://www.naukri.com/job-listings-devops-123", "job_site", ""),
    ("https://wellfound.com/jobs/123-devops", "job_site", ""),
    ("https://www.linkedin.com/jobs/view/3999999999", "linkedin_job", ""),
    ("https://www.linkedin.com/in/someone", "social", ""),
    ("https://lnkd.in/gAbC123", "short", ""),
    ("https://bit.ly/3xyz", "short", ""),
    ("https://chat.whatsapp.com/abc", "social", ""),
])
def test_classify(url, kind, ats):
    info = links.classify(links.normalize(url))
    assert (info["kind"], info["ats"]) == (kind, ats)


def test_job_ids_are_read_from_board_links():
    assert links.classify("https://boards.greenhouse.io/acme/jobs/4001")["job_id"] == "4001"
    assert links.classify("https://job-boards.greenhouse.io/acme/jobs/4001?gh_src=li")["token"] == "acme"
    assert links.classify("https://jobs.lever.co/acme/0a1b2c3d-4e5f-6789-abcd-ef0123456789/apply")["job_id"] == \
        "0a1b2c3d-4e5f-6789-abcd-ef0123456789"
    assert links.classify("https://apply.workable.com/acme/j/AB12CD34EF/")["job_id"] == "AB12CD34EF"
    assert links.classify("https://boards.greenhouse.io/acme")["job_id"] == ""      # a whole board


def test_find_links_cleans_and_dedupes():
    text = ("We're hiring a DevOps Engineer! Apply: https://boards.greenhouse.io/acme/jobs/4001?utm_source=linkedin. "
            "Form (forms.gle/AbCdEf123), JD at lnkd.in/gAbC123 and again https://boards.greenhouse.io/acme/jobs/4001 "
            "or visit www.acme.com/careers/! Not a link: www.broken. Email hr@acme.com")
    assert links.find_links(text) == ["https://boards.greenhouse.io/acme/jobs/4001", "https://forms.gle/AbCdEf123",
                                      "https://lnkd.in/gAbC123", "https://www.acme.com/careers"]


def test_brackets_and_trailing_punctuation():
    assert links.find_links("(see https://acme.com/jobs/1).") == ["https://acme.com/jobs/1"]
    assert links.find_links("https://en.wikipedia.org/wiki/Foo_(bar)") == ["https://en.wikipedia.org/wiki/Foo_(bar)"]


def test_links_from_post_keeps_context_and_drops_social():
    post = {"post_text": "Hiring SRE. Apply here: lnkd.in/gAbC123 . Follow us on instagram.com/acme",
            "post_url": "https://www.linkedin.com/feed/update/urn:li:activity:1", "poster_name": "Priya", "company": "Acme"}
    [rec] = links.links_from_post(post)
    assert rec["url"] == "https://lnkd.in/gAbC123" and rec["kind"] == "short" and rec["hint"] == "apply"
    assert rec["poster"] == "Priya" and rec["post_url"].endswith("activity:1") and "Apply here" in rec["snippet"]


def test_purpose_hint():
    assert links.purpose_hint("Fill this form to apply: ", "", "short") == "apply"
    assert links.purpose_hint("Subscribe to our newsletter ", "", "short") == "other"
    assert links.purpose_hint("Follow us for updates. To apply: ", "", "short") == "apply"     # closest words win
    assert links.purpose_hint("Hiring now. ", " to apply", "short") == "apply"
    assert links.purpose_hint("Don't lose this job to a bad resume! Get my ATS-friendly resume template ", "",
                              "short") == "other"
    assert links.purpose_hint("", "", "short") == ""
    assert links.purpose_hint("", "", "ats") == "apply"


# ── following short links ────────────────────────────────────────────────────
class Web:
    """Fake PoliteClient: redirects, pages and feeds from dicts; records every request."""

    def __init__(self, redirects=None, pages=None, jobs=None):
        self.redirects, self.pages, self.jobs = redirects or {}, pages or {}, jobs or {}
        self.calls: list[str] = []

    def redirect_target(self, url):
        self.calls.append(url)
        return self.redirects.get(url)

    def get_page(self, url):
        self.calls.append(url)
        return (url, self.pages[url]) if url in self.pages else None


def test_linkedin_short_links_are_never_requested():
    web = Web()
    final, note = enrich.resolve_short(web, "https://lnkd.in/gAbC123")
    assert final is None and "LinkedIn" in note and web.calls == []


def test_short_link_followed_hop_by_hop():
    web = Web(redirects={"https://bit.ly/3xyz": "https://rb.gy/abc",
                         "https://rb.gy/abc": "https://boards.greenhouse.io/acme/jobs/4001?utm_source=x"})
    assert enrich.resolve_short(web, "https://bit.ly/3xyz") == ("https://boards.greenhouse.io/acme/jobs/4001", "")


def test_short_link_into_linkedin_stops():
    web = Web(redirects={"https://bit.ly/3xyz": "https://lnkd.in/gAbC123"})
    final, note = enrich.resolve_short(web, "https://bit.ly/3xyz")
    assert final is None and "LinkedIn" in note and web.calls == ["https://bit.ly/3xyz"]


def test_short_link_not_allowed_by_robots():
    assert enrich.resolve_short(Web(), "https://bit.ly/3xyz")[0] is None


# ── reading job details ──────────────────────────────────────────────────────
def _boards(monkeypatch, jobs=GH_JOBS):
    reads = []

    def fetch(_client, token):
        reads.append(token)
        return jobs

    monkeypatch.setitem(enrich.JOB_FETCHERS, "greenhouse", fetch)
    return enrich.BoardCache(object()), reads


def test_one_job_link_gets_its_details(monkeypatch):
    boards, reads = _boards(monkeypatch)
    rec = {"url": "https://boards.greenhouse.io/acme/jobs/4001", **links.classify("https://boards.greenhouse.io/acme/jobs/4001")}
    out = enrich.check_link(rec, Web(), boards, KEYWORDS, MAX_EXP)
    assert out["state"] == "open" and out["fits"] is True
    assert out["job"]["title"] == "DevOps Engineer" and out["job"]["location"] == "Bengaluru"
    senior = {"url": "https://boards.greenhouse.io/acme/jobs/4002", **links.classify("https://boards.greenhouse.io/acme/jobs/4002")}
    assert enrich.check_link(senior, Web(), boards, KEYWORDS, MAX_EXP)["fits"] is False
    assert reads == ["acme"]                                   # the board is read once per run


def test_a_job_no_longer_on_the_board_is_closed(monkeypatch):
    boards, _ = _boards(monkeypatch)
    url = "https://boards.greenhouse.io/acme/jobs/9999"
    assert enrich.check_link({"url": url, **links.classify(url)}, Web(), boards, KEYWORDS, MAX_EXP)["state"] == "closed"


def test_a_whole_board_lists_the_roles_that_fit(monkeypatch):
    boards, _ = _boards(monkeypatch)
    url = "https://boards.greenhouse.io/acme"
    out = enrich.check_link({"url": url, **links.classify(url)}, Web(), boards, KEYWORDS, MAX_EXP)
    assert out["board_roles"] == 3 and [r["title"] for r in out["fit_roles"]] == ["DevOps Engineer"]


def test_a_careers_page_leads_to_its_job_board(monkeypatch):
    boards, reads = _boards(monkeypatch)
    page = '<a href="https://boards.greenhouse.io/acme">Open roles</a>'
    url = "https://acme.com/careers"
    out = enrich.check_link({"url": url, **links.classify(url)}, Web(pages={url: page}), boards, KEYWORDS, MAX_EXP)
    assert out["board"] == "greenhouse/acme" and out["fits"] is True and reads == ["acme"]


def test_short_link_to_a_job_board_is_checked_too(monkeypatch):
    boards, _ = _boards(monkeypatch)
    web = Web(redirects={"https://bit.ly/3xyz": "https://boards.greenhouse.io/acme/jobs/4001"})
    out = enrich.check_link({"url": "https://bit.ly/3xyz", **links.classify("https://bit.ly/3xyz")}, web, boards,
                            KEYWORDS, MAX_EXP)
    assert out["resolved_url"] == "https://boards.greenhouse.io/acme/jobs/4001" and out["state"] == "open"
    assert out["resolved_kind"] == "ats" and out["job"]["title"] == "DevOps Engineer"


def test_forms_are_listed_without_any_request():
    web = Web()
    out = enrich.check_link({"url": "https://forms.gle/x", **links.classify("https://forms.gle/x")}, web,
                            enrich.BoardCache(web), KEYWORDS, MAX_EXP)
    assert out["state"] == "listed" and "form" in out["note"] and web.calls == []


def test_a_failing_check_never_raises(monkeypatch):
    def boom(_client, _token):
        raise RuntimeError("feed changed")

    monkeypatch.setitem(enrich.JOB_FETCHERS, "greenhouse", boom)
    url = "https://boards.greenhouse.io/acme/jobs/4001"
    out = enrich.check_link({"url": url, **links.classify(url)}, Web(), enrich.BoardCache(object()), KEYWORDS, MAX_EXP)
    assert out["state"] == "unchecked"


# ── the list: collect, check, export, status ─────────────────────────────────
def _match(doc, query):
    for k, v in query.items():
        if k == "$or":
            if not any(_match(doc, q) for q in v):
                return False
            continue
        have = doc.get(k)
        if isinstance(v, dict):
            for op, arg in v.items():
                if op == "$in" and have not in arg:
                    return False
                if op == "$nin" and have in arg:
                    return False
                if op == "$exists" and (k in doc) != arg:
                    return False
                if op == "$lt" and not (have is not None and have < arg):
                    return False
                if op == "$regex":
                    import re
                    if not re.search(arg, str(have or ""), re.I):
                        return False
        elif have != v:
            return False
    return True


class Col:
    def __init__(self, docs=None):
        self.docs = docs or []

    def create_index(self, *_a, **_k):
        pass

    def find(self, query, _proj=None):
        return [dict(d) for d in self.docs if _match(d, query)]

    def update_one(self, query, update, upsert=False):
        doc = next((d for d in self.docs if _match(d, query)), None)
        new = doc is None
        if new:
            if not upsert:
                return SimpleNamespace(upserted_id=None, modified_count=0)
            doc = dict(query)
            self.docs.append(doc)
            doc.update(update.get("$setOnInsert", {}))
        doc.update(update.get("$set", {}))
        for k, v in update.get("$addToSet", {}).items():
            doc.setdefault(k, [])
            if v not in doc[k]:
                doc[k].append(v)
        return SimpleNamespace(upserted_id=1 if new else None, modified_count=1)

    def update_many(self, query, update):
        hits = [d for d in self.docs if _match(d, query)]
        for d in hits:
            d.update(update["$set"])
        return SimpleNamespace(modified_count=len(hits))

    def aggregate(self, _pipeline):
        counts: dict = {}
        for d in self.docs:
            counts[d.get("state")] = counts.get(d.get("state"), 0) + 1
        return [{"_id": k, "n": v} for k, v in counts.items()]


def _store():
    return al.ApplyLinkStore({al.COLLECTION: Col()})


POSTS = [
    {"post_text": "Hiring DevOps Engineer (2 yrs). Apply: https://boards.greenhouse.io/acme/jobs/4001",
     "post_url": "https://www.linkedin.com/feed/update/1", "poster_name": "Priya", "company": "Acme"},
    {"post_text": "Hiring DevOps Engineer. Apply here lnkd.in/gAbC123", "post_url": "https://www.linkedin.com/feed/update/2"},
    {"post_text": "We need a Chef for our restaurant: https://cafe.example/apply", "post_url": "https://x/3"},
    {"post_text": "Hiring DevOps again — https://boards.greenhouse.io/acme/jobs/4001", "post_url": "https://x/4"},
    {"post_text": "DevOps role, no link here", "post_url": "https://x/5"},
]


def _relevant(text):
    return "devops" in text.lower()


def test_collect_only_uses_posts_that_match_and_is_repeatable():
    store = _store()
    stats = al.collect(Col([dict(p) for p in POSTS]), store, _relevant, "test")
    assert stats == {"posts": 4, "relevant": 3, "links": 3, "new": 2}
    gh = store.col.find({"url": "https://boards.greenhouse.io/acme/jobs/4001"})[0]
    assert gh["post_urls"] == ["https://www.linkedin.com/feed/update/1", "https://x/4"] and gh["status"] == "new"
    lnkd = store.col.find({"url": "https://lnkd.in/gAbC123"})[0]
    assert lnkd["state"] == "short_unresolved"                         # never queued for a request
    assert al.collect(Col([dict(p) for p in POSTS]), store, _relevant, "test")["new"] == 0


def test_check_then_todo_ranks_fitting_open_roles_first(monkeypatch, tmp_path):
    boards_reads = []

    def fetch(_client, token):
        boards_reads.append(token)
        return GH_JOBS

    monkeypatch.setitem(enrich.JOB_FETCHERS, "greenhouse", fetch)
    store = _store()
    al.collect(Col([dict(p) for p in POSTS]), store, _relevant, "test")
    assert al.check(store, Web(), KEYWORDS, MAX_EXP, limit=10) == {"open": 1}    # lnkd.in was never in the queue
    todo = store.todo()
    assert [d["url"] for d in todo] == ["https://boards.greenhouse.io/acme/jobs/4001", "https://lnkd.in/gAbC123"]
    assert al.check(store, Web(), KEYWORDS, MAX_EXP, limit=10) == {}               # nothing due again yet

    path = al.export(todo, tmp_path / "apply_links.csv")
    rows = path.read_text(encoding="utf-8-sig").splitlines()
    assert rows[0].startswith("status,fits_you,state,kind,job_title")
    assert "DevOps Engineer" in rows[1] and "greenhouse" in rows[1] and "lnkd.in" in rows[2]


def test_open_links_are_rechecked_after_a_week(monkeypatch):
    monkeypatch.setitem(enrich.JOB_FETCHERS, "greenhouse", lambda _c, _t: GH_JOBS)
    store = _store()
    al.collect(Col([dict(POSTS[0])]), store, _relevant, "test")
    al.check(store, Web(), KEYWORDS, MAX_EXP, limit=10)
    store.col.docs[0]["checked_at"] = datetime.now(UTC) - timedelta(days=8)
    monkeypatch.setitem(enrich.JOB_FETCHERS, "greenhouse", lambda _c, _t: GH_JOBS[1:])     # the job was filled
    assert al.check(store, Web(), KEYWORDS, MAX_EXP, limit=10) == {"closed": 1}
    assert store.todo() == []                                                  # closed jobs leave the list


def test_applied_and_skipped_leave_the_list():
    store = _store()
    al.collect(Col([dict(p) for p in POSTS]), store, _relevant, "test")
    assert store.set_status("https://boards.greenhouse.io/acme/jobs/4001?utm_source=mail", "applied") == 1
    assert store.set_status("lnkd.in/gAbC123", "skipped") == 1
    assert store.set_status("https://nowhere.example", "applied") == 0
    assert store.todo() == []


def test_marking_works_with_the_link_a_short_link_led_to():
    store = _store()
    store.col.docs.append({"url": "https://bit.ly/3xyz", "resolved_url": "https://acme.com/careers", "status": "new"})
    assert store.set_status("https://acme.com/careers/", "applied") == 1


def test_export_path_per_profile():
    assert al.export_path("default").name == "apply_links.csv"
    assert al.export_path("sakshi_remote").name == "apply_links_sakshi_remote.csv"


def test_cli_flags():
    from engine import cli

    args = cli.parse_args(["--apply-links", "--limit", "20", "--open"])
    assert args.apply_links and args.limit == 20 and args.open
    args = cli.parse_args(["--applied", "https://a.example/jobs/1", "--skip-link", "https://b.example"])
    assert args.applied == ["https://a.example/jobs/1"] and args.skip_link == ["https://b.example"]
