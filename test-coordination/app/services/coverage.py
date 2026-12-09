"""Testing coverage: is every business service tested as often as the bank's policy requires?

The bank sets, per criticality, how often a service must pass a test (e.g. Critical: every 6 months). Nothing is
assumed until it does. For each business service this works out, from the tests whose scope includes it:

    last test         the latest closed test, its outcome, and whether its RTO/RPO measurements met their targets
    last pass         the latest closed test with outcome Successful or Partial: only these count towards coverage
    due               last pass + the policy's frequency (no pass yet: due now)
    next planned      the earliest test still to run (not closed or cancelled)
    open remediation  remediation actions still open from the service's tests

    status            Covered      due later than the "due soon" window
                      Planned      due within the window or overdue, with a test planned on or before the due date
                      Due soon     due within the window, nothing planned in time
                      Overdue      past due, nothing planned in time (a later planned test is shown)
                      Never tested no passing test yet (a planned first test is shown)
                      No policy    the bank hasn't set a frequency for this criticality
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import and_, delete, insert, select

from ..db import t
from ..domain.enums import Role
from ..errors import Forbidden, Unprocessable
from ..security import Ctx
from . import audit
from .common import now

VIEWERS = (Role.ADMIN, Role.PROGRAMME_MANAGER, Role.RISK, Role.SENIOR_MGMT, Role.AUDITOR, Role.CISO, Role.MODEL_RISK,
           Role.TEST_MANAGER)
EDITORS = (Role.ADMIN, Role.PROGRAMME_MANAGER)
CRITICALITIES = ["Critical", "High", "Medium", "Low"]
PASSING = ("Successful", "Partial")
OPEN = ("Draft", "Planned", "Mobilising", "Readiness", "Ready", "Live", "Paused")
ORDER = {"Overdue": 0, "Never tested": 1, "Due soon": 2, "Planned": 3, "No policy": 4, "Covered": 5}


def add_months(d: datetime, months: int) -> datetime:
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    days = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return d.replace(year=y, month=m, day=min(d.day, days[m - 1]))


def _can_view(ctx: Ctx) -> None:
    if ctx.me.is_agent or ctx.me.is_external or not ctx.me.has(*VIEWERS):
        raise Forbidden("Coverage is for programme and test managers, risk, audit, senior management and governance")


def policies(ctx: Ctx) -> list[dict]:
    p, u = t("coverage_policies"), t("users")
    return [dict(r) for r in ctx.conn.execute(select(p, u.c.display_name.label("updated_by_name"))
                                              .join(u, u.c.id == p.c.updated_by)).mappings()]


def set_policies(ctx: Ctx, items: list[dict]) -> list[dict]:
    """Replace the frequency policy. An item with frequency_months null removes that criticality's rule."""
    if ctx.me.is_agent or ctx.me.is_automation or not ctx.me.has(*EDITORS):
        raise Forbidden("An administrator or a programme manager sets the testing frequency")
    p = t("coverage_policies")
    before = {r["criticality"]: r["frequency_months"] for r in policies(ctx)}
    seen = set()
    for it in items:
        c = it.get("criticality")
        if c not in CRITICALITIES or c in seen:
            raise Unprocessable(f"Criticality must be one of {', '.join(CRITICALITIES)}, each once")
        seen.add(c)
        months, soon = it.get("frequency_months"), it.get("due_soon_days") or 60
        ctx.conn.execute(delete(p).where(p.c.criticality == c))
        if months is None:
            continue
        if not (1 <= int(months) <= 60) or not (7 <= int(soon) <= 180):
            raise Unprocessable("Frequency is 1 to 60 months; the due-soon warning 7 to 180 days")
        ctx.conn.execute(insert(p).values(tenant_id=ctx.me.tenant_id, criticality=c, frequency_months=int(months),
                                          due_soon_days=int(soon), updated_by=ctx.me.user_id, updated_at=now()))
    after = policies(ctx)
    audit.record(ctx, "coverage.policy_set", "CoveragePolicy", None, old=before,
                 new={r["criticality"]: r["frequency_months"] for r in after})
    return after


def dashboard(ctx: Ctx) -> dict:
    _can_view(ctx)
    bs, sc, e = t("business_services"), t("test_scope_items"), t("test_events")
    ms, ra, iss = t("test_measurements"), t("test_remediation_actions"), t("test_issues")
    pol = {r["criticality"]: r for r in policies(ctx)}
    services = [dict(r) for r in ctx.conn.execute(select(bs).order_by(bs.c.name)).mappings()]
    links = ctx.conn.execute(select(sc.c.business_service_id, e.c.id, e.c.event_code, e.c.title, e.c.lifecycle_status,
                                    e.c.outcome, e.c.planned_start_at, e.c.actual_end_at, e.c.planned_end_at)
                             .join(e, e.c.id == sc.c.event_id).where(sc.c.business_service_id.isnot(None))).mappings().all()
    by_service: dict = {}
    for r in links:
        by_service.setdefault(r["business_service_id"], {})[r["id"]] = dict(r)
    event_ids = {r["id"] for r in links}
    meas: dict = {}
    if event_ids:
        for m in ctx.conn.execute(select(ms.c.event_id, ms.c.measurement_type, ms.c.result_status)
                                  .where(and_(ms.c.event_id.in_(event_ids), ms.c.measurement_type.in_(("RTO", "RPO"))))).mappings():
            meas.setdefault(m["event_id"], []).append(m)
    open_actions: dict = {}
    if event_ids:
        for r in ctx.conn.execute(select(iss.c.event_id, ra.c.id).join(iss, iss.c.id == ra.c.issue_id)
                                  .where(and_(iss.c.event_id.in_(event_ids), ra.c.status.in_(("Open", "In Progress", "Submitted"))))):
            open_actions.setdefault(r.event_id, set()).add(r.id)

    u = t("users")
    pids = {s[c] for s in services for c in ("test_manager_user_id", "business_owner_user_id") if s.get(c)}
    who = {r.id: {"id": r.id, "name": r.display_name, "left": bool(r.left_at or not r.is_active)}
           for r in ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.left_at, u.c.is_active)
                                     .where(u.c.id.in_(pids)))} if pids else {}
    at = now()
    rows, counts = [], {k: 0 for k in ORDER}
    for s in services:
        tests = list(by_service.get(s["id"], {}).values())
        closed = sorted([x for x in tests if x["lifecycle_status"] == "Closed"],
                        key=lambda x: x["actual_end_at"] or x["planned_end_at"], reverse=True)
        last = closed[0] if closed else None
        passed = next((x for x in closed if x["outcome"] in PASSING), None)
        upcoming = sorted([x for x in tests if x["lifecycle_status"] in OPEN], key=lambda x: x["planned_start_at"])
        nxt = upcoming[0] if upcoming else None
        p = pol.get(s["criticality"])
        due = None
        if p:
            due = add_months(passed["actual_end_at"] or passed["planned_end_at"], p["frequency_months"]) if passed else at
        planned_in_time = bool(nxt and due and nxt["planned_start_at"] <= due)
        if not p:
            status = "No policy"
        elif not passed:
            status = "Planned" if nxt else "Never tested"
        elif due < at:
            status = "Planned" if planned_in_time else "Overdue"
        elif due <= at + timedelta(days=p["due_soon_days"]):
            status = "Planned" if planned_in_time else "Due soon"
        else:
            status = "Covered"
        counts[status] += 1
        targets = None
        if last:
            m = meas.get(last["id"], [])
            if m:
                targets = {mt: (next((x["result_status"] for x in m if x["measurement_type"] == mt), None))
                           for mt in ("RTO", "RPO")}
        actions = set().union(*(open_actions.get(x["id"], set()) for x in tests)) if tests else set()
        rows.append({
            "service_id": s["id"], "code": s["code"], "name": s["name"], "criticality": s["criticality"],
            "status": status, "frequency_months": p["frequency_months"] if p else None, "due_at": due,
            "days_to_due": (due - at).days if due else None, "never_passed": passed is None,
            "last_test": _brief(last), "last_pass": _brief(passed), "next_test": _brief(nxt),
            "targets": targets, "open_actions": len(actions), "tests": len(tests),
            "test_manager": who.get(s.get("test_manager_user_id")),
            "business_owner": who.get(s.get("business_owner_user_id"))})
    rows.sort(key=lambda r: (ORDER[r["status"]], CRITICALITIES.index(r["criticality"]), r["days_to_due"] or 0, r["name"]))
    can_edit = not ctx.me.is_automation and ctx.me.has(*EDITORS)
    return {"as_of": at, "services": rows, "counts": counts, "total": len(rows),
            "policies": [pol[c] for c in CRITICALITIES if c in pol], "criticalities": CRITICALITIES,
            "policy_set": bool(pol), "can_edit_policy": can_edit,
            "counts_as_pass": list(PASSING)}


def _brief(x: dict | None) -> dict | None:
    if not x:
        return None
    return {"id": x["id"], "code": x["event_code"], "title": x["title"], "status": x["lifecycle_status"],
            "outcome": x["outcome"], "date": x["actual_end_at"] if x["lifecycle_status"] == "Closed" else x["planned_start_at"]}
