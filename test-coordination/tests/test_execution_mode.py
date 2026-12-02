"""Execution mode: Manual / Assisted / Automated, governed changes, lower ceilings, go-live freeze, manual fallback."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.db import worker_engine
from app.services import aap, automation, storage
from scripts.automation import create_aap
from scripts.fake_aap import FakeAAP

PDF = b"%PDF-1.4\n% manual evidence\n" + b"1" * 2048


class Clock:
    def __init__(self):
        self.t = 1_900_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture(scope="module", autouse=True)
def env(tmp_path_factory):
    store = storage.LocalStore(str(tmp_path_factory.mktemp("execution")))
    original = storage.store
    storage.store = lambda: store
    old = os.environ.get("AAP_TOKEN")
    os.environ["AAP_TOKEN"] = "dev-aap-token"
    yield
    storage.store = original
    if old is None:
        os.environ.pop("AAP_TOKEN", None)


@pytest.fixture(scope="module")
def clock():
    return Clock()


@pytest.fixture(scope="module")
def fake(clock):
    f = FakeAAP(step_seconds=10, clock=clock)
    aap.TRANSPORT = f.transport()
    yield f
    aap.TRANSPORT = None


@pytest.fixture(scope="module", autouse=True)
def fresh_mode(seeded):
    """Start with the organisation not set up, and leave it that way (other files expect the default, Assisted)."""
    clear = text("UPDATE execution_mode_changes SET status = 'Superseded' WHERE tenant_id = :t AND status IN ('InForce', 'Proposed')")
    tid = seeded["A"]["tenant"]
    with worker_engine().begin() as c:
        c.execute(clear, {"t": tid})
        c.execute(text("UPDATE business_services SET execution_mode = NULL WHERE tenant_id = :t"), {"t": tid})
    yield
    with worker_engine().begin() as c:
        c.execute(clear, {"t": tid})
        c.execute(text("UPDATE business_services SET execution_mode = NULL WHERE tenant_id = :t"), {"t": tid})


@pytest.fixture(scope="module")
def world(as_, seeded, fake):
    ids = seeded["A"]
    tag = uuid.uuid4().hex[:4]
    with worker_engine().begin() as c:
        iid, _ = create_aap(c, ids["tenant"], f"Mode AAP {tag}", "https://aap.bank.example/api/v2", "AAP_TOKEN")
    pm, tm = as_("arjun.pm"), as_("meera.tm")
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Mode {tag}", "programme_code": f"MD{tag}",
                                                          "financial_year": "FY2035", "start_date": "2034-04-01", "end_date": "2035-03-31"}).json()

    def make(title, service=None):
        start = datetime.now(timezone.utc) + timedelta(days=3)
        body = {"programme_id": prog["id"], "title": title, "category": "Database", "criticality": "Medium",
                "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
                "test_manager_user_id": str(ids["meera.tm"])}
        if service:
            body["business_service_ids"] = [str(service)]
        e = pm.post("/test-events", expect=201, json=body).json()
        tm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "submit"})
        pm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "approve_plan"})
        st = tm.post(f"/test-events/{e['id']}/stakeholders", expect=201, json={"user_id": str(ids["rahul.dba"]), "event_role": "x"}).json()[0]
        tm.post(f"/test-events/{e['id']}/transitions", expect=200, json={"action": "begin_readiness"})
        acts = {code: tm.post(f"/test-events/{e['id']}/activities", expect=201, json={
            "activity_code": code, "title": f"Step {code}", "stakeholder_id": st["id"]}).json() for code in ("RB-1", "RB-2", "MAN-1")}
        for code, tpl in (("RB-1", 12), ("RB-2", 14)):
            tm.put(f"/test-activities/{acts[code]['id']}/runbook", expect=200,
                   json={"integration_id": str(iid), "job_template_id": tpl, "extra_vars": {"db_host": "x"} if tpl == 12 else {}})
        return e, acts
    e, acts = make("Mode test")
    return {"iid": str(iid), "ev": e, "acts": acts, "make": make, "ids": ids, "tenant": ids["tenant"]}


def mode_of(as_, ev):
    return as_("meera.tm").get(f"/test-events/{ev['id']}/execution-mode", expect=200).json()


def test_setup_first_run(as_, world):
    me = as_("priya.admin").get("/me", expect=200).json()
    assert me["setup_needed"] is True
    ov = as_("priya.admin").get("/execution-mode", expect=200).json()
    assert ov["mode"] == "Assisted" and not ov["set_up"] and ov["can_setup"]
    assert mode_of(as_, world["ev"])["mode"] == "Assisted"                 # the default until set up
    as_("meera.tm").post("/execution-mode/setup", expect=403, json={"mode": "Manual"})
    as_("ext.vendor").get("/execution-mode", expect=403)
    # Choosing Automated at setup: Assisted applies, and the CISO is asked
    out = as_("priya.admin").post("/execution-mode/setup", expect=200, json={"mode": "Automated", "reason": "We run Ansible"}).json()
    assert out["in_force"]["mode"] == "Assisted" and out["proposal"]["mode"] == "Automated"
    as_("priya.admin").post("/execution-mode/setup", expect=409, json={"mode": "Manual"})
    assert as_("priya.admin").get("/me", expect=200).json()["setup_needed"] is False
    # The CISO rejects it for now
    as_("nisha.mrc").post(f"/execution-mode/changes/{out['proposal']['id']}/decision", expect=403, json={"approve": True, "note": "x"})
    r = as_("vikas.ciso").post(f"/execution-mode/changes/{out['proposal']['id']}/decision", expect=200,
                               json={"approve": False, "note": "Not until the pilot ends"}).json()
    assert r["status"] == "Rejected"


def test_pull_back_to_manual_is_immediate_and_switches_runbooks_off(as_, world):
    rahul, tm = as_("rahul.dba"), as_("meera.tm")
    as_("nisha.mrc").post("/execution-mode/changes", expect=403, json={"mode": "Manual", "reason": "Committee wants manual"})
    r = as_("vikas.ciso").post("/execution-mode/changes", expect=201, json={"mode": "Manual", "reason": "Audit finding on Ansible access"}).json()
    assert r["applied"] == "now" and r["in_force"]["mode"] == "Manual"
    m = mode_of(as_, world["ev"])
    assert m["mode"] == "Manual" and m["source"] == "the organisation"
    err = rahul.post(f"/test-activities/{world['acts']['RB-1']['id']}/runbook/run", expect=409).json()["error"]
    assert "Manual" in err
    tm.put(f"/test-activities/{world['acts']['MAN-1']['id']}/runbook", expect=409,
           json={"integration_id": world["iid"], "job_template_id": 11})
    # The step is done by hand: a runbook step needs a note and evidence
    a = world["acts"]["RB-1"]["id"]
    rahul.patch(f"/test-activities/{a}", expect=200, json={"status": "In Progress"})
    assert "note" in rahul.patch(f"/test-activities/{a}", expect=422, json={"status": "Submitted"}).json()["error"]
    assert "evidence" in rahul.patch(f"/test-activities/{a}", expect=409,
                                     json={"status": "Submitted", "comment": "Forced the log switch by hand"}).json()["error"].lower()
    rahul.post(f"/test-activities/{a}/evidence/upload", expect=201, files={"file": ("manual.pdf", PDF, "application/pdf")},
               data={"evidence_type": "Report"})
    done = rahul.patch(f"/test-activities/{a}", expect=200, json={"status": "Submitted", "comment": "Forced the log switch by hand"}).json()
    assert done["completed_how"] == "ManualRunbookUnused" and done["completed_mode"] == "Manual"
    # A step without a runbook is plain manual
    m1 = world["acts"]["MAN-1"]["id"]
    rahul.patch(f"/test-activities/{m1}", expect=200, json={"status": "In Progress"})
    assert rahul.patch(f"/test-activities/{m1}", expect=200, json={"status": "Submitted"}).json()["completed_how"] == "Manual"


def test_more_automation_needs_the_ciso(as_, world):
    as_("vikas.ciso").post("/execution-mode/changes", expect=403, json={"mode": "Assisted", "reason": "CISO can't propose"})
    p = as_("nisha.mrc").post("/execution-mode/changes", expect=201, json={"mode": "Assisted", "reason": "Access review closed"}).json()
    assert p["applied"] == "after the CISO approves" and p["in_force"]["mode"] == "Manual"
    as_("priya.admin").post("/execution-mode/changes", expect=409, json={"mode": "Automated", "reason": "Second proposal"})
    assert mode_of(as_, world["ev"])["mode"] == "Manual"                   # nothing changes until approved
    as_("vikas.ciso").post(f"/execution-mode/changes/{p['proposal']['id']}/decision", expect=422, json={"approve": True, "note": " "})
    d = as_("vikas.ciso").post(f"/execution-mode/changes/{p['proposal']['id']}/decision", expect=200,
                               json={"approve": True, "note": "Review closed, evidence seen"}).json()
    assert d["status"] == "InForce" and mode_of(as_, world["ev"])["mode"] == "Assisted"
    # Nobody decides their own request: an administrator proposes, and is also... not the CISO
    p2 = as_("priya.admin").post("/execution-mode/changes", expect=201, json={"mode": "Automated", "reason": "Policy approved"}).json()
    as_("priya.admin").post(f"/execution-mode/changes/{p2['proposal']['id']}/decision", expect=403, json={"approve": True, "note": "x"})
    as_("priya.admin").post(f"/execution-mode/changes/{p2['proposal']['id']}/withdraw", expect=200)


def test_failed_run_then_manual_fallback(as_, world, clock, fake):
    rahul = as_("rahul.dba")
    a = world["acts"]["RB-2"]["id"]                                       # template 14 always fails
    run = rahul.post(f"/test-activities/{a}/runbook/run", expect=200).json()
    assert run["status"] == "Pending"
    rahul.patch(f"/test-activities/{a}", expect=409, json={"status": "Submitted", "comment": "Doing it by hand now"})  # still running
    for _ in range(6):
        clock.t += 40
        automation.sync_active(world["tenant"])
    rows = as_("meera.tm").get(f"/test-events/{world['ev']['id']}/activities", expect=200).json()
    assert next(x for x in rows if x["id"] == a)["status"] == "Blocked"
    rahul.post(f"/test-activities/{a}/evidence/upload", expect=201, files={"file": ("smoke.pdf", PDF + b"2", "application/pdf")},
               data={"evidence_type": "Report"})
    rahul.patch(f"/test-activities/{a}", expect=200, json={"status": "In Progress"})
    done = rahul.patch(f"/test-activities/{a}", expect=200,
                       json={"status": "Submitted", "comment": "Ran the smoke tests by hand from the runbook"}).json()
    assert done["completed_how"] == "ManualAfterFailedRun" and done["completed_mode"] == "Assisted"
    assert "Ran the smoke tests" in done["completed_note"]


def test_lower_ceilings_for_service_and_test(as_, world, seeded):
    tm = as_("meera.tm")
    svc = seeded["A"]["svc_cbs"]
    # A business service lower than the organisation (Assisted): only Manual
    e2, acts2 = world["make"]("Core banking test", service=svc)
    as_("meera.tm").put(f"/business-services/{svc}/execution-mode", expect=403, json={"mode": "Manual", "reason": "Regulator review"})
    as_("priya.admin").put(f"/business-services/{svc}/execution-mode", expect=422, json={"mode": "Assisted", "reason": "Same as org"})
    as_("priya.admin").put(f"/business-services/{svc}/execution-mode", expect=200, json={"mode": "Manual", "reason": "Regulator review"})
    m = mode_of(as_, e2)
    assert m["mode"] == "Manual" and "business service" in m["source"]
    as_("priya.admin").put(f"/business-services/{svc}/execution-mode", expect=403, json={"mode": None, "reason": "Lift it"})
    as_("vikas.ciso").put(f"/business-services/{svc}/execution-mode", expect=200, json={"mode": None, "reason": "Review complete"})
    assert mode_of(as_, e2)["mode"] == "Assisted"
    # The test manager lowers their own test at once, with a reason, and can lift it back before go-live
    tm.put(f"/test-events/{e2['id']}/execution-mode", expect=422, json={"mode": "Assisted", "reason": "Not lower"})
    r = tm.put(f"/test-events/{e2['id']}/execution-mode", expect=200, json={"mode": "Manual", "reason": "New DBA team this quarter"}).json()
    assert r["execution"]["mode"] == "Manual" and r["execution"]["source"] == "this test"
    as_("rahul.dba").put(f"/test-events/{e2['id']}/execution-mode", expect=403, json={"mode": "Manual", "reason": "Not mine"})
    as_("rahul.dba").post(f"/test-activities/{acts2['RB-1']['id']}/runbook/run", expect=409)
    v = mode_of(as_, e2)
    assert v["can_lift"] and v["test_reason"] == "New DBA team this quarter"
    tm.put(f"/test-events/{e2['id']}/execution-mode", expect=200, json={"mode": None, "reason": "Team trained"})
    assert mode_of(as_, e2)["mode"] == "Assisted"


def test_live_tests_keep_their_mode_unless_told(as_, world):
    e3, _ = world["make"]("Live test")
    with worker_engine().begin() as c:                                  # stand in for the go decision and start
        c.execute(text("UPDATE test_events SET lifecycle_status = 'Live', mode_at_go_live = 'Assisted' WHERE id = :i"), {"i": e3["id"]})
    # The organisation moves to Manual without touching live tests
    as_("vikas.ciso").post("/execution-mode/changes", expect=201, json={"mode": "Manual", "reason": "Incident in Ansible"})
    assert mode_of(as_, e3)["mode"] == "Assisted" and mode_of(as_, e3)["frozen"]
    assert mode_of(as_, world["ev"])["mode"] == "Manual"
    # A live test is lowered at once by its manager, but only the CISO or an administrator lifts it while live
    tm = as_("meera.tm")
    tm.put(f"/test-events/{e3['id']}/execution-mode", expect=200, json={"mode": "Manual", "reason": "Ansible incident"})
    tm.put(f"/test-events/{e3['id']}/execution-mode", expect=403, json={"mode": None, "reason": "Back"})
    as_("vikas.ciso").put(f"/test-events/{e3['id']}/execution-mode", expect=200, json={"mode": None, "reason": "Incident closed"})
    assert mode_of(as_, e3)["mode"] == "Assisted"
    # Applying a pull-back to live tests too
    p = as_("nisha.mrc").post("/execution-mode/changes", expect=201, json={"mode": "Assisted", "reason": "Incident closed"}).json()
    as_("vikas.ciso").post(f"/execution-mode/changes/{p['proposal']['id']}/decision", expect=200, json={"approve": True, "note": "Fixed"})
    as_("priya.admin").post("/execution-mode/changes", expect=201,
                            json={"mode": "Manual", "reason": "Second incident", "apply_to_live": True})
    assert mode_of(as_, e3)["mode"] == "Manual"
    with worker_engine().begin() as c:
        assert c.execute(text("SELECT count(*) FROM test_execution_logs WHERE event_id = :i AND message LIKE 'Execution mode for this live%'"),
                         {"i": e3["id"]}).scalar() == 1
    hist = as_("vikas.ciso").get("/execution-mode", expect=200).json()["history"]
    assert {h["status"] for h in hist} >= {"InForce", "Superseded", "Rejected", "Withdrawn"}
