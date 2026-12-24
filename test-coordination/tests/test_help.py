"""Help articles and Ask ResilienceAI."""
from __future__ import annotations

import json
import re
from dataclasses import replace

import httpx
import pytest
from sqlalchemy import text

from app import config
from app.db import worker_engine
from app.services import help as helpsvc

# Questions people really ask, and the article that must come first
QUESTIONS = [
    ("How do I import my existing checklist from Excel?", "readiness"),
    ("How do I upload tests for 100 applications from Excel?", "import-programme"),
    ("What happens if a test manager leaves the bank?", "handover"),
    ("How do I upload the offline pack after the system was down?", "offline-progress"),
    ("Who is the business owner of an application?", "applications"),
    ("who can approve the go decision", "go-decision"),
    ("Can a test manager approve their own test?", "go-decision"),
    ("How do I give someone access through Entra?", "grant-access"),
    ("what does mobilising mean", "stages"),
    ("my runbook failed in ansible what now", "runbooks"),
    ("Ansible is down, how do I finish the step manually?", "runbooks"),
    ("how to download the offline pack as excel", "offline-pack"),
    ("why can't I save anything, it says read-only", "standby-site"),
    ("microsoft sign-in is down and I cannot log in", "break-glass"),
    ("how do I switch from automated to manual mode", "execution-mode"),
    ("which services are overdue for testing", "coverage"),
    ("how often must critical services be tested", "coverage-policy"),
    ("how do I close a test", "close-test"),
    ("how do I report a blocker on my activity", "update-activity"),
    ("upload a screenshot as evidence", "evidence"),
    ("raise a finding", "issues"),
    ("create a quarterly recurring test", "create-test"),
    ("add a team to my test", "add-people"),
    ("where do I accept an invitation", "my-work"),
    ("give the examiner the audit pack", "reports-audit"),
    ("add my mobile number", "phone-number"),
    ("pause the live test", "run-live"),
    ("how do I make DB-02 wait for NW-01", "activities"),
    ("set what an activity depends on", "activities"),
]


def test_every_article_is_well_formed():
    lib = helpsvc.library()
    assert len(lib["articles"]) >= 25
    for a in lib["articles"]:
        assert a["section"] in helpsvc.SECTIONS, a["id"]
        assert a["summary"] and a["keywords"] and a["body"], a["id"]
        assert all(r in helpsvc.ROLE_NAMES for r in a["roles"]), a["id"]
        assert all(x in lib["by_id"] for x in a["links"]), f"{a['id']} links to a missing article"


# Questions the help doesn't cover, though some share a word with an article
OFF_TOPIC = ["who does the CEO reports in the organization", "report a bug in my laptop", "who approves my leave request",
             "what's the weather in Paris tomorrow", "reset my laptop password", "what is the org chart",
             "book a meeting room for the test", "who is the CEO"]


@pytest.mark.parametrize("question,expected", QUESTIONS)
def test_questions_find_the_right_article(question, expected):
    hits = helpsvc.search(question)
    assert hits and hits[0][1]["id"] == expected, [(round(s, 1), a["id"]) for s, a in hits]
    assert hits[0][0] >= helpsvc.MIN_SCORE and helpsvc.coverage(question) >= helpsvc.MIN_COVERAGE


@pytest.mark.parametrize("question", OFF_TOPIC)
def test_off_topic_questions_are_not_answered(as_, question):
    r = as_("arjun.pm").post("/help/ask", expect=200, json={"question": question, "page": "/help"}).json()
    assert not r["answered"] and "couldn't find" in r["answer"]


def test_us_and_uk_spellings_match():
    assert helpsvc.tokens("organization authorize") == helpsvc.tokens("organisation authorise")


def test_articles_and_article(as_):
    lib = as_("ext.vendor").get("/help/articles", expect=200).json()
    by = {a["id"]: a for a in lib["articles"]}
    assert lib["sections"][0] == "Getting started"
    assert by["update-activity"]["for_you"] and not by["execution-mode"]["for_you"]
    a = as_("meera.tm").get("/help/articles/create-test", expect=200).json()
    assert "New test" in a["body"] and {"id": "readiness", "title": "Set readiness conditions"} in a["related"]
    assert "Test manager" in a["role_names"]
    as_("meera.tm").get("/help/articles/nope", expect=404)


def test_ask_answers_from_the_articles_and_logs_it(as_):
    r = as_("rahul.dba").post("/help/ask", expect=200, json={"question": "who can approve the go decision?", "page": "/tests/x"}).json()
    assert r["answered"] and r["provider"] == "rules" and r["sources"][0]["id"] == "go-decision"
    assert "Who can decide" in r["answer"] and "segregation" in r["answer"]
    assert "usually done by" in r["answer"]                      # a technical stakeholder can't record it themselves
    as_("rahul.dba").put(f"/help/questions/{r['id']}/feedback", expect=200, json={"helpful": True})
    as_("meera.tm").put(f"/help/questions/{r['id']}/feedback", expect=404, json={"helpful": False})     # only the person who asked

    miss = as_("rahul.dba").post("/help/ask", expect=200, json={"question": "what's the weather in Paris tomorrow"}).json()
    assert not miss["answered"] and "couldn't find" in miss["answer"]
    as_("rahul.dba").post("/help/ask", expect=422, json={"question": "?"})
    for off_topic in ("how do I bake a cake", "reset my laptop password"):
        assert not as_("rahul.dba").post("/help/ask", expect=200, json={"question": off_topic}).json()["answered"]
    code = as_("rahul.dba").post("/help/ask", expect=200, json={"question": "what stage is BANK-DR-2026-001 at"}).json()
    assert code["answer"].startswith("I can't see test data")

    as_("rahul.dba").get("/help/questions", expect=403)
    seen = as_("priya.admin").get("/help/questions", expect=200).json()
    assert "what's the weather in Paris tomorrow" in [q["question"] for q in seen["needs_attention"]]
    assert seen["totals"]["unanswered"] >= 1 and seen["totals"]["helpful"] >= 1


def _model(reply: str, status: int = 200, seen: list | None = None):
    def handle(req: httpx.Request):
        body = json.loads(req.content)
        if seen is not None:
            seen.append(body)
        q = body["messages"][0]["content"].split("Question:")[-1]
        token = (re.findall(r"Person [A-Z0-9]+", q) or ["Person A"])[0]   # the model sees only the placeholder
        if status != 200:
            return httpx.Response(status, json={"error": {"type": "api_error", "message": "overloaded"}})
        return httpx.Response(200, json={"content": [{"type": "text", "text": reply.replace("{person}", token)}],
                                         "stop_reason": "end_turn"})
    return httpx.MockTransport(handle)


@pytest.fixture
def ai_on(monkeypatch):
    monkeypatch.setattr(helpsvc, "settings", replace(config.settings, ai_provider="anthropic", anthropic_api_key="test-key"))


def _ask(as_, monkeypatch, transport, question):
    real = helpsvc.ask
    monkeypatch.setattr(helpsvc, "ask", lambda ctx, q, page=None, transport=None, _t=transport: real(ctx, q, page, transport=_t))
    return as_("meera.tm").post("/help/ask", expect=200, json={"question": question}).json()


def test_ask_with_the_model(as_, ai_on, monkeypatch):
    seen: list = []
    reply = ("1. Open **Readiness and go** and choose **Import checklist**.\n2. Check the preview, then **Import**.\n"
             "Rahul Das can help.\n\nSources: [readiness]")
    r = _ask(as_, monkeypatch, _model(reply.replace("Rahul Das", "{person}"), seen=seen),
             "How do I import my checklist? Rahul Das sent it.")
    assert r["provider"] == "anthropic" and "**Import checklist**" in r["answer"] and "Sources:" not in r["answer"]
    assert "Rahul Das can help" in r["answer"]                               # placeholder restored
    sent = seen[0]["messages"][0]["content"]
    assert "Rahul Das" not in sent and re.search(r"Person [A-Z0-9]+ sent it", sent) and '<article id="readiness"' in sent
    assert "roles: Test manager" in sent


@pytest.mark.parametrize("reply,status,why", [
    ("Do it.\n\nSources: [made-up]", 200, "cited articles it wasn't given"),
    ("See https://evil.example\n\nSources: [readiness]", 200, "web address"),
    ("", 500, "model call failed (500"),
])
def test_model_answers_are_checked(as_, ai_on, monkeypatch, reply, status, why):
    r = _ask(as_, monkeypatch, _model(reply, status), "How do I import my checklist?")
    assert r["provider"] == "rules" and r["answer"].startswith("From **Set readiness conditions**")
    with worker_engine().begin() as c:
        got = c.execute(text("SELECT fallback_reason FROM help_questions WHERE id = :i"), {"i": r["id"]}).scalar()
    assert why in got


def test_ask_works_on_a_read_only_site_without_storing(as_, monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, read_only="on", site_name="Standby", site_role="standby"))
    with worker_engine().begin() as c:
        before = c.execute(text("SELECT count(*) FROM help_questions")).scalar()
    r = as_("meera.tm").post("/help/ask", expect=200, json={"question": "how do I download the offline pack"}).json()
    assert r["answered"] and r["id"] is None
    with worker_engine().begin() as c:
        assert c.execute(text("SELECT count(*) FROM help_questions")).scalar() == before
    as_("meera.tm").get("/help/articles/standby-site", expect=200)
