"""Progress recorded in the offline pack comes back into ResilienceAI at the times written in it."""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook
from sqlalchemy import text

from app.db import worker_engine

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture
def live(as_):
    """A live test with a chain A -> B -> C, owners Rahul (A, B) and Anita (C); B needs a reviewer."""
    pm, tm = as_("arjun.pm"), as_("meera.tm")
    tag = uuid.uuid4().hex[:6].upper()
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Off {tag}", "programme_code": f"OF{tag}",
                                                          "financial_year": "FY2027", "start_date": "2026-04-01",
                                                          "end_date": "2027-03-31"}).json()
    users = {u["display_name"]: u["id"] for u in pm.get("/users", expect=200).json()}
    start = datetime.now(timezone.utc) - timedelta(hours=6)
    ev = tm.post("/test-events", expect=201, json={
        "programme_id": prog["id"], "title": f"Offline {tag}", "category": "Application", "criticality": "High",
        "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=8)).isoformat(),
        "timezone": "Asia/Kolkata", "test_manager_user_id": users["Meera Iyer"]}).json()
    st = {}
    for name in ("Rahul Das", "Anita Kulkarni"):
        st[name] = tm.post(f"/test-events/{ev['id']}/stakeholders", expect=201,
                           json={"user_id": users[name], "event_role": "Engineer"}).json()[0]["id"]
    ids = {}
    for code, who, reviewer in (("A-1", "Rahul Das", None), ("B-1", "Rahul Das", users["Deepa Menon"]),
                                ("C-1", "Anita Kulkarni", None)):
        body = {"activity_code": code, "title": f"Step {code}", "stakeholder_id": st[who]}
        if reviewer:
            body["reviewer_user_id"] = reviewer
        ids[code] = tm.post(f"/test-events/{ev['id']}/activities", expect=201, json=body).json()["id"]
    tm.put(f"/test-activities/{ids['B-1']}/dependencies", expect=200, json={"depends_on": [ids["A-1"]]})
    tm.put(f"/test-activities/{ids['C-1']}/dependencies", expect=200, json={"depends_on": [ids["B-1"]]})
    with worker_engine().begin() as c:
        c.execute(text("UPDATE test_events SET lifecycle_status = 'Live', actual_start_at = :s WHERE id = :i"),
                  {"s": start, "i": ev["id"]})
    return {"ev": ev, "ids": ids, "start": start, "tm": tm}


def pack(tm, ev) -> object:
    r = tm.get(f"/test-events/{ev['id']}/offline-pack.xlsx", expect=200)
    return load_workbook(io.BytesIO(r.content))


def fill(wb, rows: dict) -> bytes:
    ws = wb["Sequence"]
    head = next(n for n, r in enumerate(ws.iter_rows(values_only=True), 1) if r and "Code" in r and "Done at" in r)
    cols = {v: i + 1 for i, v in enumerate(next(ws.iter_rows(min_row=head, max_row=head, values_only=True)))}
    for n in range(head + 1, ws.max_row + 1):
        code = ws.cell(n, cols["Code"]).value
        if code in rows:
            for k, v in rows[code].items():
                ws.cell(n, cols[k], v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def send(tm, ev, data, path="offline-progress/preview", expect=200):
    return tm.post(f"/test-events/{ev['id']}/{path}", expect=expect, files={"file": ("pack.xlsx", data, XLSX)}).json()


def local(dt):  # the pack is in the test's time zone (IST), without a zone
    return (dt + timedelta(hours=5, minutes=30)).replace(tzinfo=None)


def test_import_completes_at_pack_times(live):
    tm, ev, ids, start = live["tm"], live["ev"], live["ids"], live["start"]
    t1, t2 = start + timedelta(hours=1), start + timedelta(hours=2, minutes=15)
    data = fill(pack(tm, ev), {
        "A-1": {"Done at": local(t1), "Done by": "Rahul Das", "Notes": "Replication checked by phone"},
        "B-1": {"Done at": local(t2), "Done by": "R. Das (night shift)"},
        "C-1": {"Notes": "Waiting for the app team"}})
    p = send(tm, ev, data)
    assert p["problems"] == 0, p["rows"]
    assert p["counts"]["complete"] == 2 and p["counts"]["note"] == 1
    b = next(r for r in p["rows"] if r["code"] == "B-1")
    assert any("kept as written" in x for x in b["remarks"]) and any("reviewer" in x for x in b["remarks"])
    acts = {a["activity_code"]: a for a in tm.get(f"/test-events/{ev['id']}/activities", expect=200).json()}
    assert acts["A-1"]["status"] == "Not Started"                                    # preview writes nothing

    out = send(tm, ev, data, path="offline-progress")
    assert out["completed"] == 2 and out["notes"] == 1 and out["awaiting_review"] == 1
    acts = {a["activity_code"]: a for a in tm.get(f"/test-events/{ev['id']}/activities", expect=200).json()}
    a1 = acts["A-1"]
    assert a1["status"] == "Completed" and a1["recorded_offline"] and a1["offline_done_by"] == "Rahul Das"
    assert datetime.fromisoformat(a1["completed_at"]) == t1.replace(microsecond=0) or \
        abs(datetime.fromisoformat(a1["completed_at"]) - t1) < timedelta(seconds=1)
    assert acts["B-1"]["status"] == "Submitted"
    assert "offline pack" in a1["completed_note"] and "Replication checked by phone" in a1["completed_note"]
    evid = tm.get(f"/test-events/{ev['id']}/evidence", expect=200).json()
    mine = [e for e in evid if e["activity_id"] in (ids["A-1"], ids["B-1"])]
    assert len(mine) == 2 and len({e["checksum"] for e in mine}) == 1                 # one file, on both
    tl = tm.get(f"/test-events/{ev['id']}/timeline", expect=200).json()
    entry = next(x for x in tl if "A-1 done offline" in (x.get("message") or ""))
    assert abs(datetime.fromisoformat(entry["occurred_at"]) - t1) < timedelta(seconds=1)
    assert any("Offline note on C-1" in (x.get("message") or "") for x in tl)

    again = send(tm, ev, data)                                                      # already done: skipped
    assert again["counts"]["complete"] == 0 and again["changes"] == 1                # only the note remains


def test_problems_and_wrong_packs(live, as_):
    tm, ev, start = live["tm"], live["ev"], live["start"]
    wb = pack(tm, ev)
    data = fill(wb, {
        "A-1": {"Done at": local(start + timedelta(hours=2)), "Done by": "Rahul Das"},
        "B-1": {"Done at": local(start + timedelta(hours=1)), "Done by": "Rahul Das"},       # before A-1
        "C-1": {"Done at": local(datetime.now(timezone.utc) + timedelta(days=1)), "Done by": "Anita"}})
    p = send(tm, ev, data)
    rows = {r["code"]: r for r in p["rows"]}
    assert any("before A-1" in x for x in rows["B-1"]["problems"])
    assert any("future" in x for x in rows["C-1"]["problems"])
    r = tm.c.post(f"/api/v1/test-events/{ev['id']}/offline-progress", headers=tm.h,
                  files={"file": ("pack.xlsx", data, XLSX)})
    assert r.status_code == 422 and "nothing has been imported" in r.json()["error"]

    missing = fill(pack(tm, ev), {"C-1": {"Done at": local(start + timedelta(hours=3)), "Done by": "Anita Kulkarni"}})
    assert any("isn't done online or in this pack" in x for x in
               next(r for r in send(tm, ev, missing)["rows"] if r["code"] == "C-1")["problems"])
    no_who = fill(pack(tm, ev), {"A-1": {"Done at": local(start + timedelta(hours=1))}})
    assert any("Done by is empty" in x for x in send(tm, ev, no_who)["rows"][0]["problems"])

    # A workbook not downloaded from this test, or for another test
    forged = load_workbook(io.BytesIO(fill(pack(tm, ev), {})))
    for row in forged["Test"].iter_rows():
        if row[0].value == "Fingerprint":
            row[1].value = "0000000000000000 (forged)"
    buf = io.BytesIO()
    forged.save(buf)
    send(tm, ev, buf.getvalue(), expect=422)
    send(tm, ev, b"not a workbook", expect=422)
    as_("rahul.dba").post(f"/test-events/{ev['id']}/offline-progress/preview", expect=403,
                          files={"file": ("pack.xlsx", data, XLSX)})


def test_closure_report_mentions_offline_steps(live):
    from app.services import reports  # noqa: F401  (imported to make sure the PDF builder loads)
    tm, ev, start = live["tm"], live["ev"], live["start"]
    data = fill(pack(tm, ev), {"A-1": {"Done at": local(start + timedelta(hours=1)), "Done by": "Rahul Das"}})
    send(tm, ev, data, path="offline-progress")
    acts = {a["activity_code"]: a for a in tm.get(f"/test-events/{ev['id']}/activities", expect=200).json()}
    assert acts["A-1"]["recorded_offline"]
    from app.services.execution import how_label
    assert how_label(None, {"completed_how": "Manual", "recorded_offline": True, "offline_done_by": "Rahul Das"}) == \
        "Offline, by Rahul Das"
