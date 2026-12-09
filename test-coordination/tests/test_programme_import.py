"""Programme workbook: applications, tests and activities from one Excel file; preview first, all or nothing."""
from __future__ import annotations

import io
import uuid
from datetime import datetime

import pytest
from openpyxl import Workbook, load_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def book(apps=None, tests=None, acts=None) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    if apps is not None:
        ws = wb.create_sheet("Applications")
        ws.append(["Code", "Name", "Criticality"])
        for r in apps:
            ws.append(r)
    if tests is not None:
        ws = wb.create_sheet("Tests")
        ws.append(["Test ref", "Title", "Category", "Criticality", "Applications", "Start", "End", "Duration (hours)",
                   "Time zone", "Test manager", "Description", "RTO (minutes)", "RPO (minutes)"])
        for r in tests:
            ws.append(r)
    if acts is not None:
        ws = wb.create_sheet("Activities")
        ws.append(["Test ref", "Activity code", "Activity", "Owner", "Category", "Priority", "Due (hours after start)",
                   "Due", "Depends on", "Mandatory", "Evidence required", "Description"])
        for r in acts:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture(scope="module")
def prog(as_):
    tag = uuid.uuid4().hex[:6].upper()
    p = as_("arjun.pm").post("/test-programmes", expect=201, json={
        "name": f"Bulk {tag}", "programme_code": f"BK{tag}", "financial_year": "FY2027",
        "start_date": "2027-04-01", "end_date": "2028-03-31"}).json()
    return {"id": p["id"], "tag": tag}


def send(who, prog, data, path="/programme-import/preview", expect=200, name="programme.xlsx"):
    return who.post(path, expect=expect, data={"programme_id": prog["id"]},
                    files={"file": (name, data, XLSX)}).json()


def test_preview_import_and_reimport(as_, prog):
    pm, tag = as_("arjun.pm"), prog["tag"]
    a1, a2 = f"A{tag}1", f"A{tag}2"
    data = book(
        apps=[[a1, "Treasury", "Critical"], [a2, "Cards", "High"], ["CBS", "Core Banking", "Critical"]],
        tests=[["T1", f"Treasury DR {tag}", "Application", "Critical", f"{a1}, CBS", datetime(2027, 6, 5, 22, 0),
                datetime(2027, 6, 6, 6, 0), None, "Asia/Kolkata", "meera.tm@bank.example", "Full day on DR", 240, 15],
               ["T2", f"Cards DR {tag}", "Application", "High", a2, "2027-07-10 23:00", None, 4, "Asia/Kolkata",
                "Vikram Rao", "", None, None]],
        acts=[["T1", "TR-01", "Check replication", "rahul.dba@bank.example", "Pre-checks", "Critical", 1, None, "", "Yes",
               "Yes", ""],
              ["T1", "TR-02", "Stop primary", "Rahul Das", "Switchover", "High", 2, None, "TR-01", "", "", ""],
              ["T1", "TR-03", "Start at DR", "anita.infra@bank.example", "Switchover", "High", 3.5, None, "TR-01, TR-02",
               "No", "", ""],
              ["T2", "CD-01", "Fail over cards switch", "", "", "", None, "2027-07-11 01:00", "", "", "", ""]])
    p = send(pm, prog, data)
    assert p["problems"] == 0, p
    assert p["counts"] == {"applications": {"add": 2, "update": 0, "skip": 1, "error": 0},
                           "tests": {"add": 2, "update": 0, "skip": 0, "error": 0},
                           "activities": {"add": 4, "update": 0, "skip": 0, "error": 0}}
    t2 = p["tests"][1]
    assert t2["end"].startswith("2027-07-11T03:00") and t2["manager"] == "Vikram Rao"
    tr3 = p["activities"][2]
    assert tr3["due"].startswith("2027-06-06T01:30") and tr3["is_mandatory"] is False
    assert any("invited" in n for n in p["activities"][0]["notes"])
    assert not any(t["title"] == f"Treasury DR {tag}" for t in pm.get(f"/test-events?q={tag}", expect=200).json())

    out = send(pm, prog, data, path="/programme-import", expect=201)
    assert out["added"] == {"applications": 2, "tests": 2, "activities": 4, "applications_updated": 0}
    assert len(out["tests"]) == 2
    evs = {e["title"]: e for e in pm.get(f"/test-events?q={tag}", expect=200).json()}
    t1 = evs[f"Treasury DR {tag}"]
    acts = {x["activity_code"]: x for x in pm.get(f"/test-events/{t1['id']}/activities", expect=200).json()}
    assert sorted(acts["TR-03"]["depends_on"]) == sorted([acts["TR-01"]["id"], acts["TR-02"]["id"]])
    assert acts["TR-01"]["evidence_required"] and acts["TR-01"]["priority"] == "Critical"
    people = {s["display_name"]: s for s in pm.get(f"/test-events/{t1['id']}/stakeholders", expect=200).json()}
    assert people["Rahul Das"]["event_role"] == "Activity owner" and "Anita Kulkarni" in people
    ov = pm.get(f"/test-events/{t1['id']}", expect=200).json()
    assert ov["test_manager_user_id"] and ov["rto_target_minutes"] == 240
    codes = {s["code"] for s in pm.get("/business-services", expect=200).json()}
    assert {a1, a2} <= codes

    again = send(pm, prog, data)
    assert again["changes"] == 0 and again["counts"]["tests"]["skip"] == 2 and again["counts"]["activities"]["skip"] == 4
    send(pm, prog, data, path="/programme-import", expect=422)

    # More activities for a test already registered, by its code
    more = book(acts=[[t1["event_code"], "TR-04", "Business check", "farah.biz@bank.example", "", "", 5, None, "TR-03",
                       "", "Yes", ""]])
    out = send(pm, prog, more, path="/programme-import", expect=201)
    assert out["added"]["activities"] == 1


def test_problems_block_the_import(as_, prog):
    pm, tag = as_("arjun.pm"), prog["tag"]
    data = book(
        tests=[["X1", f"Bad {tag}", "Space", "Critical", "NOPE", "next week", None, None, "Mars/Base", "nobody", "", "x", ""],
               ["X2", f"Good {tag}", "Database", "Low", "", "2027-08-01 22:00", "2027-08-01 21:00", None, "", "", "", "", ""],
               ["X2", f"Dup {tag}", "Database", "Low", "", "2027-08-02 22:00", None, 2, "", "", "", "", ""],
               ["X3", f"Loop {tag}", "Database", "Low", "", "2027-08-03 22:00", None, 2, "", "", "", "", ""]],
        acts=[["X3", "L-1", "One", "", "", "", None, None, "L-2", "", "", ""],
              ["X3", "L-2", "Two", "", "", "", None, None, "L-1", "", "", ""],
              ["X3", "L-3", "Three", "", "", "", None, None, "L-9", "", "", ""],
              ["X3", "L-3", "Three again", "", "", "Urgent", None, None, "", "", "", ""],
              ["ZZ", "Q-1", "Orphan", "", "", "", None, None, "", "", "", ""]])
    p = send(pm, prog, data)
    t = {(x["ref"], x["title"]): x for x in p["tests"]}
    bad = t[("X1", f"Bad {tag}")]["problems"]
    for words in ("Category", "Application NOPE", "Start 'next week'", "time zone", "Test manager", "RTO"):
        assert any(words in m for m in bad), (words, bad)
    assert any("after the start" in m for m in t[("X2", f"Good {tag}")]["problems"])
    assert any("used twice" in m for m in t[("X2", f"Dup {tag}")]["problems"])
    acts = p["activities"]
    assert any("loop" in m for m in acts[1]["problems"])
    assert any("L-9" in m for m in acts[2]["problems"])
    assert any("used twice" in m for m in acts[3]["problems"]) and any("Priority" in m for m in acts[3]["problems"])
    assert any("No test ZZ" in m for m in acts[4]["problems"])
    assert p["problems"] >= 7
    r = as_("arjun.pm").post("/programme-import", data={"programme_id": prog["id"]},
                             files={"file": ("p.xlsx", data, XLSX)})
    assert r.status_code == 422 and "nothing has been imported" in r.json()["error"]
    assert not pm.get(f"/test-events?q=Loop {tag}", expect=200).json()


def test_blackout_and_permissions(as_, prog):
    pm, tag = as_("arjun.pm"), prog["tag"]
    pm.post("/blackout-periods", expect=201, json={"name": f"Freeze {tag}", "starts_at": "2027-12-20T00:00:00Z",
                                                    "ends_at": "2027-12-31T00:00:00Z"})
    data = book(tests=[["B1", f"In freeze {tag}", "Infrastructure", "High", "", "2027-12-24 22:00", None, 3, "UTC",
                        "", "", "", ""]])
    p = send(pm, prog, data)
    assert any("blackout" in m for m in p["tests"][0]["problems"])
    send(as_("rahul.dba"), prog, data, expect=403)                       # technical stakeholders can't load tests
    tm = as_("meera.tm")
    p = send(tm, prog, book(apps=[[f"N{tag}", "New app", "Low"]]))       # test managers can't add applications
    assert any("programme manager" in m for m in p["applications"][0]["problems"])


def test_bad_files(as_, prog):
    pm = as_("arjun.pm")
    send(pm, prog, b"", expect=422)
    send(pm, prog, b"Code,Name\nA,B\n", name="apps.csv", expect=422)
    wb = Workbook()
    wb.active.title = "Notes"
    buf = io.BytesIO()
    wb.save(buf)
    send(pm, prog, buf.getvalue(), expect=422)


def test_template_imports_cleanly(as_, prog):
    pm = as_("arjun.pm")
    r = pm.get("/programme-import/template.xlsx", expect=200)
    wb = load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames == ["Read me", "Applications", "Tests", "Activities"]
    p = send(pm, prog, r.content, name="resilienceai-programme-template.xlsx")
    assert p["problems"] == 0, [x for k in ("applications", "tests", "activities") for x in p[k] if x["problems"]]
    assert p["counts"]["tests"]["add"] == 2 and p["counts"]["activities"]["add"] == 4
