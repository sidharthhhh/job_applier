"""Company Intel: Wellfound / job-board sources, cross-source merging and website resolution (offline)."""

from engine.research.resolver import DomainResolver, domain_from_links, norm_name
from engine.research.sources import group_by_company, wellfound_companies


def test_norm_name_matches_same_company_across_sources():
    assert norm_name("Acme Labs, Inc.") == norm_name("ACME") == "acme"
    assert norm_name("Infisical") == "infisical"


def test_apply_link_on_company_site_reveals_domain_but_boards_do_not():
    assert domain_from_links(["https://careers.acme.io/jobs/123"], "Acme") == "careers.acme.io"
    assert domain_from_links(["https://acme.com/jobs/1"], "Acme Labs") == "acme.com"
    assert domain_from_links(["https://boards.greenhouse.io/acme/jobs/1",
                              "https://weworkremotely.com/remote-jobs/acme-devops"], "Acme") is None
    assert domain_from_links(["https://other.com/jobs"], "Acme") is None   # unrelated site


class FakeCollection:
    def __init__(self, docs):
        self.docs = docs

    def find(self, *_a, **_k):
        return iter(self.docs)


def test_wellfound_jobs_grouped_into_companies():
    docs = [
        {"company": "Acme", "title": "DevOps Engineer", "apply_url": "https://wellfound.com/jobs/1-devops",
         "company_size": "SIZE_11_50", "company_slug": "acme", "company_concept": "Infra for robots",
         "compensation": "$60k", "remote": "True", "min_exp": "1"},
        {"company": "Acme", "title": "SRE", "apply_url": "https://wellfound.com/jobs/2-sre", "company_size": "SIZE_11_50"},
        {"company": "Other Co", "title": "Backend Engineer", "apply_url": "https://wellfound.com/jobs/3-be"},
        {"company": "", "title": "No company"},
    ]
    cos = {c["name"]: c for c in wellfound_companies(FakeCollection(docs))}
    assert set(cos) == {"Acme", "Other Co"}
    acme = cos["Acme"]
    assert [j["title"] for j in acme["listed_jobs"]] == ["DevOps Engineer", "SRE"]
    assert acme["board_info"]["team_size"] == "11-50"
    assert acme["board_info"]["wellfound_url"] == "https://wellfound.com/company/acme"
    assert acme["board_info"]["pitch"] == "Infra for robots"


def test_same_company_on_two_boards_becomes_one_entry():
    rows = [
        {"name": "Acme", "source": "himalayas", "job": {"title": "DevOps", "url": "u1"}},
        {"name": "ACME Inc.", "source": "weworkremotely", "job": {"title": "SRE", "url": "u2"}},
        {"name": "Acme", "source": "himalayas", "job": {"title": "DevOps", "url": "u1"}},   # duplicate job
    ]
    [acme] = group_by_company(rows)
    assert acme["sources"] == ["himalayas", "weworkremotely"]
    assert [j["url"] for j in acme["listed_jobs"]] == ["u1", "u2"]


def test_merge_across_yc_wellfound_and_boards():
    from engine.research.main import _merge

    yc = [{"name": "Acme", "domain": "acme.dev", "website": "https://acme.dev", "source": "yc", "yc": {"batch": "W24"}}]
    wf = [{"name": "Acme", "domain": "", "source": "wellfound", "sources": ["wellfound"], "matched_jobs": 2,
           "listed_jobs": [{"title": "DevOps", "url": "w1"}], "board_info": {"team_size": "11-50"}}]
    boards = [{"name": "Beta", "domain": "", "source": "himalayas", "sources": ["himalayas"], "matched_jobs": 1,
               "listed_jobs": [{"title": "SRE", "url": "h1"}]}]
    merged = {c["name"]: c for c in _merge([yc, wf, boards])}
    assert set(merged) == {"Acme", "Beta"}
    acme = merged["Acme"]
    assert acme["domain"] == "acme.dev" and acme["sources"] == ["yc", "wellfound"]
    assert acme["listed_jobs"][0]["url"] == "w1" and acme["board_info"]["team_size"] == "11-50"


class FakeClient:
    def __init__(self, suggestions, pages):
        self.suggestions, self.pages, self.calls = suggestions, pages, []

    def get_json(self, url, params=None, headers=None):
        self.calls.append(url)
        if "clearbit" in url:
            return self.suggestions
        return {"results": {"bindings": []}}   # Wikidata: no match

    def get_page(self, url):
        html = self.pages.get(url)
        return (url, html) if html else None


class FakeCache:
    def __init__(self):
        self.docs = {}

    def create_index(self, *_a, **_k):
        pass

    def find_one(self, q, _p=None):
        return self.docs.get(q["key"])

    def update_one(self, q, upd, upsert=False):
        self.docs[q["key"]] = upd["$set"]


def test_resolver_verifies_clearbit_candidates_and_caches():
    client = FakeClient(
        suggestions=[{"name": "Infisical", "domain": "infisical.world"}, {"name": "Infisical", "domain": "infisical.com"}],
        pages={"https://infisical.com": "<title>Infisical — secrets management</title>",
               "https://infisical.world": "<title>Domain for sale</title>"},
    )
    resolver = DomainResolver(client, FakeCache())
    assert resolver.resolve("Infisical") == ("infisical.com", "clearbit")   # wrong suggestion rejected
    calls = len(client.calls)
    assert resolver.resolve("Infisical") == ("infisical.com", "cache:clearbit")
    assert len(client.calls) == calls                                       # served from cache


def test_resolver_gives_up_cleanly():
    resolver = DomainResolver(FakeClient([], {}), FakeCache())
    assert resolver.resolve("Totally Unknown Startup") == (None, "not-found")


# ── Review fixes ─────────────────────────────────────────────
def test_generic_single_word_names_need_matching_domain():
    # "Pepper" appears on many homepages: only pepper.com / getpepper.com / pepperhq.io-style domains count
    client = FakeClient(
        suggestions=[{"name": "Pepper", "domain": "randomshop.com"}, {"name": "Pepper", "domain": "getpepper.com"}],
        pages={"https://randomshop.com": "<p>add pepper to taste</p>", "https://getpepper.com": "<title>Pepper</title>"},
    )
    assert DomainResolver(client, FakeCache()).resolve("Pepper") == ("getpepper.com", "clearbit")


def test_short_names_never_match_apply_links():
    assert domain_from_links(["https://abacus.io/careers"], "AB") is None


def test_label_is_name():
    from engine.research.resolver import _label_is_name

    assert _label_is_name("acme.com", "acme") and _label_is_name("getacme.com", "acme") and _label_is_name("acmehq.io", "acme")
    assert not _label_is_name("tryhackme.com", "acme")


class ProbeClient:
    def __init__(self, gh_name):
        self.gh_name = gh_name

    def get_json(self, url, params=None, headers=None):
        return {"name": self.gh_name} if "greenhouse" in url else None


def test_guessed_job_board_must_belong_to_this_company():
    from engine.research.research import _probe_is_this_company as probe

    assert probe(ProbeClient("Acme"), "greenhouse", "acme", "acme.dev", "Acme")
    assert not probe(ProbeClient("ACME Industrial Supplies"), "greenhouse", "acme", "acme.dev", "Acme")
    assert probe(ProbeClient(None), "ashby", "posthog", "posthog.com", "PostHog")      # domain + name agree
    assert not probe(ProbeClient(None), "ashby", "linear", "linearb.io", "LinearB")    # token ≠ domain


def test_region_locked_board_jobs_are_ignored(monkeypatch):
    import engine.discovery.scraper.feed_fetcher as ff
    from engine.research.sources import board_companies

    monkeypatch.setattr(ff, "fetch_all_remote_feeds", lambda sources, keywords=None, categories=None: [
        {"company": "USOnly Inc", "title": "DevOps Engineer", "apply_url": "u1", "source": "Remotive", "eligible": False},
        {"company": "Open Co", "title": "DevOps Engineer", "apply_url": "u2", "source": "Remotive", "eligible": True},
    ])
    assert [c["name"] for c in board_companies(["remotive"])] == ["Open Co"]
