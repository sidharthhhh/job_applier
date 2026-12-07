"""Company Intel web search with your own key: provider choice, request shapes, budget, terms rules (offline)."""

import logging
from types import SimpleNamespace

import pytest

from engine.research import search


class FakeClient:
    def __init__(self, post=None, get=None, pages=None):
        self.post, self.get, self.pages, self.calls = post, get, pages or {}, []

    def post_json(self, url, payload, headers=None):
        self.calls.append(("POST", url, payload, headers))
        return self.post

    def get_json(self, url, params=None, headers=None, **_):
        self.calls.append(("GET", url, params, headers))
        return self.get

    def get_page(self, url):
        html = self.pages.get(url)
        return (url, html) if html is not None else None


KEYS = {"exa": "", "tavily": "", "brave": "", "serper": ""}
# Fake keys are built at runtime so no key-shaped literal sits in the source (the gitleaks scan flags those)
FAKE_TAVILY = "tvly-" + "Q7" * 8
FAKE_EXA = "exa-" + "a1b2" * 4
FAKE_SERPER = "0f1e" * 5


@pytest.mark.parametrize(("choice", "keys", "expected"), [
    ("auto", {**KEYS, "tavily": "t", "brave": "b"}, "tavily"),
    ("auto", {**KEYS, "exa": "e", "tavily": "t"}, "exa"),
    ("auto", {**KEYS, "serper": "s"}, None),                 # Serper (Google reseller) only when chosen by name
    ("serper", {**KEYS, "serper": "s"}, "serper"),
    ("brave", {**KEYS, "exa": "e"}, None),                   # chosen provider without its key → off
    ("off", {**KEYS, "exa": "e"}, None),
    ("auto", KEYS, None),
])
def test_provider_choice(choice, keys, expected):
    assert search.choose_provider(choice, keys)[0] == expected


def test_exa_request_shapes():
    client = FakeClient(post={"results": [{"title": "Acme", "url": "https://acme.dev/", "publishedDate": "2026-11-01T00:00:00Z"}]})
    ws = search.WebSearch(client, "exa", "secret-exa")
    got = ws.search("Acme Robotics", kind="company")
    _, url, body, headers = client.calls[0]
    assert url == "https://api.exa.ai/search" and headers == {"x-api-key": "secret-exa"}
    assert body["category"] == "company" and "startPublishedDate" not in body     # Exa rejects dates with company
    assert got == [{"title": "Acme", "url": "https://acme.dev/", "snippet": "", "date": "2026-11-01"}]
    ws.search('"Acme"', recent_days=365)
    assert client.calls[1][2]["startPublishedDate"].endswith(".000Z") and "category" not in client.calls[1][2]


def test_tavily_brave_and_serper_request_shapes():
    t = FakeClient(post={"results": [{"title": "T", "url": "https://news.example/t", "content": "c"}]})
    search.WebSearch(t, "tavily", "secret-t").search("q", recent_days=365)
    assert t.calls[0][1] == "https://api.tavily.com/search" and t.calls[0][3] == {"Authorization": "Bearer secret-t"}
    assert t.calls[0][2]["topic"] == "news" and t.calls[0][2]["days"] == 365

    b = FakeClient(get={"web": {"results": [{"title": "B", "url": "https://b.example/", "description": "d",
                                             "page_age": "2026-10-10T00:00:00"}]}})
    got = search.WebSearch(b, "brave", "secret-b").search("q", count=50, recent_days=365)
    assert b.calls[0][0] == "GET" and b.calls[0][2] == {"q": "q", "count": 20, "freshness": "py"}
    assert b.calls[0][3]["X-Subscription-Token"] == "secret-b" and got[0]["date"] == "2026-10-10"

    s = FakeClient(post={"knowledgeGraph": {"website": "https://acme.dev/"},
                         "organic": [{"title": "S", "link": "https://s.example/", "snippet": "x"}, {"title": "no link"}]})
    got = search.WebSearch(s, "serper", "secret-s").search("q", recent_days=365)
    assert s.calls[0][3] == {"X-API-KEY": "secret-s"} and s.calls[0][2]["tbs"] == "qdr:y"
    assert [r["url"] for r in got] == ["https://acme.dev/", "https://s.example/"]


def test_budget_caps_searches_per_run():
    client = FakeClient(post={"results": []})
    ws = search.WebSearch(client, "exa", "k", max_per_run=2)
    for _ in range(4):
        ws.search("q")
    assert len(client.calls) == 2 and ws.used == 2


def test_find_domains_skips_directories_and_social_sites():
    client = FakeClient(post={"results": [{"url": "https://www.linkedin.com/company/acme"}, {"url": "https://www.crunchbase.com/x"},
                                          {"url": "https://www.netflix.com/"}, {"url": "https://acme.dev/about"},
                                          {"url": "https://acme.dev/"}]})
    assert search.WebSearch(client, "exa", "k").find_domains("Acme") == ["netflix.com", "acme.dev"]   # x.com ≠ netflix.com


def test_mentions_are_other_sites_naming_the_company():
    client = FakeClient(post={"results": [
        {"title": "Acme Robotics raises seed round", "url": "https://techpress.example/acme"},
        {"title": "Acme Robotics blog", "url": "https://blog.acme.dev/post"},                       # its own site
        {"title": "Acme Robotics | LinkedIn", "url": "https://www.linkedin.com/company/acme"},      # directory
        {"title": "Robots weekly", "url": "https://news.example/r", "text": "nothing relevant"},
    ]})
    got = search.WebSearch(client, "exa", "k").mentions("Acme Robotics", "acme.dev")
    assert [m["url"] for m in got] == ["https://techpress.example/acme"] and got[0]["site"] == "techpress.example"


def test_brave_results_are_never_kept():
    client = FakeClient(get={"web": {"results": [{"title": "Acme news", "url": "https://n.example/"}]}})
    ws = search.WebSearch(client, "brave", "k")
    assert ws.can_store is False and ws.mentions("Acme", "acme.dev") == [] and client.calls == []


def test_from_config():
    off = SimpleNamespace(SEARCH_PROVIDER="auto", SEARCH_KEYS=KEYS)
    assert search.from_config(FakeClient(), off) is None
    on = search.from_config(FakeClient(), SimpleNamespace(SEARCH_PROVIDER="auto", SEARCH_KEYS={**KEYS, "brave": "b"},
                                                          SEARCH_MAX_PER_RUN=7))
    assert on.provider == "brave" and on.max_per_run == 7


def test_research_adds_web_mentions():
    from engine.research.research import research_company

    web = SimpleNamespace(mentions=lambda name, domain: [{"title": f"{name} in the news", "url": "https://p.example/1"}])
    cfg = SimpleNamespace(MAX_PAGES_PER_SITE=2, USE_FEEDS=False, USE_WIKIDATA=False, USE_GITHUB=False, USE_HN=False,
                          JOB_KEYWORDS=["devops"], MAX_JOB_EXPERIENCE=3, VERIFY_EMAIL_MX=False, GITHUB_TOKEN="",
                          WEB_SEARCH=web, SEARCH_MENTIONS=True)
    profile = research_company({"name": "Acme", "domain": "acme.dev"},
                               FakeClient(pages={"https://acme.dev": "<title>Acme</title>"}), cfg)
    assert profile["signals"]["web_mentions"][0]["title"] == "Acme in the news"


def test_config_reads_keys_and_never_logs_them(candidate, monkeypatch, caplog):
    from engine.core.config import Config as BaseConfig
    from engine.research.config import CompanyIntelConfig

    monkeypatch.setattr(BaseConfig, "_ENV", {"TAVILY_API_KEY": FAKE_TAVILY, "CI_SEARCH_MAX_PER_RUN": "9"})
    CompanyIntelConfig.refresh()
    assert CompanyIntelConfig.SEARCH_KEYS["tavily"] == FAKE_TAVILY and CompanyIntelConfig.SEARCH_MAX_PER_RUN == 9
    with caplog.at_level(logging.INFO):
        CompanyIntelConfig.display()
    assert "Web search       : tavily" in caplog.text and FAKE_TAVILY[5:] not in caplog.text


def test_search_keys_are_masked_in_logs_and_emails(candidate, monkeypatch):
    from engine.ai.guardrails import contains_secret
    from engine.core.config import Config as BaseConfig
    from engine.core.log import redact

    monkeypatch.setattr(BaseConfig, "_ENV", {"EXA_API_KEY": FAKE_EXA, "SERPER_API_KEY": FAKE_SERPER})
    assert redact(f"key {FAKE_EXA} and {FAKE_SERPER}") == "key [redacted] and [redacted]"
    assert contains_secret(f"my key is {FAKE_SERPER}")
    assert redact("tvly-dev-" + "Ab9" * 7) == "[redacted]"                           # Tavily's key shape, even unset
