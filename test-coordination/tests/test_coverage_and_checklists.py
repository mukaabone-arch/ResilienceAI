"""Coverage dashboard, the checklist importer and owning teams."""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import Workbook
from sqlalchemy import text

from app.db import worker_engine
from app.services.coverage import add_months

NOW = datetime.now(timezone.utc)


# ---------------------------------------------------------------------------------------------------- coverage
@pytest.fixture(scope="module")
def cov(as_, seeded):
    ids = seeded["A"]
    tag = uuid.uuid4().hex[:4].upper()
    pm, tm = as_("arjun.pm"), as_("meera.tm")
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Coverage {tag}", "programme_code": f"CV{tag}",
                                                          "financial_year": "FY2036", "start_date": "2035-04-01", "end_date": "2036-03-31"}).json()
    svcs, made = {}, []
    with worker_engine().begin() as c:
        for key, crit in (("S1", "Critical"), ("S2", "Critical"), ("S3", "Critical"), ("S4", "High"), ("S5", "High"),
                          ("S6", "High"), ("S7", "Medium"), ("S8", "Critical")):
            sid = uuid.uuid4()
            c.execute(text("INSERT INTO business_services (id, tenant_id, code, name, criticality) VALUES (:i, :t, :c, :n, :k)"),
                      {"i": sid, "t": ids["tenant"], "c": f"{key}{tag}", "n": f"Service {key} {tag}", "k": crit})
            svcs[key] = sid

    def test(svc, *, closed_months_ago=None, outcome="Successful", planned_in_days=None):
        start = NOW + timedelta(days=30)
        e = pm.post("/test-events", expect=201, json={
            "programme_id": prog["id"], "title": f"Test of {svc}", "category": "Database", "criticality": "High",
            "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
            "test_manager_user_id": str(ids["meera.tm"]), "business_service_ids": [str(svcs[svc])]}).json()
        made.append(e["id"])
        with worker_engine().begin() as c:
            if closed_months_ago is not None:
                end = add_months(NOW, -closed_months_ago)
                c.execute(text("UPDATE test_events SET lifecycle_status = 'Closed', outcome = :o, planned_start_at = :s, "
                               "planned_end_at = :e, actual_start_at = :s, actual_end_at = :e WHERE id = :i"),
                          {"o": outcome, "s": end - timedelta(hours=4), "e": end, "i": e["id"]})
            elif planned_in_days is not None:
                s = NOW + timedelta(days=planned_in_days)
                c.execute(text("UPDATE test_events SET planned_start_at = :s, planned_end_at = :e WHERE id = :i"),
                          {"s": s, "e": s + timedelta(hours=4), "i": e["id"]})
        return e

    s1 = test("S1", closed_months_ago=2)
    test("S2", closed_months_ago=5)
    test("S3", closed_months_ago=5)
    test("S3", planned_in_days=14)
    test("S4", closed_months_ago=14)
    test("S5", planned_in_days=20)
    test("S7", closed_months_ago=40)
    test("S8", closed_months_ago=8)
    test("S8", closed_months_ago=1, outcome="Failed")
    with worker_engine().begin() as c:
        c.execute(text("INSERT INTO test_measurements (tenant_id, event_id, measurement_type, target_value, target_unit, "
                       "actual_value, unit, result_status) VALUES (:t, :e, 'RTO', 60, 'minutes', 45, 'minutes', 'Met'), "
                       "(:t, :e, 'RPO', 15, 'minutes', 20, 'minutes', 'Not Met')"), {"t": ids["tenant"], "e": s1["id"]})
    yield {"svcs": svcs, "tm": tm}
    with worker_engine().begin() as c:                  # stand-ins, not real closures: keep them out of other tests
        c.execute(text("DELETE FROM coverage_policies WHERE tenant_id = :t"), {"t": ids["tenant"]})
        c.execute(text("UPDATE test_events SET lifecycle_status = 'Cancelled', outcome = 'Cancelled' WHERE id = ANY(:i)"),
                  {"i": made})


def rows_by_key(data, svcs):
    by_id = {r["service_id"]: r for r in data["services"]}
    return {k: by_id[str(v)] for k, v in svcs.items()}


def test_no_policy_until_the_bank_sets_one(as_, cov):
    d = as_("rohan.risk").get("/coverage", expect=200).json()
    assert not d["policy_set"] and not d["can_edit_policy"]
    r = rows_by_key(d, cov["svcs"])
    assert {x["status"] for x in r.values()} == {"No policy"}
    as_("ext.vendor").get("/coverage", expect=403)
    as_("meera.tm").put("/coverage/policies", expect=403, json={"items": [{"criticality": "Critical", "frequency_months": 6}]})


def test_statuses_against_the_policy(as_, cov):
    pm = as_("arjun.pm")
    pm.put("/coverage/policies", expect=422, json={"items": [{"criticality": "Critical", "frequency_months": 6},
                                                             {"criticality": "Critical", "frequency_months": 3}]})
    pol = pm.put("/coverage/policies", expect=200, json={"items": [{"criticality": "Critical", "frequency_months": 6},
                                                                   {"criticality": "High", "frequency_months": 12, "due_soon_days": 45}]}).json()
    assert {p["criticality"]: p["frequency_months"] for p in pol} == {"Critical": 6, "High": 12}
    d = as_("meera.tm").get("/coverage", expect=200).json()
    r = rows_by_key(d, cov["svcs"])
    assert r["S1"]["status"] == "Covered" and r["S1"]["targets"] == {"RTO": "Met", "RPO": "Not Met"}
    assert r["S2"]["status"] == "Due soon" and 0 < r["S2"]["days_to_due"] <= 60
    assert r["S3"]["status"] == "Planned" and r["S3"]["next_test"]
    assert r["S4"]["status"] == "Overdue" and r["S4"]["days_to_due"] < 0
    assert r["S5"]["status"] == "Planned" and r["S5"]["never_passed"]
    assert r["S6"]["status"] == "Never tested"
    assert r["S7"]["status"] == "No policy" and r["S7"]["last_test"]
    # A failed test doesn't count: the last pass is 8 months old
    assert r["S8"]["status"] == "Overdue" and r["S8"]["last_test"]["outcome"] == "Failed" and r["S8"]["last_pass"]
    order = [x["service_id"] for x in d["services"]]
    assert order.index(str(cov["svcs"]["S4"])) < order.index(str(cov["svcs"]["S1"]))      # worst first
    assert d["counts"]["Overdue"] >= 2
    # Removing a rule
    pm.put("/coverage/policies", expect=200, json={"items": [{"criticality": "High", "frequency_months": None}]})
    r = rows_by_key(as_("arjun.pm").get("/coverage", expect=200).json(), cov["svcs"])
    assert r["S4"]["status"] == "No policy" and r["S1"]["status"] == "Covered"


# ---------------------------------------------------------------------------------------------------- checklists
@pytest.fixture(scope="module")
def chk(as_, seeded):
    ids = seeded["A"]
    tag = uuid.uuid4().hex[:4]
    pm, tm = as_("arjun.pm"), as_("meera.tm")
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Checklist {tag}", "programme_code": f"CK{tag}",
                                                          "financial_year": "FY2037", "start_date": "2036-04-01", "end_date": "2037-03-31"}).json()
    start = NOW + timedelta(days=10)
    e = pm.post("/test-events", expect=201, json={
        "programme_id": prog["id"], "title": "Checklist test", "category": "Database", "criticality": "High",
        "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
        "test_manager_user_id": str(ids["meera.tm"])}).json()
    tm.post(f"/test-events/{e['id']}/readiness-items", expect=201, json={"title": "Backups verified"})
    with worker_engine().begin() as c:
        email = c.execute(text("SELECT email FROM users WHERE id = :u"), {"u": ids["kiran.net"]}).scalar()
    return {"ev": e, "ids": ids, "kiran_email": email}


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def checklist(email):
    return xlsx([
        ["Bank DR readiness checklist FY27"],                                        # a title row above the header
        ["Ref", "Phase", "Checklist item", "Owning team", "Owner", "Mandatory", "Evidence", "Approver"],
        ["DR-01", "Infrastructure", "DR site capacity reserved", "Infrastructure and Network", "", "Yes", "Yes", "x"],
        ["DR-02", "Network", "Firewall rules replicated to DR", "", email, "No", "", ""],
        ["DR-03", "Database", "Standby lag under 5 minutes", "Database Engineering", "", "maybe", "Y", ""],
        ["DR-04", "Vendor", "Vendor engineer on call", "Vendors", "", "", "", ""],
        ["DR-05", "", "", "Infrastructure and Network", "", "Yes", "", ""],
        ["DR-06", "Infrastructure", "DR site capacity reserved", "", "", "", "", ""],
        ["DR-07", "", "backups verified", "", "", "", "", ""],
    ])


def test_preview_then_import(as_, chk):
    tm = as_("meera.tm")
    eid = chk["ev"]["id"]
    data = checklist(chk["kiran_email"])
    f = {"file": ("checklist.xlsx", data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    as_("rahul.dba").post(f"/test-events/{eid}/readiness-import/preview", expect=404, files=f)   # not part of the test
    p = tm.post(f"/test-events/{eid}/readiness-import/preview", expect=200, files=f).json()
    assert p["header_row"] == 2 and p["columns"]["title"] == "Checklist item" and p["ignored_columns"] == ["Approver"]
    assert p["counts"] == {"add": 4, "skip": 2, "error": 1}
    rows = {r["reference"]: r for r in p["rows"]}
    assert rows["DR-01"]["team"] == "Infrastructure and Network" and rows["DR-01"]["owner"]          # the team lead
    assert rows["DR-02"]["owner_user_id"] == str(chk["ids"]["kiran.net"]) and not rows["DR-02"]["is_mandatory"]
    assert rows["DR-03"]["is_mandatory"] and rows["DR-03"]["evidence_required"] and "maybe" in rows["DR-03"]["notes"][0]
    assert rows["DR-04"]["team_id"] is None and "No team called" in rows["DR-04"]["notes"][0]
    assert rows["DR-05"]["action"] == "error" and rows["DR-06"]["action"] == "skip" and rows["DR-07"]["action"] == "skip"
    items = tm.get(f"/test-events/{eid}/readiness", expect=200).json()["items"]
    assert len(items) == 1                                                              # preview writes nothing
    out = tm.post(f"/test-events/{eid}/readiness-import", expect=201, files=f).json()
    assert out["added"] == 4
    items = {i["reference"]: i for i in tm.get(f"/test-events/{eid}/readiness", expect=200).json()["items"] if i["reference"]}
    assert items["DR-01"]["owning_team_name"] == "Infrastructure and Network" and items["DR-01"]["source"] == "Import"
    assert items["DR-01"]["category"] == "Infrastructure" and items["DR-01"]["owner_name"]
    # Importing the same file again adds nothing
    again = tm.post(f"/test-events/{eid}/readiness-import", expect=201, files=f).json()
    assert again["added"] == 0 and again["skip"] == 6


def test_csv_and_bad_files(as_, chk):
    tm = as_("meera.tm")
    eid = chk["ev"]["id"]
    csv = "Item;Team;Mandatory\nDR runbook reviewed;Business Validation;yes\n".encode()
    out = tm.post(f"/test-events/{eid}/readiness-import", expect=201, files={"file": ("list.csv", csv, "text/csv")}).json()
    assert out["added"] == 1
    tm.post(f"/test-events/{eid}/readiness-import/preview", expect=422, files={"file": ("x.csv", b"Name,Date\na,b\n", "text/csv")})
    tm.post(f"/test-events/{eid}/readiness-import/preview", expect=422, files={"file": ("x.xls", b"\xd0\xcf\x11\xe0", "application/vnd.ms-excel")})
    tm.post(f"/test-events/{eid}/readiness-import/preview", expect=422, files={"file": ("x.csv", b"", "text/csv")})
    t = tm.get("/readiness-import/template.csv", expect=200).text
    assert t.startswith("Ref,Category,Condition")


def test_change_owner(as_, chk):
    tm = as_("meera.tm")
    eid = chk["ev"]["id"]
    ids = chk["ids"]
    items = {i["reference"]: i for i in tm.get(f"/test-events/{eid}/readiness", expect=200).json()["items"] if i["reference"]}
    dr1 = items["DR-01"]                                                   # Infrastructure and Network, lead Anita
    assert dr1["owner_user_id"] == str(ids["anita.infra"])
    # The team lead hands it to a team member
    as_("rahul.dba").put(f"/test-readiness-items/{dr1['id']}/owner", expect=404, json={"owner_user_id": str(ids["rahul.dba"])})
    as_("anita.infra").put(f"/test-readiness-items/{dr1['id']}/owner", expect=422, json={"owner_user_id": str(ids["rahul.dba"])})
    r = as_("anita.infra").put(f"/test-readiness-items/{dr1['id']}/owner", expect=200,
                               json={"owner_user_id": str(ids["kiran.net"]), "reason": "Kiran runs the DR racks"}).json()
    assert r["owner_user_id"] == str(ids["kiran.net"])
    # The test manager moves it to another team: its lead takes it
    r = tm.put(f"/test-readiness-items/{dr1['id']}/owner", expect=200,
               json={"owning_team_id": str(ids["team_db"]), "set_team": True, "reason": "Storage sits with the DBAs"}).json()
    assert r["owning_team_id"] == str(ids["team_db"]) and r["owner_user_id"] == str(ids["sana.lead"])
    tm.put(f"/test-readiness-items/{dr1['id']}/owner", expect=409, json={"owning_team_id": str(ids["team_db"]), "set_team": True})
    with worker_engine().begin() as c:
        assert c.execute(text("SELECT count(*) FROM test_event_audit WHERE entity_id = :i AND action = 'readiness.owner_changed'"),
                         {"i": dr1["id"]}).scalar() == 2


def test_template_names_an_owning_team(as_, seeded):
    ids = seeded["A"]
    pm = as_("arjun.pm")
    tag = uuid.uuid4().hex[:4]
    tpl = pm.post("/test-templates", expect=201, json={
        "template_key": f"team-{tag}", "name": f"Team template {tag}", "category": "Database", "default_duration": 240,
        "definition": {"activities": [{"code": "A1", "title": "Fail over"}],
                       "readiness_items": [{"title": "Standby healthy", "owning_team": "database engineering",
                                            "category": "Database", "reference": "T-01"}]}}).json()
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Tpl {tag}", "programme_code": f"TP{tag}",
                                                          "financial_year": "FY2038", "start_date": "2037-04-01", "end_date": "2038-03-31"}).json()
    start = NOW + timedelta(days=12)
    e = pm.post("/test-events", expect=201, json={
        "programme_id": prog["id"], "template_id": tpl["id"], "title": "From template", "category": "Database",
        "criticality": "Medium", "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
        "test_manager_user_id": str(ids["meera.tm"])}).json()
    item = as_("meera.tm").get(f"/test-events/{e['id']}/readiness", expect=200).json()["items"][0]
    assert item["owning_team_name"] == "Database Engineering" and item["owner_user_id"] == str(ids["sana.lead"])
    assert item["source"] == "Template" and item["reference"] == "T-01"
