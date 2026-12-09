"""Hand over what a person holds, and mark leavers.

When someone leaves the bank (or moves role, or goes on long leave) their open responsibilities are moved to other
people in one step: tests they manage or own, their places on tests (with their open activities), reviews, readiness
items, issues, remediation actions, milestones, the applications they're named on, teams they lead, programmes they
own and AI agents they're accountable for. Closed and cancelled tests, and everything already done, keep their name:
that's the record of who did it.

Marking someone as left stops them signing in and being assigned. DR programme managers and administrators do both.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, select, update

from .. import authz
from ..db import t
from ..domain.enums import Role
from ..errors import Conflict, Forbidden, NotFound, Unprocessable
from ..security import Ctx
from . import audit, notifications
from .common import log, now

EDITORS = (Role.PROGRAMME_MANAGER, Role.ADMIN)
CLOSED = ("Closed", "Cancelled")
KINDS = {
    "test_manager": "Test manager of",
    "test_owner": "Owner of",
    "participant": "On the test as",
    "reviewer": "Reviews",
    "readiness": "Owns readiness condition",
    "issue": "Owns issue",
    "remediation": "Owns remediation action",
    "milestone": "Owns milestone",
    "application_test_manager": "Test manager of application",
    "application_business_owner": "Business owner of application",
    "application_technical_lead": "Technical lead of application",
    "team_lead": "Leads team",
    "programme_owner": "Owns programme",
    "agent": "Accountable for AI agent",
}
APP_COLUMNS = {"application_test_manager": "test_manager_user_id",
               "application_business_owner": "business_owner_user_id",
               "application_technical_lead": "technical_lead_user_id"}


def _require(ctx: Ctx) -> None:
    if ctx.me.is_external or not ctx.me.has(*EDITORS):
        raise Forbidden("Only a DR programme manager or administrator hands over responsibilities")


def _person(ctx: Ctx, user_id: UUID) -> dict:
    u = t("users")
    p = ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email, u.c.department, u.c.roles, u.c.is_active,
                                u.c.is_external, u.c.left_at, u.c.left_reason, u.c.idp_subject)
                         .where(u.c.id == user_id)).mappings().first()
    if p is None:
        raise NotFound("Person not found")
    return dict(p)


def people(ctx: Ctx, q: str | None = None) -> list[dict]:
    """Everyone, with how much each still holds, for choosing whose responsibilities to hand over."""
    _require(ctx)
    u = t("users")
    rows = ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email, u.c.department, u.c.roles, u.c.is_active,
                                   u.c.is_external, u.c.left_at)
                            .where(~u.c.idp_subject.like("automation:%"), ~u.c.idp_subject.like("breakglass:%"),
                                   ~u.c.idp_subject.like("agent:%"))
                            .order_by(u.c.display_name)).mappings().all()
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r["display_name"].lower() or ql in (r["email"] or "").lower()]
    counts = _counts(ctx)
    return [{**dict(r), "left": bool(r["left_at"] or not r["is_active"]), "holds": counts.get(r["id"], 0)} for r in rows]


def _counts(ctx: Ctx) -> dict[UUID, int]:
    out: dict[UUID, int] = {}
    for item in _all_items(ctx, None):
        out[item["user_id"]] = out.get(item["user_id"], 0) + 1
    return out


def _all_items(ctx: Ctx, user_id: UUID | None) -> list[dict[str, Any]]:
    """Every open responsibility (of one person, or of everyone when user_id is None)."""
    e, s, a = t("test_events"), t("test_stakeholders"), t("test_activities")
    ri, iss, ra, ms = t("test_readiness_items"), t("test_issues"), t("test_remediation_actions"), t("test_milestones")
    bs, tm, pr, ag = t("business_services"), t("teams"), t("test_programmes"), t("agent_identities")
    mine = (lambda col: col == user_id) if user_id else (lambda col: col.isnot(None))
    open_ev = e.c.lifecycle_status.notin_(CLOSED)
    items: list[dict[str, Any]] = []

    def add(kind, ref_id, uid, title, event=None, detail=None):
        items.append({"kind": kind, "id": ref_id, "user_id": uid, "label": KINDS[kind], "title": title,
                      "event_id": event["id"] if event else None, "event_code": event["event_code"] if event else None,
                      "detail": detail})

    for r in ctx.conn.execute(select(e.c.id, e.c.event_code, e.c.title, e.c.lifecycle_status, e.c.test_manager_user_id,
                                     e.c.owner_user_id).where(open_ev)).mappings():
        if r["test_manager_user_id"] and (user_id is None or r["test_manager_user_id"] == user_id):
            add("test_manager", r["id"], r["test_manager_user_id"], r["title"], r, r["lifecycle_status"])
        if r["owner_user_id"] and (user_id is None or r["owner_user_id"] == user_id):
            add("test_owner", r["id"], r["owner_user_id"], r["title"], r, r["lifecycle_status"])
    open_acts = {}
    for r in ctx.conn.execute(select(a.c.stakeholder_id).where(and_(a.c.stakeholder_id.isnot(None),
                                                                  a.c.status != "Completed"))):
        open_acts[r.stakeholder_id] = open_acts.get(r.stakeholder_id, 0) + 1
    for r in ctx.conn.execute(select(s.c.id, s.c.user_id, s.c.event_role, e.c.id.label("eid"), e.c.event_code, e.c.title)
                              .join(e, e.c.id == s.c.event_id).where(and_(s.c.is_active, open_ev, mine(s.c.user_id)))).mappings():
        n = open_acts.get(r["id"], 0)
        add("participant", r["id"], r["user_id"], r["title"], {"id": r["eid"], "event_code": r["event_code"]},
            f"{r['event_role'] or 'Participant'}" + (f", {n} open activit{'y' if n == 1 else 'ies'}" if n else ""))
    for r in ctx.conn.execute(select(a.c.id, a.c.activity_code, a.c.title, a.c.reviewer_user_id, e.c.id.label("eid"),
                                     e.c.event_code).join(e, e.c.id == a.c.event_id)
                              .where(and_(open_ev, mine(a.c.reviewer_user_id), a.c.status != "Completed"))).mappings():
        add("reviewer", r["id"], r["reviewer_user_id"], f"{r['activity_code']} {r['title']}",
            {"id": r["eid"], "event_code": r["event_code"]})
    for tbl, kind, done, label in ((ri, "readiness", ("Ready",), "title"), (ms, "milestone", ("Completed",), "title")):
        for r in ctx.conn.execute(select(tbl.c.id, getattr(tbl.c, label), tbl.c.owner_user_id, e.c.id.label("eid"),
                                         e.c.event_code).join(e, e.c.id == tbl.c.event_id)
                                  .where(and_(open_ev, mine(tbl.c.owner_user_id), tbl.c.status.notin_(done)))).mappings():
            add(kind, r["id"], r["owner_user_id"], r[label], {"id": r["eid"], "event_code": r["event_code"]})
    for r in ctx.conn.execute(select(iss.c.id, iss.c.issue_code, iss.c.title, iss.c.owner_user_id, e.c.id.label("eid"),
                                     e.c.event_code).join(e, e.c.id == iss.c.event_id)
                              .where(and_(mine(iss.c.owner_user_id), iss.c.status.in_(("Open", "In Progress"))))).mappings():
        add("issue", r["id"], r["owner_user_id"], f"{r['issue_code']} {r['title']}", {"id": r["eid"], "event_code": r["event_code"]})
    for r in ctx.conn.execute(select(ra.c.id, ra.c.title, ra.c.owner_user_id, e.c.id.label("eid"), e.c.event_code)
                              .join(iss, iss.c.id == ra.c.issue_id).join(e, e.c.id == iss.c.event_id)
                              .where(and_(mine(ra.c.owner_user_id), ra.c.status != "Accepted"))).mappings():
        add("remediation", r["id"], r["owner_user_id"], r["title"], {"id": r["eid"], "event_code": r["event_code"]})
    for kind, col in APP_COLUMNS.items():
        for r in ctx.conn.execute(select(bs.c.id, bs.c.code, bs.c.name, getattr(bs.c, col).label("uid"))
                                  .where(mine(getattr(bs.c, col)))).mappings():
            add(kind, r["id"], r["uid"], f"{r['code']} {r['name']}")
    for r in ctx.conn.execute(select(tm.c.id, tm.c.name, tm.c.lead_user_id).where(mine(tm.c.lead_user_id))).mappings():
        add("team_lead", r["id"], r["lead_user_id"], r["name"])
    for r in ctx.conn.execute(select(pr.c.id, pr.c.name, pr.c.owner_user_id)
                              .where(and_(mine(pr.c.owner_user_id), pr.c.status != "Closed"))).mappings():
        add("programme_owner", r["id"], r["owner_user_id"], r["name"])
    for r in ctx.conn.execute(select(ag.c.id, ag.c.name, ag.c.accountable_user_id)
                              .where(and_(mine(ag.c.accountable_user_id), ag.c.suspended_at.is_(None)))).mappings():
        add("agent", r["id"], r["accountable_user_id"], r["name"])
    return items


def holdings(ctx: Ctx, user_id: UUID) -> dict:
    _require(ctx)
    p = _person(ctx, user_id)
    items = _all_items(ctx, user_id)
    return {"person": {k: p[k] for k in ("id", "display_name", "email", "department", "roles", "is_external")}
            | {"left": bool(p["left_at"] or not p["is_active"]), "left_at": p["left_at"], "left_reason": p["left_reason"]},
            "items": [{k: v for k, v in i.items() if k != "user_id"} for i in items],
            "count": len(items), "kinds": KINDS}


def _check_replacement(ctx: Ctx, kind: str, to: UUID, leaver: UUID) -> dict:
    from .applications import MANAGER_ROLES
    if to == leaver:
        raise Unprocessable("Choose someone other than the person handing over")
    p = _person(ctx, to)
    if p["left_at"] or not p["is_active"]:
        raise Unprocessable(f"{p['display_name']} has left or is inactive")
    if p["is_external"] and kind not in ("participant", "readiness", "issue", "remediation", "milestone",
                                         "application_technical_lead"):
        raise Unprocessable(f"{p['display_name']} is external and can't take this on: {KINDS[kind].lower()}")
    if kind in ("test_manager", "application_test_manager") and not (set(p["roles"] or []) & MANAGER_ROLES):
        raise Unprocessable(f"{p['display_name']} isn't a test manager or DR programme manager")
    return p


def hand_over(ctx: Ctx, user_id: UUID, assignments: list[dict], reason: str) -> dict:
    """Move each listed responsibility to its new person. All or nothing; each move is audited."""
    from . import people as people_svc
    _require(ctx)
    authz.require_writer(ctx)
    reason = (reason or "").strip()
    if not reason:
        raise Unprocessable("Give a reason for the hand-over, for example 'Left the bank on 30 November'")
    if not assignments:
        raise Unprocessable("Choose at least one responsibility to hand over")
    leaver = _person(ctx, user_id)
    held = {(i["kind"], i["id"]): i for i in _all_items(ctx, user_id)}
    e, a = t("test_events"), t("test_activities")
    tables = {"readiness": t("test_readiness_items"), "issue": t("test_issues"),
              "remediation": t("test_remediation_actions"), "milestone": t("test_milestones")}
    moved: list[dict] = []
    told: dict[UUID, list[str]] = {}
    for x in assignments:
        kind, ref, to = x.get("kind"), x.get("id"), x.get("to")
        if kind not in KINDS:
            raise Unprocessable(f"Unknown responsibility '{kind}'")
        try:
            ref, to = UUID(str(ref)), UUID(str(to))
        except (ValueError, TypeError):
            raise Unprocessable("Each hand-over needs the item and the person to give it to") from None
        item = held.get((kind, ref))
        if item is None:
            raise Conflict(f"{leaver['display_name']} no longer holds this ({KINDS[kind].lower()}); refresh and try again")
        newp = _check_replacement(ctx, kind, to, user_id)
        if kind in ("test_manager", "test_owner"):
            col = "test_manager_user_id" if kind == "test_manager" else "owner_user_id"
            ev = dict(ctx.conn.execute(update(e).where(e.c.id == ref).values(
                **{col: to}, version=e.c.version + 1, updated_at=now()).returning(e)).mappings().one())
            log(ctx, ref, "Status", f"{KINDS[kind].removesuffix(' of')} handed over from {leaver['display_name']} to "
                f"{newp['display_name']} by {ctx.me.display_name}. Reason: {reason}")
            notifications.enqueue(ctx, "assignment", event=ev, recipients=[to],
                                  subject=f"[{ev['event_code']}] You are now the {KINDS[kind].removesuffix(' of').lower()}: {ev['title']}",
                                  body=f"Handed over from {leaver['display_name']} by {ctx.me.display_name}. Reason: {reason}",
                                  dedupe=f"handover:{kind}:{ref}:{to}:{ev['version']}")
        elif kind == "participant":
            people_svc.replace_stakeholder(ctx, ref, to, f"Hand-over from {leaver['display_name']}: {reason}")
        elif kind == "reviewer":
            ctx.conn.execute(update(a).where(a.c.id == ref).values(reviewer_user_id=to, version=a.c.version + 1,
                                                                    updated_at=now()))
        elif kind in tables:
            ctx.conn.execute(update(tables[kind]).where(tables[kind].c.id == ref).values(owner_user_id=to))
        elif kind in APP_COLUMNS:
            bs = t("business_services")
            ctx.conn.execute(update(bs).where(bs.c.id == ref).values(**{APP_COLUMNS[kind]: to}))
        elif kind == "team_lead":
            ctx.conn.execute(update(t("teams")).where(t("teams").c.id == ref).values(lead_user_id=to))
        elif kind == "programme_owner":
            ctx.conn.execute(update(t("test_programmes")).where(t("test_programmes").c.id == ref).values(owner_user_id=to))
        elif kind == "agent":
            ctx.conn.execute(update(t("agent_identities")).where(t("agent_identities").c.id == ref)
                             .values(accountable_user_id=to))
        audit.record(ctx, "handover.moved", KINDS[kind], ref, event_id=item["event_id"],
                     old={"user_id": str(user_id), "name": leaver["display_name"]},
                     new={"user_id": str(to), "name": newp["display_name"], "kind": kind, "reason": reason})
        moved.append({"kind": kind, "id": ref, "to": to, "to_name": newp["display_name"], "title": item["title"]})
        if kind not in ("test_manager", "test_owner", "participant"):
            told.setdefault(to, []).append(f"{KINDS[kind]}: {item['title']}")
    # One summary message to each person who took on other responsibilities (tests notify per test above).
    for to, lines in told.items():
        some_event = next((m for m in moved if m["to"] == to and held[(m["kind"], m["id"])]["event_id"]), None)
        if some_event:
            ev = {"id": held[(some_event["kind"], some_event["id"])]["event_id"]}
            notifications.enqueue(ctx, "assignment", event=ev, recipients=[to],
                                  subject=f"Responsibilities handed over to you from {leaver['display_name']}",
                                  body="\n".join(lines[:30]) + f"\nReason: {reason}",
                                  dedupe=f"handover:summary:{user_id}:{to}:{now().isoformat()}")
    audit.record(ctx, "user.handed_over", "User", user_id,
                 new={"items": len(moved), "reason": reason,
                      "to": sorted({m["to_name"] for m in moved})})
    left = len(_all_items(ctx, user_id))
    return {"moved": len(moved), "still_held": left,
            "items": [{**m, "id": str(m["id"]), "to": str(m["to"])} for m in moved]}


def mark_left(ctx: Ctx, user_id: UUID, reason: str, left_on: datetime | None = None) -> dict:
    """Mark someone as having left: no sign-in, no new assignments. Their history stays as it is."""
    _require(ctx)
    authz.require_writer(ctx)
    if user_id == ctx.me.user_id:
        raise Unprocessable("You can't mark yourself as left; ask another programme manager or administrator")
    reason = (reason or "").strip()
    if not reason:
        raise Unprocessable("Give a reason, for example 'Left the bank on 30 November'")
    p = _person(ctx, user_id)
    if p["left_at"]:
        raise Conflict(f"{p['display_name']} is already marked as left")
    if (p["idp_subject"] or "").startswith(("automation:", "breakglass:", "agent:")):
        raise Unprocessable("Integrations, break-glass accounts and AI agents are managed on the Governance page")
    held = len(_all_items(ctx, user_id))
    u = t("users")
    when = left_on or now()
    ctx.conn.execute(update(u).where(u.c.id == user_id).values(is_active=False, left_at=when, left_reason=reason,
                                                               left_by=ctx.me.user_id))
    audit.record(ctx, "user.left", "User", user_id, old={"is_active": p["is_active"]},
                 new={"is_active": False, "left_at": when.isoformat(), "reason": reason, "still_held": held})
    return {"id": user_id, "display_name": p["display_name"], "left_at": when, "still_held": held}


def reinstate(ctx: Ctx, user_id: UUID, reason: str) -> dict:
    """Undo a mistaken 'left': the person can sign in and be assigned again (nothing handed over comes back)."""
    _require(ctx)
    authz.require_writer(ctx)
    reason = (reason or "").strip()
    if not reason:
        raise Unprocessable("Give a reason")
    p = _person(ctx, user_id)
    if not p["left_at"]:
        raise Conflict(f"{p['display_name']} isn't marked as left")
    u = t("users")
    ctx.conn.execute(update(u).where(u.c.id == user_id).values(is_active=True, left_at=None, left_reason=None, left_by=None))
    audit.record(ctx, "user.reinstated", "User", user_id, new={"reason": reason})
    return {"id": user_id, "display_name": p["display_name"]}


def attention(ctx: Ctx) -> dict:
    """Open tests and applications whose test manager or owner has left or is inactive."""
    u, e, bs = t("users"), t("test_events"), t("business_services")
    gone = {r.id: r.display_name for r in ctx.conn.execute(
        select(u.c.id, u.c.display_name).where((u.c.left_at.isnot(None)) | (~u.c.is_active)))}
    if not gone:
        return {"tests": [], "applications": [], "count": 0}
    tests = []
    for r in ctx.conn.execute(select(e.c.id, e.c.event_code, e.c.title, e.c.test_manager_user_id, e.c.owner_user_id,
                                     e.c.lifecycle_status).where(e.c.lifecycle_status.notin_(CLOSED))).mappings():
        who = [f"Test manager {gone[r['test_manager_user_id']]}" for _ in [0] if r["test_manager_user_id"] in gone]
        who += [f"Owner {gone[r['owner_user_id']]}" for _ in [0] if r["owner_user_id"] in gone]
        if who:
            tests.append({"id": r["id"], "event_code": r["event_code"], "title": r["title"],
                          "status": r["lifecycle_status"], "people": who})
    apps = []
    for r in ctx.conn.execute(select(bs.c.id, bs.c.code, bs.c.name, *[getattr(bs.c, c) for c in APP_COLUMNS.values()])).mappings():
        who = [f"{label} {gone[r[c]]}" for label, c in (("Test manager", "test_manager_user_id"),
                                                         ("Business owner", "business_owner_user_id"),
                                                         ("Technical lead", "technical_lead_user_id")) if r[c] in gone]
        if who:
            apps.append({"id": r["id"], "code": r["code"], "name": r["name"], "people": who})
    return {"tests": tests, "applications": apps, "count": len(tests) + len(apps)}
