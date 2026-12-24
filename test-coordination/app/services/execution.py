"""Execution mode: how far runbook automation may go.

    Manual     runbooks are off; people do the steps and upload evidence
    Assisted   runbooks run only when a named person approves each run (the default, and what applies until set up)
    Automated  runbooks may also start on their own, within the CISO-approved autonomy policy

The organisation sets the ceiling. A business service, or a single test, can be set lower but never higher.

Changing the organisation's mode is a control decision:
  - towards more automation: the model-risk committee or an administrator proposes it, the CISO approves it (never
    the person who asked);
  - towards less automation: the CISO or an administrator changes it at once, because pulling back never waits.

A test's mode is frozen when it goes live, so a change lands on tests that haven't started. The person making a
change can apply it to live tests too. The test's own lower setting always applies at once: its test manager may
lower it on their own, with a reason. Moving to Manual expires waiting run requests, and the owners of jobs still
running are told (jobs are not stopped: that stays a person's decision, from the Activities tab).

Every change is in the audit trail; each completed step records how it was done (see record_completion).
"""
from __future__ import annotations

import logging
from uuid import UUID

from sqlalchemy import and_, insert, select, update

from ..db import t
from ..domain.enums import Role
from ..domain.enums import LifecycleStatus as S
from ..errors import Conflict, Forbidden, NotFound, Unprocessable
from ..security import Ctx
from . import audit, notifications
from .common import log, now, row

logger = logging.getLogger("resilienceai.execution")

MODES = ["Manual", "Assisted", "Automated"]
DEFAULT = "Assisted"
LIVE = (S.LIVE.value, S.PAUSED.value)
OPEN = (S.DRAFT.value, S.PLANNED.value, S.MOBILISING.value, S.READINESS.value, S.READY.value, S.LIVE.value, S.PAUSED.value)
VIEWERS = (Role.MODEL_RISK, Role.CISO, Role.ADMIN, Role.RISK, Role.AUDITOR, Role.PROGRAMME_MANAGER, Role.TEST_MANAGER,
           Role.SENIOR_MGMT)
DESCRIBE = {"Manual": "Runbooks are off: people do the steps and upload evidence",
            "Assisted": "Runbooks run only when a named person approves each run",
            "Automated": "Runbooks may also start on their own, within the CISO-approved autonomy policy"}
HOW = {"Manual": "Manual", "ManualRunbookUnused": "Manual (runbook not used)",
       "ManualAfterFailedRun": "Manual after a failed run", "Runbook": "Runbook"}


def rank(mode: str) -> int:
    return MODES.index(mode)


def lower(a: str, b: str | None) -> str:
    return a if b is None or rank(a) <= rank(b) else b


def _human(ctx: Ctx) -> None:
    if ctx.me.is_agent or ctx.me.is_automation:
        raise Forbidden("Only people set the execution mode")


def _check_mode(mode: str | None, allow_none: bool = False) -> None:
    if mode is None and allow_none:
        return
    if mode not in MODES:
        raise Unprocessable(f"Choose one of: {', '.join(MODES)}")


def _reason(reason: str | None, what: str = "Say why") -> str:
    r = (reason or "").strip()
    if len(r) < 5:
        raise Unprocessable(f"{what} (a sentence is enough)")
    return r[:2000]


# ---------------------------------------------------------------------------
# What applies
# ---------------------------------------------------------------------------
def _in_force(conn) -> dict | None:
    c = t("execution_mode_changes")
    r = conn.execute(select(c).where(c.c.status == "InForce")).mappings().first()
    return dict(r) if r else None


def organisation_mode(conn) -> str:
    r = _in_force(conn)
    return r["mode"] if r else DEFAULT


def is_set_up(conn) -> bool:
    return _in_force(conn) is not None


def _service(conn, service_id: UUID | None) -> dict | None:
    if not service_id:
        return None
    bs = t("business_services")
    r = conn.execute(select(bs).where(bs.c.id == service_id)).mappings().first()
    return dict(r) if r else None


def _service_cap(conn, ev: dict) -> tuple[str, str] | None:
    """The lowest setting among the business services in the test's scope."""
    sc, bs = t("test_scope_items"), t("business_services")
    caps = conn.execute(select(bs.c.name, bs.c.execution_mode).join(sc, sc.c.business_service_id == bs.c.id).where(and_(
        sc.c.event_id == ev["id"], bs.c.execution_mode.isnot(None)))).all()
    if not caps:
        return None
    name, mode = min(caps, key=lambda r: rank(r.execution_mode))
    return mode, name


def base_mode(conn, ev: dict) -> tuple[str, str]:
    """The ceiling above the test's own setting: frozen at go-live, else the organisation's lowered by its services'."""
    if ev["lifecycle_status"] in LIVE and ev.get("mode_at_go_live"):
        return ev["mode_at_go_live"], "the mode when the test went live"
    org = organisation_mode(conn)
    cap = _service_cap(conn, ev)
    if cap and rank(cap[0]) < rank(org):
        return cap[0], f"the {cap[1]} business service"
    return org, "the organisation"


def effective(conn, ev: dict) -> dict:
    base, source = base_mode(conn, ev)
    mode = base
    if ev.get("execution_mode") and rank(ev["execution_mode"]) < rank(base):
        mode, source = ev["execution_mode"], "this test"
    return {"mode": mode, "source": source, "base": base, "description": DESCRIBE[mode],
            "frozen": ev["lifecycle_status"] in LIVE and bool(ev.get("mode_at_go_live"))}


def mode_for(conn, ev: dict) -> str:
    return effective(conn, ev)["mode"]


def require_runbooks_allowed(conn, ev: dict) -> None:
    e = effective(conn, ev)
    if e["mode"] == "Manual":
        raise Conflict(f"Runbooks are off for this test: its execution mode is Manual (set by {e['source']}). "
                       "Do the step by hand and upload evidence.")


# ---------------------------------------------------------------------------
# The organisation's mode
# ---------------------------------------------------------------------------
def setup(ctx: Ctx, mode: str, reason: str | None) -> dict:
    """First-run choice. Manual or Assisted take effect at once; Automated is proposed to the CISO, and Assisted
    applies until it is decided."""
    _human(ctx)
    if not ctx.me.has(Role.ADMIN, Role.CISO):
        raise Forbidden("An administrator or the CISO chooses the execution mode at setup")
    _check_mode(mode)
    if is_set_up(ctx.conn):
        raise Conflict("The execution mode is already set; change it on the Governance page")
    why = (reason or "").strip() or "Chosen at setup"
    first = "Assisted" if mode == "Automated" else mode
    rec = _make_in_force(ctx, first, None, why if mode != "Automated" else
                         "Chosen at setup: Assisted until the CISO decides on Automated", apply_to_live=False)
    out = {"in_force": rec, "proposal": None}
    if mode == "Automated":
        out["proposal"] = _propose(ctx, "Automated", "Assisted", why)
    return out


def change(ctx: Ctx, mode: str, reason: str, apply_to_live: bool = False) -> dict:
    """Towards less automation: at once (CISO or administrator). Towards more: a proposal for the CISO."""
    _human(ctx)
    _check_mode(mode)
    why = _reason(reason, "Say why the execution mode should change")
    cur = organisation_mode(ctx.conn)
    if mode == cur:
        raise Conflict(f"The organisation is already {mode}")
    if rank(mode) < rank(cur):
        if not ctx.me.has(Role.CISO, Role.ADMIN):
            raise Forbidden("The CISO or an administrator moves the organisation to less automation")
        rec = _make_in_force(ctx, mode, cur, why, apply_to_live)
        _withdraw_proposal_above(ctx, mode)
        return {"in_force": rec, "proposal": None, "applied": "now"}
    if not ctx.me.has(Role.MODEL_RISK, Role.ADMIN):
        raise Forbidden("The model-risk committee or an administrator proposes more automation; the CISO approves it")
    return {"in_force": _in_force(ctx.conn), "proposal": _propose(ctx, mode, cur, why, apply_to_live),
            "applied": "after the CISO approves"}


def _propose(ctx: Ctx, mode: str, cur: str, why: str, apply_to_live: bool = False) -> dict:
    c = t("execution_mode_changes")
    if ctx.conn.execute(select(c.c.id).where(c.c.status == "Proposed")).first():
        raise Conflict("A change is already waiting for the CISO; withdraw it first")
    rec = dict(ctx.conn.execute(insert(c).values(
        tenant_id=ctx.me.tenant_id, mode=mode, previous_mode=cur, status="Proposed", reason=why,
        apply_to_live=apply_to_live, requested_by=ctx.me.user_id).returning(c)).mappings().one())
    audit.record(ctx, "execution_mode.proposed", "ExecutionMode", rec["id"],
                 new={"mode": mode, "from": cur, "reason": why, "apply_to_live": apply_to_live})
    logger.warning("Execution mode %s proposed by %s for the CISO's approval: %s", mode, ctx.me.display_name, why)
    return rec


def decide(ctx: Ctx, change_id: UUID, approve: bool, note: str) -> dict:
    _human(ctx)
    if not ctx.me.has(Role.CISO):
        raise Forbidden("Only the CISO approves a move to more automation")
    c = t("execution_mode_changes")
    rec = ctx.conn.execute(select(c).where(c.c.id == change_id).with_for_update()).mappings().first()
    if not rec:
        raise NotFound("Change not found")
    if rec["status"] != "Proposed":
        raise Conflict(f"This change is {rec['status'].lower()}, not waiting for a decision")
    if rec["requested_by"] == ctx.me.user_id:
        raise Forbidden("You asked for this change, so someone else must decide it")
    n = _reason(note, "Record the reason for your decision")
    cur = organisation_mode(ctx.conn)
    if approve and rank(rec["mode"]) <= rank(cur):
        raise Conflict(f"The organisation is already {cur}; this proposal no longer raises it")
    if approve:
        ctx.conn.execute(update(c).where(c.c.status == "InForce").values(status="Superseded"))
    new = dict(ctx.conn.execute(update(c).where(c.c.id == change_id).values(
        status="InForce" if approve else "Rejected", decided_by=ctx.me.user_id, decided_at=now(), decision_note=n,
        in_force_from=now() if approve else None, previous_mode=cur).returning(c)).mappings().one())
    audit.record(ctx, "execution_mode.approved" if approve else "execution_mode.rejected", "ExecutionMode", change_id,
                 old={"mode": cur}, new={"mode": rec["mode"] if approve else cur, "note": n})
    if approve and rec["apply_to_live"]:
        _apply_to_live(ctx, rec["mode"], service_id=None)
    return new


def withdraw(ctx: Ctx, change_id: UUID) -> dict:
    _human(ctx)
    c = t("execution_mode_changes")
    rec = ctx.conn.execute(select(c).where(c.c.id == change_id).with_for_update()).mappings().first()
    if not rec:
        raise NotFound("Change not found")
    if rec["status"] != "Proposed":
        raise Conflict("Only a change waiting for the CISO can be withdrawn")
    if rec["requested_by"] != ctx.me.user_id and not ctx.me.has(Role.MODEL_RISK, Role.ADMIN):
        raise Forbidden("Only the person who asked, the model-risk committee or an administrator can withdraw it")
    new = dict(ctx.conn.execute(update(c).where(c.c.id == change_id).values(status="Withdrawn").returning(c)).mappings().one())
    audit.record(ctx, "execution_mode.withdrawn", "ExecutionMode", change_id, new={"mode": rec["mode"]})
    return new


def _withdraw_proposal_above(ctx: Ctx, mode: str) -> None:
    """A pull-back cancels a waiting proposal that would raise the mode again; it can be proposed anew."""
    c = t("execution_mode_changes")
    for r in ctx.conn.execute(select(c).where(c.c.status == "Proposed")).mappings():
        if rank(r["mode"]) > rank(mode):
            ctx.conn.execute(update(c).where(c.c.id == r["id"]).values(status="Withdrawn"))
            audit.record(ctx, "execution_mode.withdrawn", "ExecutionMode", r["id"],
                         new={"mode": r["mode"], "why": f"the organisation was moved to {mode}"})


def _make_in_force(ctx: Ctx, mode: str, cur: str | None, why: str, apply_to_live: bool) -> dict:
    c = t("execution_mode_changes")
    ctx.conn.execute(update(c).where(c.c.status == "InForce").values(status="Superseded"))
    rec = dict(ctx.conn.execute(insert(c).values(
        tenant_id=ctx.me.tenant_id, mode=mode, previous_mode=cur, status="InForce", reason=why,
        apply_to_live=apply_to_live, requested_by=ctx.me.user_id, in_force_from=now()).returning(c)).mappings().one())
    audit.record(ctx, "execution_mode.set", "ExecutionMode", rec["id"], old={"mode": cur},
                 new={"mode": mode, "reason": why, "apply_to_live": apply_to_live})
    logger.warning("Execution mode set to %s by %s: %s", mode, ctx.me.display_name, why)
    if apply_to_live:
        _apply_to_live(ctx, mode, service_id=None)
    if cur is not None and rank(mode) < rank(cur):
        _after_pull_back(ctx, _open_events(ctx, service_id=None, include_live=apply_to_live), why)
    return rec


def _open_events(ctx: Ctx, service_id: UUID | None, include_live: bool) -> list[dict]:
    e = t("test_events")
    states = OPEN if include_live else tuple(s for s in OPEN if s not in LIVE)
    q = select(e).where(e.c.lifecycle_status.in_(states))
    if service_id:
        sc = t("test_scope_items")
        q = q.where(e.c.id.in_(select(sc.c.event_id).where(sc.c.business_service_id == service_id)))
    return [dict(r) for r in ctx.conn.execute(q).mappings()]


def _apply_to_live(ctx: Ctx, mode: str, service_id: UUID | None) -> None:
    """Change the frozen mode of tests that are live now (the person said so)."""
    e = t("test_events")
    for ev in _open_events(ctx, service_id, include_live=True):
        if ev["lifecycle_status"] not in LIVE:
            continue
        new = mode if service_id is None else lower(ev["mode_at_go_live"] or mode, mode)
        if new == ev["mode_at_go_live"]:
            continue
        ctx.conn.execute(update(e).where(e.c.id == ev["id"]).values(mode_at_go_live=new))
        log(ctx, ev["id"], "Decision", f"Execution mode for this live test changed to {new} by {ctx.me.display_name}")
        audit.record(ctx, "execution_mode.applied_to_live", "Event", ev["id"], event_id=ev["id"],
                     old={"mode_at_go_live": ev["mode_at_go_live"]}, new={"mode_at_go_live": new})


def _after_pull_back(ctx: Ctx, events: list[dict], why: str) -> None:
    """Tests now Manual: waiting run requests expire; owners of jobs still running are told."""
    rr, ru, a, s = t("automation_run_requests"), t("automation_runs"), t("test_activities"), t("test_stakeholders")
    for ev in events:
        ev = row(ctx, "test_events", ev["id"])
        if mode_for(ctx.conn, ev) != "Manual":
            continue
        n = ctx.conn.execute(update(rr).where(and_(rr.c.event_id == ev["id"], rr.c.status == "Pending"))
                             .values(status="Expired", decided_at=now(),
                                     decision_note="Execution mode moved to Manual")).rowcount
        if n:
            log(ctx, ev["id"], "Decision", f"{n} waiting run request(s) expired: execution mode is now Manual")
        for r in ctx.conn.execute(select(ru, a.c.activity_code, a.c.stakeholder_id).join(a, a.c.id == ru.c.activity_id)
                                  .where(and_(ru.c.event_id == ev["id"], ru.c.status.in_(("Launching", "Pending", "Running")))))\
                .mappings():
            owner = ctx.conn.execute(select(s.c.user_id).where(s.c.id == r["stakeholder_id"])).scalar() \
                if r["stakeholder_id"] else None
            notifications.enqueue(ctx, "critical_issue", event=ev, activity_id=r["activity_id"],
                                  recipients=[owner, ev["test_manager_user_id"]], actor=None,
                                  subject=f"[{ev['event_code']}] {r['activity_code']}: execution mode is now Manual, "
                                          f"Ansible job {r['external_job_id'] or ''} is still running",
                                  body=f"{why}. The job hasn't been stopped. Cancel it from the Activities tab if it "
                                       "shouldn't finish, or let it finish and review its result.",
                                  dedupe=f"manual-mode:{r['id']}")


# ---------------------------------------------------------------------------
# Lower ceilings: a business service, a test
# ---------------------------------------------------------------------------
def set_service_mode(ctx: Ctx, service_id: UUID, mode: str | None, reason: str | None, apply_to_live: bool = False) -> dict:
    _human(ctx)
    _check_mode(mode, allow_none=True)
    svc = _service(ctx.conn, service_id)
    if not svc:
        raise NotFound("Business service not found")
    org = organisation_mode(ctx.conn)
    old = svc["execution_mode"]
    relaxing = mode is None or (old is not None and rank(mode) > rank(old))
    if relaxing:
        if not ctx.me.has(Role.CISO):
            raise Forbidden("Only the CISO lifts a business service's lower execution mode")
    elif not ctx.me.has(Role.CISO, Role.ADMIN, Role.PROGRAMME_MANAGER):
        raise Forbidden("The CISO, an administrator or a programme manager sets a business service's execution mode")
    if mode is not None and rank(mode) >= rank(org):
        raise Unprocessable(f"A business service can only be set lower than the organisation's mode ({org})")
    why = _reason(reason)
    bs = t("business_services")
    new = dict(ctx.conn.execute(update(bs).where(bs.c.id == service_id).values(
        execution_mode=mode, execution_mode_reason=why, execution_mode_set_by=ctx.me.user_id,
        execution_mode_set_at=now()).returning(bs)).mappings().one())
    audit.record(ctx, "execution_mode.service_set", "BusinessService", service_id,
                 old={"mode": old}, new={"mode": mode, "reason": why, "apply_to_live": apply_to_live})
    if mode is not None and apply_to_live:
        _apply_to_live(ctx, mode, service_id=service_id)
    if mode is not None:
        _after_pull_back(ctx, _open_events(ctx, service_id, include_live=apply_to_live), why)
    return new


def set_test_mode(ctx: Ctx, event_id: UUID, mode: str | None, reason: str | None) -> dict:
    """The test manager lowers their own test at once, with a reason; raising it back before go-live is theirs too.
    Once live, only the CISO or an administrator lifts it."""
    from .. import authz
    _human(ctx)
    _check_mode(mode, allow_none=True)
    governs = ctx.me.has(Role.CISO, Role.ADMIN)
    ev = _load_event(ctx, event_id, governs, for_update=True)
    if not (authz.can_manage_event(ctx, ev) or governs):
        raise Forbidden("The test's manager, the CISO or an administrator sets a test's execution mode")
    if ev["lifecycle_status"] not in OPEN:
        raise Conflict("This test has finished; its record shows the mode it ran in")
    base, source = base_mode(ctx.conn, ev)
    old = ev["execution_mode"]
    if mode is not None and rank(mode) >= rank(base):
        raise Unprocessable(f"A test can only be set lower than {source} allows ({base})")
    relaxing = mode is None or (old is not None and rank(mode) > rank(old))
    if relaxing and ev["lifecycle_status"] in LIVE and not governs:
        raise Forbidden("This test is live: only the CISO or an administrator can give it more automation now")
    why = _reason(reason)
    e = t("test_events")
    new = dict(ctx.conn.execute(update(e).where(e.c.id == event_id).values(
        execution_mode=mode, execution_mode_reason=why, execution_mode_set_by=ctx.me.user_id,
        execution_mode_set_at=now()).returning(e)).mappings().one())
    audit.record(ctx, "execution_mode.test_set", "Event", event_id, event_id=event_id,
                 old={"mode": old}, new={"mode": mode, "reason": why})
    log(ctx, event_id, "Decision", "Execution mode for this test " +
        (f"set to {mode}" if mode else f"returned to {base} (set by {source})") + f" by {ctx.me.display_name}: {why}")
    if mode is not None:
        _after_pull_back(ctx, [new], why)
    return {**new, "execution": effective(ctx.conn, new)}


def _load_event(ctx: Ctx, event_id: UUID, governs: bool, for_update: bool = False) -> dict:
    """The CISO and administrators govern every test's mode, whether or not they take part in it."""
    from .common import event
    return row(ctx, "test_events", event_id, for_update=for_update) if governs else event(ctx, event_id, for_update=for_update)


def for_test(ctx: Ctx, event_id: UUID) -> dict:
    from .. import authz
    governs = ctx.me.has(Role.CISO, Role.ADMIN) and not ctx.me.is_agent
    ev = _load_event(ctx, event_id, governs)
    e = effective(ctx.conn, ev)
    manages = authz.can_manage_event(ctx, ev) and not ctx.me.is_agent
    u = t("users")
    set_by = ctx.conn.execute(select(u.c.display_name).where(u.c.id == ev["execution_mode_set_by"])).scalar() \
        if ev["execution_mode_set_by"] else None
    lower_options = [m for m in MODES if rank(m) < rank(e["base"])]
    return {**e, "test_setting": ev["execution_mode"], "test_reason": ev["execution_mode_reason"], "test_set_by": set_by,
            "test_set_at": ev["execution_mode_set_at"], "mode_at_go_live": ev["mode_at_go_live"],
            "can_lower": (manages or governs) and ev["lifecycle_status"] in OPEN and bool(lower_options),
            "can_lift": bool(ev["execution_mode"]) and ev["lifecycle_status"] in OPEN
                        and (governs or (manages and ev["lifecycle_status"] not in LIVE)),
            "lower_options": lower_options}


# ---------------------------------------------------------------------------
# How each step was done
# ---------------------------------------------------------------------------
def record_completion(ctx: Ctx, act: dict, ev: dict, comment: str | None) -> dict:
    """Called when a step is submitted or completed. A step with a runbook that is done by hand (the runbook failed
    or wasn't used) needs a note and evidence: that is the manual fallback, and it works in every mode."""
    rb, ru = t("activity_runbooks"), t("automation_runs")
    mode = mode_for(ctx.conn, ev)
    if ctx.me.is_automation:
        return {"completed_how": "Runbook", "completed_mode": mode, "completed_note": None}
    linked = ctx.conn.execute(select(rb.c.id).where(rb.c.activity_id == act["id"])).first()
    if not linked:
        return {"completed_how": "Manual", "completed_mode": mode, "completed_note": None}
    statuses = [r for (r,) in ctx.conn.execute(select(ru.c.status).where(ru.c.activity_id == act["id"]))]
    if any(st in ("Launching", "Pending", "Running") for st in statuses):
        raise Conflict("Its runbook is still running: wait for it to finish, or cancel it, before completing the step by hand")
    if "Successful" in statuses:
        return {"completed_how": "Runbook", "completed_mode": mode, "completed_note": None}
    how = "ManualAfterFailedRun" if statuses else "ManualRunbookUnused"
    note = (comment or "").strip()
    if len(note) < 10:
        raise Unprocessable("This step has a runbook that " + ("didn't succeed" if statuses else "wasn't used") +
                            ". To complete it by hand, add a note saying what you did instead")
    ev_t = t("test_evidence")
    if not ctx.conn.execute(select(ev_t.c.id).where(and_(ev_t.c.activity_id == act["id"],
                                                         ev_t.c.review_status.in_(["Pending", "Accepted"])))).first():
        raise Conflict("Upload evidence of the manual work before completing a runbook step by hand")
    return {"completed_how": how, "completed_mode": mode, "completed_note": note[:2000]}


def how_label(ctx: Ctx, act: dict) -> str | None:
    """'Runbook, approved by Rahul Das' / 'Runbook, autonomy policy v1' / 'Manual after a failed run' / ..."""
    how = act.get("completed_how")
    if not how:
        return None
    if act.get("recorded_offline"):
        return f"Offline, by {act.get('offline_done_by') or 'unknown'}" + ("" if how == "Manual" else f" ({HOW.get(how, how).lower()})")
    if how != "Runbook":
        return HOW[how]
    ru, u, ap = t("automation_runs"), t("users"), t("autonomy_policies")
    r = ctx.conn.execute(select(ru.c.approved_by, u.c.display_name, ap.c.version).outerjoin(u, u.c.id == ru.c.approved_by)
                         .outerjoin(ap, ap.c.id == ru.c.policy_id).where(and_(ru.c.activity_id == act["id"],
                                                                              ru.c.status == "Successful"))
                         .order_by(ru.c.attempt.desc()).limit(1)).mappings().first()
    if not r:
        return "Runbook"
    return f"Runbook, approved by {r['display_name']}" if r["approved_by"] else f"Runbook, autonomy policy v{r['version']}"


# ---------------------------------------------------------------------------
# For the Governance page and the setup wizard
# ---------------------------------------------------------------------------
def overview(ctx: Ctx) -> dict:
    if ctx.me.is_agent or ctx.me.is_external or not ctx.me.has(*VIEWERS):
        raise Forbidden("The execution mode is for governance roles, programme and test managers")
    c, u, bs = t("execution_mode_changes"), t("users"), t("business_services")
    names = {r.id: r.display_name for r in ctx.conn.execute(select(u.c.id, u.c.display_name))}
    hist = [dict(r) for r in ctx.conn.execute(select(c).order_by(c.c.requested_at.desc()).limit(50)).mappings()]
    for h in hist:
        h["requested_by_name"] = names.get(h["requested_by"])
        h["decided_by_name"] = names.get(h["decided_by"])
    org = organisation_mode(ctx.conn)
    e = t("test_events")
    live = ctx.conn.execute(select(e.c.id).where(e.c.lifecycle_status.in_(LIVE))).all()
    services = [{"id": r["id"], "code": r["code"], "name": r["name"], "criticality": r["criticality"],
                 "mode": r["execution_mode"], "reason": r["execution_mode_reason"],
                 "set_by": names.get(r["execution_mode_set_by"]), "set_at": r["execution_mode_set_at"]}
                for r in ctx.conn.execute(select(bs).order_by(bs.c.name)).mappings()]
    human = not ctx.me.is_automation
    return {"mode": org, "description": DESCRIBE[org], "set_up": is_set_up(ctx.conn),
            "in_force": next((h for h in hist if h["status"] == "InForce"), None),
            "proposal": next((h for h in hist if h["status"] == "Proposed"), None),
            "history": hist, "services": services, "live_tests": len(live), "modes": MODES, "descriptions": DESCRIBE,
            "can_setup": human and ctx.me.has(Role.ADMIN, Role.CISO) and not is_set_up(ctx.conn),
            "can_lower": human and ctx.me.has(Role.CISO, Role.ADMIN),
            "can_propose": human and ctx.me.has(Role.MODEL_RISK, Role.ADMIN),
            "can_decide": human and ctx.me.has(Role.CISO),
            "can_set_service": human and ctx.me.has(Role.CISO, Role.ADMIN, Role.PROGRAMME_MANAGER),
            "can_lift_service": human and ctx.me.has(Role.CISO)}


def setup_needed(ctx: Ctx) -> bool:
    return not is_set_up(ctx.conn)


__all__ = ["MODES", "effective", "mode_for", "require_runbooks_allowed", "setup", "change", "decide", "withdraw",
           "set_service_mode", "set_test_mode", "for_test", "record_completion", "how_label", "overview", "base_mode",
           "organisation_mode", "lower", "rank"]
