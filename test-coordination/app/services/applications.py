"""Applications (business services) and the people accountable for each.

Each application can name a test manager, a business owner and a technical lead. A new test for the application takes
its test manager unless one is chosen, and invites the business owner and technical lead to the test. DR programme
managers and administrators maintain the list; everyone inside the bank can read it.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, insert, select, update

from .. import authz
from ..db import t
from ..domain.enums import Role
from ..errors import Conflict, Forbidden, NotFound, Unprocessable
from ..security import Ctx
from . import audit

CRITICALITIES = ["Critical", "High", "Medium", "Low"]
PEOPLE = {  # column -> (label, event role when invited to a test)
    "test_manager_user_id": ("Test manager", None),
    "business_owner_user_id": ("Business owner", "Business owner"),
    "technical_lead_user_id": ("Technical lead", "Technical lead"),
}
EDITORS = (Role.PROGRAMME_MANAGER, Role.ADMIN)
MANAGER_ROLES = {Role.TEST_MANAGER.value, Role.PROGRAMME_MANAGER.value}


def can_edit(ctx: Ctx) -> bool:
    return not ctx.me.is_external and ctx.me.has(*EDITORS)


def _people(ctx: Ctx, ids) -> dict:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    u = t("users")
    return {r.id: r for r in ctx.conn.execute(
        select(u.c.id, u.c.display_name, u.c.email, u.c.roles, u.c.is_active, u.c.is_external, u.c.left_at)
        .where(u.c.id.in_(ids)))}


def check_person(ctx: Ctx, user_id: UUID | None, label: str, *, manager: bool = False, internal: bool = True) -> None:
    """A person named for a role must be active (not left); a test manager must hold a managing role."""
    if not user_id:
        return
    p = _people(ctx, [user_id]).get(user_id)
    if p is None:
        raise Unprocessable(f"{label}: no such person")
    if not p.is_active or p.left_at:
        raise Unprocessable(f"{label}: {p.display_name} has left or is inactive; choose someone else")
    if internal and p.is_external:
        raise Unprocessable(f"{label}: {p.display_name} is external; choose someone inside the bank")
    if manager and not (set(p.roles or []) & MANAGER_ROLES):
        raise Unprocessable(f"{label}: {p.display_name} isn't a test manager or DR programme manager")


def _out(r: dict, people: dict) -> dict:
    out = {k: r[k] for k in ("id", "code", "name", "criticality")}
    for col, (label, _) in PEOPLE.items():
        key = col.removesuffix("_user_id")
        p = people.get(r[col])
        out[col] = r[col]
        out[key] = ({"id": p.id, "name": p.display_name, "email": p.email,
                     "left": bool(p.left_at or not p.is_active)} if p else None)
    out["needs_attention"] = any(out[c.removesuffix("_user_id")] and out[c.removesuffix("_user_id")]["left"]
                                 for c in PEOPLE)
    return out


def list_applications(ctx: Ctx) -> dict:
    if ctx.me.is_external:
        raise Forbidden("Applications aren't visible to external users")
    bs = t("business_services")
    rows = [dict(r) for r in ctx.conn.execute(select(bs).order_by(bs.c.name)).mappings()]
    people = _people(ctx, [r[c] for r in rows for c in PEOPLE])
    items = [_out(r, people) for r in rows]
    return {"applications": items, "can_edit": can_edit(ctx),
            "counts": {"total": len(items),
                       "no_test_manager": sum(1 for x in items if not x["test_manager"]),
                       "no_business_owner": sum(1 for x in items if not x["business_owner"]),
                       "needs_attention": sum(1 for x in items if x["needs_attention"])}}


def _check(ctx: Ctx, data: dict) -> None:
    if "criticality" in data and data["criticality"] not in CRITICALITIES:
        raise Unprocessable(f"Criticality must be one of {', '.join(CRITICALITIES)}")
    check_person(ctx, data.get("test_manager_user_id"), "Test manager", manager=True)
    check_person(ctx, data.get("business_owner_user_id"), "Business owner")
    check_person(ctx, data.get("technical_lead_user_id"), "Technical lead", internal=False)


def create_application(ctx: Ctx, data: dict) -> dict:
    authz.require_role(ctx, *EDITORS)
    authz.require_writer(ctx)
    code, name = (data.get("code") or "").strip(), (data.get("name") or "").strip()
    if not code or not name:
        raise Unprocessable("Code and name are required")
    _check(ctx, data)
    bs = t("business_services")
    if ctx.conn.execute(select(bs.c.id).where(bs.c.code.ilike(code))).first():
        raise Conflict(f"An application with code {code} already exists")
    r = dict(ctx.conn.execute(insert(bs).values(
        tenant_id=ctx.me.tenant_id, code=code, name=name, criticality=data.get("criticality") or "Medium",
        **{c: data.get(c) for c in PEOPLE}).returning(bs)).mappings().one())
    audit.record(ctx, "business_service.created", "BusinessService", r["id"],
                 new={k: (str(v) if isinstance(v, UUID) else v) for k, v in r.items() if k != "tenant_id"})
    return _out(r, _people(ctx, [r[c] for c in PEOPLE]))


def update_application(ctx: Ctx, service_id: UUID, data: dict) -> dict:
    authz.require_role(ctx, *EDITORS)
    authz.require_writer(ctx)
    bs = t("business_services")
    old = ctx.conn.execute(select(bs).where(bs.c.id == service_id).with_for_update()).mappings().first()
    if old is None:
        raise NotFound("Application not found")
    allowed = ("name", "criticality", *PEOPLE)
    changes = {k: data[k] for k in allowed if k in data and data[k] != old[k]}
    if "name" in changes:
        changes["name"] = (changes["name"] or "").strip()
        if not changes["name"]:
            raise Unprocessable("Name can't be empty")
    _check(ctx, changes)
    if not changes:
        return _out(dict(old), _people(ctx, [old[c] for c in PEOPLE]))
    r = dict(ctx.conn.execute(update(bs).where(bs.c.id == service_id).values(**changes).returning(bs)).mappings().one())
    audit.record(ctx, "business_service.updated", "BusinessService", service_id,
                 old={k: (str(old[k]) if isinstance(old[k], UUID) else old[k]) for k in changes},
                 new={k: (str(v) if isinstance(v, UUID) else v) for k, v in changes.items()})
    return _out(r, _people(ctx, [r[c] for c in PEOPLE]))


def defaults_for(ctx: Ctx, service_ids: list[UUID]) -> tuple[UUID | None, list[tuple[UUID, str]]]:
    """For a new test: the test manager to use when none is chosen, and the people to invite.

    The test manager comes from the most critical application in scope that names one (people who have left are
    passed over). Business owners and technical leads of every application in scope are invited.
    """
    if not service_ids:
        return None, []
    bs = t("business_services")
    rows = [dict(r) for r in ctx.conn.execute(select(bs).where(bs.c.id.in_(service_ids))).mappings()]
    people = _people(ctx, [r[c] for r in rows for c in PEOPLE])
    ok = {i for i, p in people.items() if p.is_active and not p.left_at}
    order = {sid: n for n, sid in enumerate(service_ids)}
    rows.sort(key=lambda r: (CRITICALITIES.index(r["criticality"]), order.get(r["id"], 0)))
    manager = next((r["test_manager_user_id"] for r in rows
                    if r["test_manager_user_id"] in ok
                    and set(people[r["test_manager_user_id"]].roles or []) & MANAGER_ROLES), None)
    invite: list[tuple[UUID, str]] = []
    for r in rows:
        for col in ("business_owner_user_id", "technical_lead_user_id"):
            uid = r[col]
            if uid in ok and uid not in [u for u, _ in invite]:
                invite.append((uid, PEOPLE[col][1]))
    return manager, invite


def invite_owners(ctx: Ctx, event: dict, invite: list[tuple[UUID, str]]) -> int:
    """Invite applications' business owners and technical leads to a new test (skipping anyone already on it)."""
    from . import people as people_svc
    if not invite:
        return 0
    s = t("test_stakeholders")
    on = {r.user_id for r in ctx.conn.execute(select(s.c.user_id).where(and_(s.c.event_id == event["id"], s.c.is_active)))}
    n = 0
    for uid, role in invite:
        if uid in on or uid in (event["test_manager_user_id"],):
            continue
        people_svc.add_stakeholders(ctx, event["id"], {"user_id": uid, "event_role": role,
                                                       "responsibility": "Named on the application"})
        n += 1
    return n
