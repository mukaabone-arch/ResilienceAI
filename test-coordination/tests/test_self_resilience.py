"""ResilienceAI's own resilience: the read-only standby site, and the offline pack."""
from __future__ import annotations

import io
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from pypdf import PdfReader
from sqlalchemy import text

from app import config
from app.db import worker_engine

NOW = datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def world(as_, seeded):
    ids = seeded["A"]
    tag = uuid.uuid4().hex[:4]
    pm, tm = as_("arjun.pm"), as_("meera.tm")
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Offline {tag}", "programme_code": f"OF{tag}",
                                                          "financial_year": "FY2039", "start_date": "2038-04-01", "end_date": "2039-03-31"}).json()
    start = NOW + timedelta(days=8)
    e = pm.post("/test-events", expect=201, json={
        "programme_id": prog["id"], "title": "Offline pack test", "category": "Database", "criticality": "High",
        "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
        "test_manager_user_id": str(ids["meera.tm"]), "rto_target_minutes": 120, "rpo_target_minutes": 15}).json()
    tm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "submit"})
    pm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "approve_plan"})
    st = {s: tm.post(f"/test-events/{e['id']}/stakeholders", expect=201, json={"user_id": str(ids[s]), "event_role": r}).json()[0]
          for s, r in (("rahul.dba", "DBA"), ("kiran.net", "Network"))}
    tm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "begin_readiness"})
    a1 = tm.post(f"/test-events/{e['id']}/activities", expect=201, json={"activity_code": "DB-02", "title": "Promote standby",
                                                                          "stakeholder_id": st["rahul.dba"]["id"]}).json()
    a2 = tm.post(f"/test-events/{e['id']}/activities", expect=201, json={"activity_code": "NW-01", "title": "Switch DNS",
                                                                          "stakeholder_id": st["kiran.net"]["id"]}).json()
    tm.post(f"/test-events/{e['id']}/dependencies", expect=201, json={"predecessor_activity_id": a2["id"], "successor_activity_id": a1["id"]})
    return {"ev": e, "ids": ids, "acts": (a1, a2)}


def test_offline_pack(as_, world):
    tm, ev = as_("meera.tm"), world["ev"]
    s = tm.get(f"/test-events/{ev['id']}/offline-pack/status", expect=200).json()
    assert s["last_download"] is None and "Rahul Das" in s["missing_phones"]
    as_("rahul.dba").put("/me/contact", expect=422, json={"phone": "call me"})
    assert as_("rahul.dba").put("/me/contact", expect=200, json={"phone": "+91 98200 12345"}).json()["phone"] == "+91 98200 12345"
    as_("ext.vendor").get(f"/test-events/{ev['id']}/offline-pack.pdf", expect=404)        # not part of the test
    r = tm.get(f"/test-events/{ev['id']}/offline-pack.pdf", expect=200)
    assert r.headers["content-type"] == "application/pdf"
    pages = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    assert "Offline pack" in pages and "+91 98200 12345" in pages and "Rahul Das" in pages
    assert pages.index("NW-01") < pages.index("DB-02")                     # the dependency runs first
    assert "RTO 120 minutes" in pages
    s = tm.get(f"/test-events/{ev['id']}/offline-pack/status", expect=200).json()
    assert s["last_download"]["by"] == "Meera Iyer" and s["last_download"]["up_to_date"]
    # The same pack as a workbook: one sheet per section, in the same order, and it counts as current too
    r = tm.get(f"/test-events/{ev['id']}/offline-pack.xlsx", expect=200)
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Test", "Contacts", "Sequence", "Readiness", "Milestones"]
    contacts = [[c.value for c in row] for row in wb["Contacts"].iter_rows(min_row=2)]
    assert ["+91 98200 12345"] == [row[3] for row in contacts if row[0] == "Rahul Das"]
    seq = wb["Sequence"]
    assert [c.value for c in seq[3]][-3:] == ["Done at", "Done by", "Notes"]
    assert [seq.cell(i, 2).value for i in (4, 5)] == ["NW-01", "DB-02"]
    facts = {row[0].value: row[1].value for row in wb["Test"].iter_rows(min_row=5) if row[0].value}
    assert facts["Recovery time objective (RTO)"] == "120 minutes" and isinstance(facts["Window starts"], datetime)
    last = tm.get(f"/test-events/{ev['id']}/offline-pack/status", expect=200).json()["last_download"]
    assert last["format"] == "xlsx" and last["up_to_date"]
    # The plan changes: the pack is out of date
    tm.post(f"/test-events/{ev['id']}/activities", expect=201, json={"activity_code": "APP-01", "title": "Start the app tier"})
    assert not tm.get(f"/test-events/{ev['id']}/offline-pack/status", expect=200).json()["last_download"]["up_to_date"]


def test_reminder_when_marked_ready(as_, world):
    tm, ev = as_("meera.tm"), world["ev"]
    it = tm.post(f"/test-events/{ev['id']}/readiness-items", expect=201, json={"title": "Change approved"}).json()
    tm.patch(f"/test-readiness-items/{it['id']}", expect=200, json={"status": "Ready"})
    tm.post(f"/test-events/{ev['id']}/transitions", expect=200, json={"action": "mark_ready"})
    with worker_engine().begin() as c:
        n = c.execute(text("SELECT count(*) FROM test_communications WHERE event_id = :e AND subject LIKE '%offline pack%'"),
                      {"e": ev["id"]}).scalar()
    assert n == 1


@pytest.fixture
def standby(monkeypatch):
    monkeypatch.setattr(config, "settings", replace(config.settings, read_only="on", site_name="Standby (Chennai)",
                                                    site_role="standby"))


def test_read_only_site_serves_reads_and_refuses_changes(as_, world, standby):
    tm, ev = as_("meera.tm"), world["ev"]
    me = tm.get("/me", expect=200).json()
    assert me["site"]["read_only"] and me["site"]["name"] == "Standby (Chennai)" and me["site"]["database"]["replica"] is False
    for path in ("/test-events", f"/test-events/{ev['id']}", f"/test-events/{ev['id']}/activities",
                 f"/test-events/{ev['id']}/readiness", f"/test-events/{ev['id']}/timeline", "/coverage",
                 f"/calendar?start={NOW.date()}&end={(NOW + timedelta(days=30)).date()}"):
        tm.get(path, expect=200)
    with worker_engine().begin() as c:
        before = c.execute(text("SELECT count(*) FROM test_event_audit")).scalar()
    r = tm.get(f"/test-events/{ev['id']}/offline-pack.pdf", expect=200)                # the reason a standby exists
    assert r.content.startswith(b"%PDF")
    assert tm.get(f"/test-events/{ev['id']}/offline-pack.xlsx", expect=200).content.startswith(b"PK")
    with worker_engine().begin() as c:
        assert c.execute(text("SELECT count(*) FROM test_event_audit")).scalar() == before   # logged, not stored
    err = tm.post(f"/test-events/{ev['id']}/activities", expect=503, json={"activity_code": "X-1", "title": "No"}).json()
    assert "read-only on this site (Standby (Chennai))" in err["error"] and err["details"] == ["read_only_site"]
    as_("rahul.dba").put("/me/contact", expect=503, json={"phone": "+91 1"})
    cfg = tm.get("/auth/config", expect=200).json()
    assert cfg["site"]["read_only"] and cfg["break_glass"] is False


def test_read_only_transactions_really_refuse_writes(seeded, standby):
    from app.db import tenant_transaction
    with pytest.raises(Exception) as exc:
        with tenant_transaction(seeded["A"]["tenant"]) as c:
            c.execute(text("UPDATE users SET phone = phone"))
    assert "read-only transaction" in str(exc.value)


def test_worker_and_health_on_a_standby(standby, monkeypatch, capsys):
    from scripts import worker
    monkeypatch.setattr(sys, "argv", ["worker", "--once"])
    called = []
    monkeypatch.setattr(worker, "one_pass", lambda: called.append(1))
    worker.main()
    assert not called and "read-only site" in capsys.readouterr().out
    from app.services import ops
    rep = ops.deep_status()
    checks = {c["check"]: c for c in rep["checks"]}
    assert checks["site"]["status"] == "ok" and "Read-only standby" in checks["site"]["message"]
    assert checks["worker"]["status"] == "ok"
    assert any("standby site runs with READ_ONLY=on" in p for p in config.check_production(
        replace(config.settings, app_env="production", read_only="off", site_role="standby")))


def test_every_simple_read_works_on_a_standby(as_, world, standby):
    """No read may write: on a replica it would fail. Sweep the read endpoints."""
    from app.main import app
    ev = world["ev"]["id"]
    skip = {"/api/v1/dev/directory", "/api/v1/ops/status"}
    paths = sorted({r.path for r in app.routes if "GET" in getattr(r, "methods", set()) and r.path.startswith("/api/v1/")
                    and r.path not in skip})
    failures = []
    for who in ("priya.admin", "meera.tm", "rohan.risk"):
        c = as_(who)
        for p in paths:
            if "{" in p and "{event_id}" not in p:
                continue
            url = p.replace("{event_id}", ev).removeprefix("/api/v1")
            if url.startswith("/calendar"):
                url += f"?start={NOW.date()}&end={(NOW + timedelta(days=30)).date()}"
            r = c.get(url)
            if r.status_code >= 500:
                failures.append(f"{who} {url} -> {r.status_code} {r.text[:160]}")
    assert not failures, "\n".join(failures)
