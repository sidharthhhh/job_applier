"""
Assisted AI mode (Phase 0–2): no API key — the person pastes prompts into ChatGPT / Claude / Gemini.
Everything is simulated: clipboard, browser and keyboard input. No network, no real clipboard.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

import engine.core.config as config_mod
from engine.core.config import Config

GOOD_EMAIL_BODY = ("Hi there,\n\nI came across your post regarding the DevOps Engineer role at Acme Cloud and would like to "
                   "express my strong interest. Over the last two years I have built Kubernetes platforms on AWS, written "
                   "Terraform modules and GitHub Actions pipelines, and set up Prometheus and Grafana monitoring.\n\n"
                   "I would be glad to bring the same reliability focus to your team. My updated resume is attached.")
COMBINED_ANSWER = "SUBJECT: DevOps Engineer Role at Acme Cloud | Test Person\n---BODY---\n" + GOOD_EMAIL_BODY


# ── fixtures ──────────────────────────────────────────────────
@pytest.fixture
def assisted(monkeypatch, tmp_path):
    """A person at the keyboard; clipboard/browser/input are fakes the test scripts."""
    from engine.ai import clipboard
    from engine.ai.providers import assisted as assisted_provider

    assisted_provider.reset()
    monkeypatch.setattr(config_mod, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: False))
    monkeypatch.setattr(Config, "ASSISTED_SITE", "chatgpt")
    monkeypatch.setattr(Config, "ASSISTED_FOR", {"email", "outreach"})
    monkeypatch.setattr(Config, "ASSISTED_OPEN_BROWSER", True)
    monkeypatch.setattr(Config, "ASSISTED_INPUT", "clipboard")
    monkeypatch.setattr(Config, "ASSISTED_MAX_PER_RUN", 25)
    monkeypatch.setattr(Config, "ASSISTED_AUTO_ACCEPT", False)
    monkeypatch.setattr(Config, "AI_PROVIDERS", ["assisted"])
    monkeypatch.setattr(assisted_provider, "EXPORT_ROOT", tmp_path / "assisted")

    state = SimpleNamespace(copied=[], opened=[], clipboard=[], inputs=[], tmp=tmp_path)
    monkeypatch.setattr(clipboard, "copy", lambda text: state.copied.append(text) or True)
    monkeypatch.setattr(clipboard, "read", lambda: state.clipboard.pop(0) if state.clipboard else "")
    monkeypatch.setattr(assisted_provider.webbrowser, "open", lambda url, new=0: state.opened.append(url))

    def fake_input(_msg=""):
        if not state.inputs:
            raise EOFError
        return state.inputs.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    yield assisted_provider, state
    assisted_provider.reset()


# ── Phase 0 ───────────────────────────────────────────────────
def test_no_provider_prints_free_options_once(monkeypatch, capsys):
    from engine.ai import router

    monkeypatch.setattr(Config, "AI_PROVIDERS", [])
    monkeypatch.setattr(Config, "ENABLED_AI_PROVIDERS", dict.fromkeys(Config.ALL_AI_PROVIDERS, False))
    monkeypatch.setattr(router, "_NO_KEY_HINT_SHOWN", False)
    assert router.generate_with_provider("hi", 50, 0.3) == (None, "templates")
    router.generate_with_provider("hi", 50, 0.3)
    out = capsys.readouterr().out
    assert out.count("No API key? Free options") == 1
    assert "aistudio.google.com" in out and "--ai assisted" in out


# ── Phase 1: chain wiring ─────────────────────────────────────
def test_assisted_is_off_by_default(monkeypatch):
    monkeypatch.setattr(Config, "AI_PROVIDERS", [])
    monkeypatch.setattr(Config, "EXPLICIT_AI_SWITCHES", set())
    monkeypatch.setattr(config_mod, "_stdin_is_tty", lambda: True)
    assert "assisted" not in Config.ai_provider_chain()


def test_assisted_needs_a_person_at_the_keyboard(assisted, monkeypatch):
    assert Config.ai_provider_chain() == ["assisted"]
    monkeypatch.setattr(config_mod, "_stdin_is_tty", lambda: False)          # cron / piped
    assert Config.ai_provider_chain() == []
    monkeypatch.setattr(config_mod, "_stdin_is_tty", lambda: True)
    monkeypatch.setattr(Config, "is_non_interactive", classmethod(lambda cls: True))   # Docker
    assert Config.ai_provider_chain() == []


def test_automated_run_with_null_stdin_is_not_a_person():
    """Windows reports isatty()=True for the NUL device (Task Scheduler, redirected runs) — must still be False."""
    import subprocess
    import sys
    from pathlib import Path

    root = str(Path(__file__).resolve().parent.parent)
    out = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, r'{root}'); "
                                                "import engine.core.config as config; print(config._stdin_is_tty())"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=root)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().splitlines()[-1] == "False"


def test_live_apply_steps_never_wait_for_a_person(assisted, monkeypatch):
    from engine.ai import router

    def must_not_run(*a, **k):
        raise AssertionError("assisted mode must never answer screening questions / intro notes")

    monkeypatch.setattr(router, "_call_assisted", must_not_run)
    for purpose in ("screening", "intro_note", "general"):
        assert router.generate_with_provider("q", 50, 0.2, purpose=purpose) == (None, "templates")


def test_assisted_for_setting_can_never_include_live_steps(monkeypatch):
    monkeypatch.setitem(config_mod._INITIAL_SHELL_ENV, "ASSISTED_FOR", "email,screening,intro_note,summary")
    try:
        Config.load()
        assert {"email", "summary"} == Config.ASSISTED_FOR
    finally:
        config_mod._INITIAL_SHELL_ENV.pop("ASSISTED_FOR", None)
        Config.load()


def test_cli_flags_set_site_and_chain(monkeypatch):
    import os

    import engine.cli as main

    monkeypatch.delenv("AI_PROVIDERS", raising=False)
    monkeypatch.delenv("ASSISTED_SITE", raising=False)
    main._apply_ai_flag(["--ai", "gemini,assisted", "--assisted-site", "claude"])
    assert os.environ["AI_PROVIDERS"] == "gemini,assisted" and os.environ["ASSISTED_SITE"] == "claude"
    assert Config._parse_provider_list("manual,gemini") == ["assisted", "gemini"]
    monkeypatch.delenv("AI_PROVIDERS")
    monkeypatch.delenv("ASSISTED_SITE")


# ── Phase 1: the interaction ──────────────────────────────────
def test_happy_path_email(assisted):
    mod, st = assisted
    st.inputs = ["y", "", "y"]                      # consent · Enter after copying · accept
    st.clipboard = ["Sure! Here's your email:\n\n" + COMBINED_ANSWER + "\n\nLet me know if you want changes."]
    text = mod.generate("PROMPT-BODY", Config, purpose="email", label="Email for Acme")
    assert text == COMBINED_ANSWER                  # chat filler removed
    assert st.copied[0].startswith("PROMPT-BODY") and "Reply with ONLY the requested output" in st.copied[0]
    assert st.opened == ["https://chatgpt.com/"]


def test_full_email_flow_through_generate_email_content(assisted):
    from engine.ai import email_writer

    _mod, st = assisted
    st.inputs = ["y", "", "y"]
    st.clipboard = [COMBINED_ANSWER]
    subject, body = email_writer.generate_email_content("We are hiring a DevOps Engineer.", "Acme Cloud")
    assert subject == "DevOps Engineer Role at Acme Cloud | Test Person"
    assert "Kubernetes platforms on AWS" in body


def test_answer_not_copied_yet_asks_again(assisted, capsys):
    mod, st = assisted
    st.inputs = ["y", "", "", "y"]
    full_prompt = "PROMPT" + mod.FOOTER_TEXT
    st.clipboard = [full_prompt, COMBINED_ANSWER]   # first Enter: clipboard still holds the prompt
    assert mod.generate("PROMPT", Config, purpose="email") == COMBINED_ANSWER
    assert "still the prompt" in capsys.readouterr().out


def test_guardrails_reject_then_accept(assisted, capsys):
    mod, st = assisted
    st.inputs = ["y", "", "", "y"]
    st.clipboard = [COMBINED_ANSWER + " Call me on +91 98765 43210.", COMBINED_ANSWER]
    assert mod.generate("P", Config, purpose="email") == COMBINED_ANSWER
    assert "contains a phone number" in capsys.readouterr().out


def test_skip_and_quit(assisted):
    mod, st = assisted
    st.inputs = ["y", "s"]
    assert mod.generate("P1", Config, purpose="email") is None          # skip → next provider/template
    st.inputs = ["q"]
    assert mod.generate("P2", Config, purpose="email") is None          # quit → off for the run
    st.inputs = ["", "y"]
    st.clipboard = [COMBINED_ANSWER]
    assert mod.generate("P3", Config, purpose="email") is None          # not asked again
    assert len(st.copied) == 2


def test_declining_the_privacy_notice_turns_it_off(assisted):
    mod, st = assisted
    st.inputs = ["n"]
    assert mod.generate("P", Config, purpose="email") is None
    assert st.copied == []


def test_paste_mode(assisted):
    mod, st = assisted
    st.inputs = ["y", "p", *COMBINED_ANSWER.split("\n"), "END", "y"]
    assert mod.generate("P", Config, purpose="email") == COMBINED_ANSWER


def test_auto_accept_skips_the_question(assisted, monkeypatch):
    mod, st = assisted
    monkeypatch.setattr(Config, "ASSISTED_AUTO_ACCEPT", True)
    st.inputs = ["y", ""]
    st.clipboard = [COMBINED_ANSWER]
    assert mod.generate("P", Config, purpose="email") == COMBINED_ANSWER


def test_max_per_run(assisted, monkeypatch):
    mod, st = assisted
    monkeypatch.setattr(Config, "ASSISTED_MAX_PER_RUN", 1)
    st.inputs = ["y", "", "y"]
    st.clipboard = [COMBINED_ANSWER]
    assert mod.generate("P1", Config, purpose="email") == COMBINED_ANSWER
    assert mod.generate("P2", Config, purpose="email") is None
    assert len(st.copied) == 1


def test_clipboard_unavailable_falls_back_to_files(assisted, monkeypatch):
    from engine.ai import clipboard

    mod, st = assisted
    monkeypatch.setattr(clipboard, "copy", lambda text: False)
    run_dir = st.tmp / "assisted" / "run"
    monkeypatch.setitem(mod._state, "run_dir", run_dir)
    run_dir.mkdir(parents=True)
    (run_dir / "001_answer.txt").write_text(COMBINED_ANSWER, encoding="utf-8")
    st.inputs = ["y", "", "y"]
    assert mod.generate("FILE-PROMPT", Config, purpose="email") == COMBINED_ANSWER
    assert "FILE-PROMPT" in (run_dir / "001_prompt.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("raw, purpose, expected", [
    ("```\nHello team\n```", "email", "Hello team"),
    ("Certainly! Here is the email:\n\n**Hello** team\n\nHope this helps!", "email", "Hello team"),
    ("# Subject\nBody", "email", "Subject\nBody"),
    ('Here you go:\n```json\n{"subject": "S", "body": "B"}\n```\nAnything else?', "outreach", '{"subject": "S", "body": "B"}'),
])
def test_clean_answer(raw, purpose, expected):
    from engine.ai.providers.assisted import clean_answer
    assert clean_answer(raw, purpose) == expected


def test_outreach_drafting_is_one_at_a_time_in_assisted_mode():
    from engine.research.outreach.pipeline import draft_all

    seen_threads = set()

    class Store:
        def get(self, d):
            return None

        def save(self, *a, **k):
            pass

    def draft_fn(profile, rcpt, c):
        import threading
        seen_threads.add(threading.get_ident())
        return None, ["x"]

    c = SimpleNamespace(PROFILE_NAME="p", ai_provider_chain=lambda: ["assisted"])
    cfg = SimpleNamespace(OUTREACH_AI_CONCURRENCY=4)
    pairs = [({"domain": f"c{i}.io"}, {"email": f"a@c{i}.io", "kind": "company", "reason": "r"}) for i in range(6)]
    draft_all(pairs, Store(), cfg, c, draft_fn=draft_fn, spam_check=lambda t: {})
    assert len(seen_threads) == 1


# ── Phase 2: batch prompt pack ────────────────────────────────
def _candidate(**kw):
    base = {"PROFILE_NAME": "sidharth", "YOUR_NAME": "Test Person", "YOUR_ROLE": "DevOps & Cloud Engineer",
            "YOUR_EXPERIENCE": "2 years", "YOUR_SKILLS": "Kubernetes, AWS, Terraform", "YOUR_VALUE_PROPOSITION": "",
            "YOUR_PROJECTS": "", "NOTICE_PERIOD": "", "active_notice_period": lambda: "", "ASSISTED_BATCH_SIZE": 2,
            "ASSISTED_SITE": "claude", "ASSISTED_OPEN_BROWSER": False, "SMTP_EMAIL": "me@example.com",
            "YOUR_MOBILE": "+91 90000 11111"}
    base.update(kw)
    return SimpleNamespace(**base)


def _pairs(n=3):
    out = []
    for i in range(n):
        name = ["Acme", "Beta", "Gamma", "Delta"][i]
        profile = {"domain": f"{name.lower()}.dev", "name": name, "ai_summary": {"one_liner": f"{name} builds infra tools"},
                   "relevant_jobs": [{"title": "DevOps Engineer"}]}
        rcpt = ({"email": f"asha@{name.lower()}.dev", "kind": "founder", "greeting_name": "Asha", "founder": "Asha Rao",
                 "reason": "founder's personal address"} if i == 0 else
                {"email": f"careers@{name.lower()}.dev", "kind": "company", "greeting_name": "", "founder": None,
                 "reason": "hiring inbox"})
        out.append((profile, rcpt))
    return out


def _body(company, greeting="Hi there,"):
    return (f"{greeting}\n\nI have been following {company} and how your infrastructure tooling helps small teams ship "
            "reliable services without a dedicated platform group. The focus on simple defaults stood out to me.\n\n"
            "Over the last two years I have run Kubernetes clusters on AWS, written Terraform modules and built "
            "GitHub Actions pipelines with Prometheus and Grafana monitoring, which maps closely to what you build.\n\n"
            "Would you be open to a short chat about whether there is a fit on your team? My resume is attached.")


def test_export_pack_writes_parts_and_manifest(tmp_path):
    from engine.research.outreach.assisted_batch import export_pack

    copied = []
    res = export_pack(_pairs(3), _candidate(), tmp_path, spam_words=["free"], copy_fn=lambda t: copied.append(t) or True)
    assert res["count"] == 3 and len(res["parts"]) == 2                     # batch size 2 → 2 parts
    part1 = Path(res["parts"][0]).read_text(encoding="utf-8")
    assert "id: acme.dev" in part1 and "id: beta.dev" in part1 and "gamma.dev" not in part1
    assert 'Start with "Hi Asha," exactly.' in part1
    assert "<company_material>" in part1 and "Return ONLY a JSON array" in part1
    # privacy: recipient addresses and the candidate's own contact details never go into the chat
    for secret in ("asha@acme.dev", "careers@beta.dev", "me@example.com", "90000"):
        assert secret not in part1
    assert copied == [part1]
    manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
    assert manifest["profile"] == "sidharth" and set(manifest["items"]) == {"acme.dev", "beta.dev", "gamma.dev"}
    assert manifest["items"]["acme.dev"]["email"] == "asha@acme.dev"


class _FakeStore:
    def __init__(self, docs=None):
        self.docs = docs or {}

    def get(self, domain):
        return self.docs.get(domain)

    def save(self, domain, **fields):
        self.docs.setdefault(domain, {}).update(fields)


def _export(tmp_path):
    from engine.research.outreach.assisted_batch import export_pack
    return export_pack(_pairs(4), _candidate(ASSISTED_BATCH_SIZE=10), tmp_path, spam_words=["free"], copy_fn=lambda t: True)


def test_import_pack_validates_and_saves(tmp_path):
    from engine.research.outreach.assisted_batch import import_pack

    res = _export(tmp_path)
    answer = "Here are your emails:\n```json\n" + json.dumps([
        {"id": "acme.dev", "subject": "Infra tooling at Acme and my DevOps work", "body": _body("Acme", "Hi Asha,")},
        {"id": "beta.dev", "subject": "DevOps interest at Beta", "body": _body("Beta") + " Call +91 98765 43210."},
        {"id": "evil.com", "subject": "Hello there friend", "body": _body("Evil")},
        {"id": "gamma.dev", "subject": "DevOps interest at Gamma", "body": _body("Gamma")},
    ]) + "\n```\nLet me know!"
    store = _FakeStore({"gamma.dev": {"status": "sent"}})
    out = import_pack(answer, res["manifest"], store, _candidate(), {}, spam_check=lambda t: {})
    assert out["saved"] == ["acme.dev"]
    assert out["rejected"][0][0] == "beta.dev" and "contains link/email/phone" in out["rejected"][0][1]
    assert out["ignored"] == ["evil.com"]                    # a pasted answer can't add new recipients
    assert out["already_done"] == ["gamma.dev"]              # never re-emailed
    assert out["missing"] == ["delta.dev"]
    saved = store.docs["acme.dev"]
    assert saved["status"] == "drafted" and saved["candidate_profile"] == "sidharth" and saved["source"] == "assisted"
    assert saved["email"] == "asha@acme.dev" and "won't follow up" in saved["body"]    # opt-out line added


def test_import_refuses_other_profile_and_old_packs(tmp_path):
    from engine.research.outreach.assisted_batch import import_pack

    res = _export(tmp_path)
    with pytest.raises(ValueError, match="made for profile 'sidharth'"):
        import_pack("[]", res["manifest"], _FakeStore(), _candidate(PROFILE_NAME="sakshi"), {})
    manifest = json.loads(Path(res["manifest"]).read_text(encoding="utf-8"))
    manifest["created_at"] = (datetime.now(UTC) - timedelta(days=30)).isoformat()
    Path(res["manifest"]).write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="older than"):
        import_pack("[]", res["manifest"], _FakeStore(), _candidate(), {})


@pytest.mark.parametrize("raw, n", [
    ('[{"id": "a", "subject": "s", "body": "b"}]', 1),
    ('{"id": "a", "subject": "s", "body": "b"}', 1),
    ('{"emails": [{"id": "a"}, {"id": "b"}]}', 2),
    ("not json at all", 0),
])
def test_parse_pack_answer_shapes(raw, n):
    from engine.research.outreach.assisted_batch import parse_pack_answer
    assert len(parse_pack_answer(raw)) == n


def test_imported_drafts_are_reused_by_the_normal_send_step(tmp_path):
    """An imported draft must look exactly like a dry-run draft to _reusable() (same address + profile, fresh)."""
    from engine.research.outreach.assisted_batch import import_pack
    from engine.research.outreach.pipeline import _reusable

    res = _export(tmp_path)
    answer = json.dumps([{"id": "acme.dev", "subject": "Infra tooling at Acme and my DevOps work",
                          "body": _body("Acme", "Hi Asha,")}])
    store = _FakeStore()
    import_pack(answer, res["manifest"], store, _candidate(), {}, spam_check=lambda t: {})
    assert _reusable(store.get("acme.dev"), {"email": "asha@acme.dev"}, "sidharth")
    assert not _reusable(store.get("acme.dev"), {"email": "asha@acme.dev"}, "sidharth_fullstack")


def test_x_radar_answers_may_quote_the_posts_links_and_emails():
    import json as _json

    from engine.ai.providers import assisted as asst
    answer = _json.dumps({"results": [{"id": "1", "job": {"apply_urls": ["https://acme.example/jobs/1"],
                                                          "contact_emails": ["jobs@acme.example"]}}]})
    assert asst.check_answer(asst.clean_answer("```json\n" + answer + "\n```", "radar"), "radar") == []
    assert asst.check_answer(answer, "outreach")                       # outreach drafts still may not
    assert asst.check_answer('{"results": [{"why": "AKIA' + "A" * 16 + '"}]}', "radar") == [
        "contains a secret / credential"]
    assert asst.check_answer("not json", "radar")


def test_ai_assisted_on_an_x_command_covers_x_radar(monkeypatch):
    from engine.core.config import Config
    from personal.x.config import use_assisted_for_radar
    monkeypatch.setattr(Config, "ASSISTED_FOR", {"email", "outreach"})
    monkeypatch.setattr(Config, "AI_PROVIDERS", ["gemini"])
    assert not use_assisted_for_radar() and "radar" not in Config.ASSISTED_FOR
    monkeypatch.setattr(Config, "AI_PROVIDERS", ["assisted"])
    assert use_assisted_for_radar() and {"email", "outreach", "radar"} == Config.ASSISTED_FOR
