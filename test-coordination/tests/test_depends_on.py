"""Setting which activities must finish first, from the Add activity form and on existing activities."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.db import worker_engine

NOW = datetime.now(timezone.utc)


@pytest.fixture(scope="module")
def ev(as_, seeded):
    tag = uuid.uuid4().hex[:4]
    pm = as_("arjun.pm")
    prog = pm.post("/test-programmes", expect=201, json={"name": f"Deps {tag}", "programme_code": f"DP{tag}",
                                                          "financial_year": "FY2040", "start_date": "2039-04-01", "end_date": "2040-03-31"}).json()
    start = NOW + timedelta(days=9)
    return pm.post("/test-events", expect=201, json={
        "programme_id": prog["id"], "title": "Dependency test", "category": "Database", "criticality": "Medium",
        "planned_start_at": start.isoformat(), "planned_end_at": (start + timedelta(hours=4)).isoformat(),
        "test_manager_user_id": str(seeded["A"]["meera.tm"])}).json()


def test_depends_on_when_adding_and_changing(as_, ev):
    tm = as_("meera.tm")
    url = f"/test-events/{ev['id']}/activities"
    nw = tm.post(url, expect=201, json={"activity_code": "NW-01", "title": "Route traffic to DR"}).json()
    st = tm.post(url, expect=201, json={"activity_code": "ST-01", "title": "Storage replication check"}).json()
    db = tm.post(url, expect=201, json={"activity_code": "DB-01", "title": "Recover database",
                                       "depends_on": [nw["id"], st["id"]]}).json()
    assert {d["activity_code"] for d in db["depends_on"]} == {"NW-01", "ST-01"}
    acts = {a["activity_code"]: a for a in tm.get(url, expect=200).json()}
    assert set(acts["DB-01"]["depends_on"]) == {nw["id"], st["id"]}
    assert acts["DB-01"]["dependency_state"] in ("waiting", "blocked")

    # Change: DB-01 now waits only for NW-01
    r = tm.put(f"/test-activities/{db['id']}/dependencies", expect=200, json={"depends_on": [nw["id"]]}).json()
    assert [d["activity_code"] for d in r["depends_on"]] == ["NW-01"]
    edges = tm.get(f"/test-events/{ev['id']}/dependencies", expect=200).json()["edges"]
    assert [(e["predecessor_activity_id"], e["successor_activity_id"]) for e in edges] == [(nw["id"], db["id"])]

    # A loop is refused in words people understand, and nothing changes
    err = tm.put(f"/test-activities/{nw['id']}/dependencies", expect=422, json={"depends_on": [db["id"]]}).json()
    assert "NW-01 can't wait for DB-01" in err["error"]
    tm.put(f"/test-activities/{nw['id']}/dependencies", expect=422, json={"depends_on": [nw["id"]]})
    tm.post(url, expect=422, json={"activity_code": "X-01", "title": "Bad", "depends_on": [str(uuid.uuid4())]})

    # Clear them all, and only managers may change them
    as_("rahul.dba").put(f"/test-activities/{db['id']}/dependencies", expect=404, json={"depends_on": []})
    assert tm.put(f"/test-activities/{db['id']}/dependencies", expect=200, json={"depends_on": []}).json()["depends_on"] == []
    with worker_engine().begin() as c:
        n = c.execute(text("SELECT count(*) FROM test_event_audit WHERE event_id = :e AND action = 'dependency.changed'"),
                      {"e": ev["id"]}).scalar()
    assert n == 3                                   # created with two, cut to one, cleared
