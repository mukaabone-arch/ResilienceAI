"""Named people per application, and handing over a leaver's responsibilities."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from app.db import worker_engine


def person(seeded, name: str, roles: list[str], external=False) -> tuple[str, str]:
    """A fresh person (so marking them as left doesn't disturb other tests). Returns (subject, id)."""
    sub = f"{name.lower().replace(' ', '.')}.{uuid.uuid4().hex[:6]}"
    with worker_engine().begin() as c:
        uid = c.execute(text("INSERT INTO users (tenant_id, idp_subject, display_name, email, roles, is_external) "
                             "VALUES (:t, :s, :n, :e, :r, :x) RETURNING id"),
                        {"t": seeded["A"]["tenant"], "s": sub, "n": f"{name} {sub[-6:]}", "e": f"{sub}@bank.example",
                         "r": roles, "x": external}).scalar()
    return sub, str(uid)


@pytest.fixture(scope="module")
def prog(as_):
    tag = uuid.uuid4().hex[:6].upper()
    return as_("arjun.pm").post("/test-programmes", expect=201, json={
        "name": f"Owners {tag}", "programme_code": f"OW{tag}", "financial_year": "FY2027",
        "start_date": "2027-04-01", "end_date": "2028-03-31"}).json()


def users(as_):
    return {u["display_name"]: u["id"] for u in as_("arjun.pm").get("/users", expect=200).json()}


def new_test(who, prog, services, manager=None, start="2027-05-01T20:00:00Z", end="2027-05-02T02:00:00Z"):
    body = {"programme_id": prog["id"], "title": f"T {uuid.uuid4().hex[:6]}", "category": "Application",
            "criticality": "High", "planned_start_at": start, "planned_end_at": end, "timezone": "UTC",
            "business_service_ids": services}
    if manager:
        body["test_manager_user_id"] = manager
    return who.post("/test-events", expect=201, json=body).json()


def test_application_people_drive_new_tests(as_, seeded, prog):
    pm, u = as_("arjun.pm"), users(as_)
    code = f"OWN{uuid.uuid4().hex[:5].upper()}"
    app = pm.post("/applications", expect=201, json={
        "code": code, "name": "Treasury", "criticality": "Critical", "test_manager_user_id": u["Vikram Rao"],
        "business_owner_user_id": u["Farah Khan"], "technical_lead_user_id": u["Rahul Das"]}).json()
    assert app["test_manager"]["name"] == "Vikram Rao" and app["business_owner"]["name"] == "Farah Khan"
    # Not a test manager / external / technical stakeholders can't edit
    pm.post("/applications", expect=422, json={"code": code + "X", "name": "X", "test_manager_user_id": u["Farah Khan"]})
    pm.post("/applications", expect=409, json={"code": code.lower(), "name": "Dup"})
    as_("rahul.dba").patch(f"/applications/{app['id']}", expect=403, json={"name": "Nope"})

    ev = new_test(pm, prog, [app["id"]])
    assert ev["test_manager_user_id"] == u["Vikram Rao"]
    people = {s["display_name"]: s["event_role"] for s in pm.get(f"/test-events/{ev['id']}/stakeholders", expect=200).json()}
    assert people.get("Farah Khan") == "Business owner" and people.get("Rahul Das") == "Technical lead"
    # A chosen test manager wins over the application's
    ev2 = new_test(pm, prog, [app["id"]], manager=u["Meera Iyer"])
    assert ev2["test_manager_user_id"] == u["Meera Iyer"]
    listed = {a["code"]: a for a in as_("meera.tm").get("/applications", expect=200).json()["applications"]}
    assert listed[code]["technical_lead"]["name"] == "Rahul Das"
    as_("ext.vendor").get("/applications", expect=403)
    cov = {r["code"]: r for r in pm.get("/coverage", expect=200).json()["services"]}
    assert cov[code]["test_manager"]["name"] == "Vikram Rao"


def test_change_test_manager_on_a_test(as_, prog):
    pm, u = as_("arjun.pm"), users(as_)
    ev = new_test(pm, prog, [], manager=u["Meera Iyer"])
    ov = pm.get(f"/test-events/{ev['id']}", expect=200).json()
    pm.patch(f"/test-events/{ev['id']}", expect=422, json={"expected_version": ov["version"],
                                                             "test_manager_user_id": u["Rahul Das"]})
    pm.patch(f"/test-events/{ev['id']}", expect=200, json={"expected_version": ov["version"],
                                                             "test_manager_user_id": u["Vikram Rao"],
                                                             "manager_change_reason": "Meera on leave"})
    assert pm.get(f"/test-events/{ev['id']}", expect=200).json()["test_manager_user_id"] == u["Vikram Rao"]
    tl = pm.get(f"/test-events/{ev['id']}/timeline", expect=200).json()
    assert any("Test manager changed" in (x.get("message") or "") and "Meera on leave" in x["message"] for x in tl)


def test_hand_over_and_mark_left(as_, seeded, prog):
    pm, admin, u = as_("arjun.pm"), as_("priya.admin"), users(as_)
    sub, leaver = person(seeded, "Kavya Leaver", ["TestManager", "TechnicalStakeholder"])
    lv = as_(sub)
    code = f"HO{uuid.uuid4().hex[:5].upper()}"
    app = pm.post("/applications", expect=201, json={"code": code, "name": "Cards", "criticality": "High",
                                                     "test_manager_user_id": leaver}).json()
    ev = new_test(lv, prog, [app["id"]])                     # leaver creates it: owner and (from the app) test manager
    assert ev["test_manager_user_id"] == leaver and ev["owner_user_id"] == leaver
    other = new_test(pm, prog, [], manager=u["Meera Iyer"])
    stake = pm.post(f"/test-events/{other['id']}/stakeholders", expect=201,
                    json={"user_id": leaver, "event_role": "DBA"}).json()[0]
    pm.post(f"/test-events/{other['id']}/activities", expect=201, json={
        "activity_code": "LV-1", "title": "Check replication", "stakeholder_id": stake["id"]})

    h = pm.get(f"/people/{leaver}/holdings", expect=200).json()
    kinds = sorted(i["kind"] for i in h["items"])
    assert kinds == ["application_test_manager", "participant", "test_manager", "test_owner"], kinds
    assert any("1 open activity" in (i["detail"] or "") for i in h["items"] if i["kind"] == "participant")
    as_("meera.tm").get(f"/people/{leaver}/holdings", expect=403)
    assert any(p["id"] == leaver and p["holds"] == 4 for p in pm.get("/people", expect=200).json())

    # Mark as left first: they can't sign in, are flagged, and can't be chosen
    pm.post(f"/people/{pm.get('/me', expect=200).json()['user_id']}/left", expect=422, json={"reason": "x"})
    out = admin.post(f"/people/{leaver}/left", expect=200, json={"reason": "Left the bank on 30 Nov"}).json()
    assert out["still_held"] == 4
    assert lv.c.get("/api/v1/me", headers=lv.h).status_code in (401, 403)
    assert leaver not in {x["id"] for x in pm.get("/users", expect=200).json()}
    att = pm.get("/people/attention", expect=200).json()
    assert any(t["id"] == ev["id"] for t in att["tests"]) and any(a["id"] == app["id"] for a in att["applications"])
    assert pm.get(f"/test-events/{ev['id']}", expect=200).json()["people_left"]
    assert pm.get("/portfolio/summary", expect=200).json()["people_left"]["count"] >= 2
    pm.post("/applications", expect=422, json={"code": code + "Z", "name": "Z", "test_manager_user_id": leaver})

    # Hand over: bad choices refused, then everything moves in one go
    items = {i["kind"]: i for i in h["items"]}
    pm.post(f"/people/{leaver}/handover", expect=422, json={"reason": "Left", "assignments": [
        {"kind": "test_manager", "id": items["test_manager"]["id"], "to": u["Rahul Das"]}]})
    pm.post(f"/people/{leaver}/handover", expect=422, json={"reason": "Left", "assignments": [
        {"kind": "test_owner", "id": items["test_owner"]["id"], "to": leaver}]})
    to = {"test_manager": u["Vikram Rao"], "test_owner": u["Arjun Mehta"], "participant": u["Rahul Das"],
          "application_test_manager": u["Meera Iyer"]}
    done = pm.post(f"/people/{leaver}/handover", expect=200, json={"reason": "Left the bank", "assignments": [
        {"kind": k, "id": i["id"], "to": to[k]} for k, i in items.items()]}).json()
    assert done["moved"] == 4 and done["still_held"] == 0
    ov = pm.get(f"/test-events/{ev['id']}", expect=200).json()
    assert ov["test_manager_user_id"] == u["Vikram Rao"] and ov["owner_user_id"] == u["Arjun Mehta"] and not ov["people_left"]
    acts = pm.get(f"/test-events/{other['id']}/activities", expect=200).json()
    owner = {s["id"]: s["display_name"] for s in pm.get(f"/test-events/{other['id']}/stakeholders", expect=200).json()}
    assert owner[next(a for a in acts if a["activity_code"] == "LV-1")["stakeholder_id"]] == "Rahul Das"
    apps = {a["code"]: a for a in pm.get("/applications", expect=200).json()["applications"]}
    assert apps[code]["test_manager"]["name"] == "Meera Iyer"
    # Repeating a hand-over of something already moved is refused
    pm.post(f"/people/{leaver}/handover", expect=409, json={"reason": "Again", "assignments": [
        {"kind": "test_manager", "id": items["test_manager"]["id"], "to": u["Vikram Rao"]}]})
    assert not any(t["id"] == ev["id"] for t in pm.get("/people/attention", expect=200).json()["tests"])

    # Reinstate a mistaken leaver
    pm.post(f"/people/{leaver}/reinstate", expect=200, json={"reason": "Marked by mistake"})
    assert leaver in {x["id"] for x in pm.get("/users", expect=200).json()}


def test_import_sets_application_people(as_, prog):
    import io

    from openpyxl import Workbook
    pm = as_("arjun.pm")
    code = f"IM{uuid.uuid4().hex[:5].upper()}"
    wb = Workbook()
    wb.remove(wb.active)
    a = wb.create_sheet("Applications")
    a.append(["Code", "Name", "Criticality", "Test manager", "Business owner", "Technical lead"])
    a.append([code, "Payments hub", "Critical", "Vikram Rao", "farah.biz@bank.example", "Rahul Das"])
    a.append(["CBS", "Core Banking", "Critical", "", "Farah Khan", ""])
    a.append([code + "B", "Bad", "Low", "Farah Khan", "", "Tom Becker (Vendor)"])
    t = wb.create_sheet("Tests")
    t.append(["Test ref", "Title", "Category", "Criticality", "Applications", "Start", "Duration (hours)", "Time zone"])
    t.append(["T1", f"Payments DR {code}", "Application", "Critical", code, "2027-09-04 22:00", 6, "UTC"])
    buf = io.BytesIO()
    wb.save(buf)
    f = {"file": ("p.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    p = pm.post("/programme-import/preview", expect=200, data={"programme_id": prog["id"]}, files=f).json()
    rows = {r["code"]: r for r in p["applications"]}
    assert rows[code]["action"] == "add" and rows[code]["test_manager"] == "Vikram Rao"
    assert any("isn't a test manager" in m for m in rows[code + "B"]["problems"])
    assert rows["CBS"]["action"] in ("update", "skip")
    assert any("comes from application" in n for n in p["tests"][0]["notes"])
    # Remove the bad row, then import
    a.delete_rows(4)
    buf = io.BytesIO()
    wb.save(buf)
    f = {"file": ("p.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
    pm.post("/programme-import", expect=201, data={"programme_id": prog["id"]}, files=f)
    ev = next(e for e in pm.get(f"/test-events?q={code}", expect=200).json())
    names = {u["id"]: u["display_name"] for u in pm.get("/users", expect=200).json()}
    assert names[ev["test_manager_user_id"]] == "Vikram Rao"
    roles = {s["display_name"]: s["event_role"] for s in pm.get(f"/test-events/{ev['id']}/stakeholders", expect=200).json()}
    assert roles.get("Farah Khan") == "Business owner" and roles.get("Rahul Das") == "Technical lead"


def test_unmigrated_database_says_what_to_do(as_, monkeypatch):
    """A column missing because migrations weren't run gives a plain instruction, not a crash page."""
    from app import main
    from app.services import handover

    def boom(*_a, **_k):
        raise AttributeError("left_at")
    monkeypatch.setattr(handover, "people", boom)
    monkeypatch.setattr(main, "_pending_migrations", lambda: ["019_application_owners_and_leavers.sql"])
    from fastapi.testclient import TestClient
    pm = as_("arjun.pm")
    cl = TestClient(main.app, raise_server_exceptions=False)     # see the reply a browser would get
    r = cl.get("/api/v1/people", headers=pm.h)
    assert r.status_code == 503 and "python -m scripts.migrate" in r.json()["error"]
    assert cl.get("/ready").json()["pending"] == ["019_application_owners_and_leavers.sql"]
    monkeypatch.setattr(main, "_pending_migrations", lambda: [])
    r = cl.get("/api/v1/people", headers=pm.h)
    assert r.status_code == 500 and r.json()["error"].startswith("The server hit an unexpected error")
