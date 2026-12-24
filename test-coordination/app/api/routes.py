"""REST API (Appendix A, extended with the endpoints the ten screens need)."""
from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile
from fastapi.responses import Response

from .. import schemas as sc
from ..ai import service as assistant
from ..security import Ctx, get_ctx
from ..services import (audit, calendar, decisions, events, evidence, idempotency, lessons, people, reports, series,
                        views, work)

router = APIRouter()
D = Depends(get_ctx)


def body(m) -> dict:
    return m.model_dump(exclude_unset=True)


# ---- Me / portfolio ----------------------------------------------------------
@router.get("/me", tags=["me"])
def me(ctx: Ctx = D):
    return {"user_id": ctx.me.user_id, "tenant_id": ctx.me.tenant_id, "display_name": ctx.me.display_name,
            "roles": sorted(ctx.me.roles), "is_external": ctx.me.is_external, "is_agent": ctx.me.is_agent,
            "agent_scopes": sorted(ctx.me.agent_scopes) if ctx.me.is_agent else None,
            "setup_needed": _setup_needed(ctx), "site": _site()}


def _site() -> dict:
    from .. import site
    return site.info()


def _setup_needed(ctx: Ctx) -> bool:
    from ..services import execution
    return execution.setup_needed(ctx)


@router.get("/users", tags=["directory"], summary="People in this tenant (for assignment pickers)")
def users(ctx: Ctx = D):
    from sqlalchemy import select

    from ..db import t
    if ctx.me.is_external:
        return []
    u = t("users")
    # Integrations and break-glass identities aren't assignable; the bank's agents are (marked as agents).
    return [{**{k: v for k, v in r.items() if k != "idp_subject"}, "is_agent": (r["idp_subject"] or "").startswith("agent:")}
            for r in ctx.conn.execute(
        select(u.c.id, u.c.display_name, u.c.department, u.c.roles, u.c.is_external, u.c.idp_subject)
        .where(u.c.is_active, ~u.c.idp_subject.like("automation:%"), ~u.c.idp_subject.like("breakglass:%"))
        .order_by(u.c.display_name)).mappings()]


@router.get("/test-programmes", tags=["programmes"])
def list_programmes(ctx: Ctx = D):
    from sqlalchemy import select

    from ..db import t
    p = t("test_programmes")
    return [dict(r) for r in ctx.conn.execute(select(p).order_by(p.c.start_date.desc())).mappings()]


@router.get("/me/workspace", tags=["me"], summary="Screen 06 — My Workspace")
def my_workspace(ctx: Ctx = D):
    return views.my_workspace(ctx)


@router.get("/portfolio/summary", tags=["portfolio"], summary="Screen 01 — Enterprise Command Centre")
def portfolio(programme_id: Optional[UUID] = None, horizon_days: int = Query(30, ge=1, le=365), ctx: Ctx = D):
    return views.portfolio(ctx, programme_id, horizon_days)


@router.get("/audit/verify", tags=["governance"], summary="Verify the tenant audit hash chain")
def verify_audit(ctx: Ctx = D):
    from ..authz import require_role
    from ..domain.enums import Role
    require_role(ctx, Role.AUDITOR, Role.RISK, Role.ADMIN)
    return audit.verify_tenant_chain(ctx)


# ---- Calendar & scheduling ---------------------------------------------------
@router.get("/calendar", tags=["calendar"], summary="Screen 02 — tests in a window, with conflict flags and blackouts")
def get_calendar(start: datetime, end: datetime, category: Optional[str] = None, criticality: Optional[str] = None,
                 programme_id: Optional[UUID] = None, ctx: Ctx = D):
    return calendar.calendar(ctx, start, end, category=category, criticality=criticality, programme_id=programme_id)


@router.get("/schedule-check", tags=["calendar"], summary="Conflicts a proposed window would create")
def schedule_check(start: datetime, end: datetime, test_manager_user_id: Optional[UUID] = None,
                   business_service_ids: list[UUID] = Query(default=[]), exclude_event_id: Optional[UUID] = None,
                   ctx: Ctx = D):
    from ..errors import Unprocessable
    if end <= start:
        raise Unprocessable("The end must be after the start")
    return events.schedule_conflicts(ctx, start, end, exclude_event=exclude_event_id, manager=test_manager_user_id,
                                     service_ids=business_service_ids or None)


@router.get("/blackout-periods", tags=["calendar"])
def blackouts(ctx: Ctx = D):
    return calendar.list_blackouts(ctx)


@router.post("/blackout-periods", status_code=201, tags=["calendar"])
def create_blackout(data: sc.BlackoutIn, ctx: Ctx = D):
    return calendar.create_blackout(ctx, body(data))


@router.get("/teams", tags=["directory"], summary="Teams and their active members (for adding a whole team to a test)")
def teams(ctx: Ctx = D):
    return people.list_teams(ctx)


@router.get("/business-services", tags=["directory"])
def business_services(ctx: Ctx = D):
    return calendar.business_services(ctx)


@router.get("/applications", tags=["directory"], summary="Applications and the people accountable for each")
def list_applications(ctx: Ctx = D):
    from ..services import applications
    return applications.list_applications(ctx)


@router.post("/applications", status_code=201, tags=["directory"], summary="Add an application")
def create_application(data: sc.ApplicationIn, ctx: Ctx = D):
    from ..services import applications
    return applications.create_application(ctx, data.model_dump())


@router.patch("/applications/{service_id}", tags=["directory"],
              summary="Change an application's name, criticality, test manager, business owner or technical lead")
def update_application(service_id: UUID, data: sc.ApplicationPatch, ctx: Ctx = D):
    from ..services import applications
    return applications.update_application(ctx, service_id, data.model_dump(exclude_unset=True))


@router.get("/people", tags=["people"], summary="Everyone, with how many open responsibilities each holds")
def people_directory(q: str | None = None, ctx: Ctx = D):
    from ..services import handover
    return handover.people(ctx, q)


@router.get("/people/attention", tags=["people"],
            summary="Open tests and applications whose test manager, owner or named people have left")
def people_attention(ctx: Ctx = D):
    from ..services import handover
    return handover.attention(ctx)


@router.get("/people/{user_id}/holdings", tags=["people"], summary="Everything a person still holds")
def people_holdings(user_id: UUID, ctx: Ctx = D):
    from ..services import handover
    return handover.holdings(ctx, user_id)


@router.post("/people/{user_id}/handover", tags=["people"],
             summary="Hand over a person's responsibilities to others (all or nothing, audited)")
def people_handover(user_id: UUID, data: sc.HandoverIn, ctx: Ctx = D):
    from ..services import handover
    return handover.hand_over(ctx, user_id, [x.model_dump() for x in data.assignments], data.reason)


@router.post("/people/{user_id}/left", tags=["people"], summary="Mark someone as having left the organisation")
def people_left(user_id: UUID, data: sc.LeftIn, ctx: Ctx = D):
    from ..services import handover
    return handover.mark_left(ctx, user_id, data.reason, data.left_on)


@router.post("/people/{user_id}/reinstate", tags=["people"], summary="Undo a mistaken 'left'")
def people_reinstate(user_id: UUID, data: sc.ReasonIn, ctx: Ctx = D):
    from ..services import handover
    return handover.reinstate(ctx, user_id, data.reason)


@router.get("/test-templates", tags=["templates"])
def list_templates(ctx: Ctx = D):
    return calendar.templates(ctx)


# ---- Programmes & templates --------------------------------------------------
@router.post("/test-programmes", status_code=201, tags=["programmes"])
def create_programme(data: sc.ProgrammeIn, ctx: Ctx = D):
    return events.create_programme(ctx, body(data))


@router.get("/test-programmes/{programme_id}", tags=["programmes"])
def get_programme(programme_id: UUID, ctx: Ctx = D):
    return events.get_programme(ctx, programme_id)


@router.post("/test-templates", status_code=201, tags=["templates"])
def create_template(data: sc.TemplateIn, ctx: Ctx = D):
    return events.create_template(ctx, body(data))


# ---- Events ------------------------------------------------------------------
@router.post("/test-events", status_code=201, tags=["events"], summary="Register a test")
def create_event(data: sc.EventIn, ctx: Ctx = D, idempotency_key: Optional[str] = Header(default=None)):
    return idempotency.run(ctx, idempotency_key, "create_event", data.model_dump(),
                           lambda: events.create_event(ctx, body(data)))


@router.post("/test-events/series/preview", tags=["events"], summary="Every occurrence of a recurring test, with its clashes")
def preview_series(data: sc.SeriesIn, ctx: Ctx = D):
    return series.preview(ctx, body(data))


@router.post("/test-events/series", status_code=201, tags=["events"], summary="Create a recurring test series")
def create_series(data: sc.SeriesIn, ctx: Ctx = D, idempotency_key: Optional[str] = Header(default=None)):
    return idempotency.run(ctx, idempotency_key, "create_series", data.model_dump(), lambda: series.create(ctx, body(data)))


@router.get("/test-events", tags=["events"], summary="Screens 02/03 — calendar and register")
def list_events(programme_id: Optional[UUID] = None, status: Optional[str] = None, category: Optional[str] = None,
                criticality: Optional[str] = None, start_from: Optional[datetime] = None, start_to: Optional[datetime] = None,
                q: Optional[str] = None, limit: int = Query(200, le=1000), offset: int = 0, ctx: Ctx = D):
    return events.list_events(ctx, programme_id=programme_id, status=status, category=category, criticality=criticality,
                              start_from=start_from, start_to=start_to, q=q, limit=limit, offset=offset)


@router.get("/test-events/{event_id}", tags=["events"], summary="Screen 04 — overview")
def get_event(event_id: UUID, ctx: Ctx = D):
    return events.get_event_overview(ctx, event_id)


@router.patch("/test-events/{event_id}", tags=["events"], summary="Update details or reschedule (versioned)")
def patch_event(event_id: UUID, data: sc.EventPatch, ctx: Ctx = D):
    return events.update_event(ctx, event_id, body(data))


@router.get("/test-events/{event_id}/conflicts", tags=["events"])
def conflicts(event_id: UUID, ctx: Ctx = D):
    from ..services.common import event as load
    ev = load(ctx, event_id)
    return events.schedule_conflicts(ctx, ev["planned_start_at"], ev["planned_end_at"], exclude_event=event_id,
                                     manager=ev["test_manager_user_id"])


@router.post("/test-events/{event_id}/scope", status_code=201, tags=["events"])
def add_scope(event_id: UUID, data: sc.ScopeIn, ctx: Ctx = D):
    return events.add_scope_item(ctx, event_id, body(data))


@router.post("/test-events/{event_id}/transitions", tags=["lifecycle"], summary="Apply a lifecycle action")
def transition(event_id: UUID, data: sc.TransitionIn, ctx: Ctx = D):
    return events.transition(ctx, event_id, data.action, reason=data.reason, expected_version=data.expected_version)


@router.post("/test-events/{event_id}/start", tags=["lifecycle"], summary="Activate live coordination")
def start(event_id: UUID, data: sc.CloseIn = sc.CloseIn(), ctx: Ctx = D):
    return events.transition(ctx, event_id, "start", expected_version=data.expected_version)


@router.put("/test-events/{event_id}/outcome", tags=["closure"])
def set_outcome(event_id: UUID, data: sc.OutcomeIn, ctx: Ctx = D):
    return events.set_outcome(ctx, event_id, data.outcome, data.summary, data.expected_version)


@router.post("/test-events/{event_id}/close", tags=["closure"], summary="Request formal closure")
def close(event_id: UUID, data: sc.CloseIn = sc.CloseIn(), ctx: Ctx = D):
    return events.transition(ctx, event_id, "close", expected_version=data.expected_version)


@router.get("/test-events/{event_id}/closure-report", tags=["closure"])
def closure_report(event_id: UUID, ctx: Ctx = D):
    return events.closure_report(ctx, event_id)


def _file(data: bytes, name: str, media: str) -> Response:
    from urllib.parse import quote
    return Response(content=data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff"})


@router.get("/test-events/{event_id}/offline-pack.pdf", tags=["reports"],
            summary="Offline pack: sequence, contacts, readiness and milestones, for when the system is unreachable")
def offline_pack(event_id: UUID, ctx: Ctx = D):
    from ..services import offline
    data, name = offline.pdf(ctx, event_id)
    return _file(data, name, "application/pdf")


@router.post("/test-events/{event_id}/offline-progress/preview", tags=["offline"],
             summary="Check a filled-in offline pack: which activities it would complete, and any problems (nothing is written)")
async def offline_progress_preview(event_id: UUID, file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import offline_import as oi
    return oi.preview(ctx, event_id, file.filename or "", await file.read(oi.MAX_BYTES + 1))


@router.post("/test-events/{event_id}/offline-progress", tags=["offline"],
             summary="Import progress recorded offline: activities completed at the times in the pack, all or nothing")
async def offline_progress_import(event_id: UUID, file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import offline_import as oi
    return oi.import_progress(ctx, event_id, file.filename or "", await file.read(oi.MAX_BYTES + 1), file.content_type)


@router.get("/test-events/{event_id}/offline-pack.xlsx", tags=["reports"],
            summary="Offline pack as an Excel workbook, with columns to log progress while the system is unreachable")
def offline_pack_xlsx(event_id: UUID, ctx: Ctx = D):
    from ..services import offline
    data, name = offline.xlsx(ctx, event_id)
    return _file(data, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/test-events/{event_id}/offline-pack/status", tags=["reports"],
            summary="When the offline pack was last downloaded, and whether the plan has changed since")
def offline_pack_status(event_id: UUID, ctx: Ctx = D):
    from ..services import offline
    return offline.status(ctx, event_id)


@router.get("/help/articles", tags=["help"], summary="Help articles, grouped by section, marked for your roles")
def help_articles(ctx: Ctx = D):
    from ..services import help as helpsvc
    return helpsvc.articles(ctx)


@router.get("/help/articles/{article_id}", tags=["help"], summary="One help article (Markdown) and related articles")
def help_article(article_id: str, ctx: Ctx = D):
    from ..services import help as helpsvc
    return helpsvc.article(ctx, article_id)


@router.post("/help/ask", tags=["help"], summary="Ask ResilienceAI a how-to question, answered from the help articles")
def help_ask(data: sc.HelpAskIn, ctx: Ctx = D):
    from ..services import help as helpsvc
    return helpsvc.ask(ctx, data.question, data.page)


@router.put("/help/questions/{question_id}/feedback", tags=["help"], summary="Say whether an answer helped")
def help_feedback(question_id: UUID, data: sc.HelpFeedbackIn, ctx: Ctx = D):
    from ..services import help as helpsvc
    return helpsvc.feedback(ctx, question_id, data.helpful)


@router.get("/help/questions", tags=["help"], summary="Questions the help didn't answer, for administrators")
def help_questions(limit: int = Query(50, le=500), ctx: Ctx = D):
    from ..services import help as helpsvc
    return helpsvc.insights(ctx, limit)


@router.put("/me/contact", tags=["directory"], summary="Your phone number, for offline packs")
def my_contact(data: sc.ContactIn, ctx: Ctx = D):
    from ..services import offline
    return offline.set_my_phone(ctx, data.phone)


@router.get("/test-events/{event_id}/closure-report.pdf", tags=["reports"], summary="Closure report as PDF (draft until closed)")
def closure_report_pdf(event_id: UUID, ctx: Ctx = D):
    data, name = reports.closure_pdf(ctx, event_id)
    return _file(data, name, "application/pdf")


@router.get("/reports/programme-status.xlsx", tags=["reports"], summary="Programme status workbook for management packs")
def programme_status_xlsx(programme_id: Optional[UUID] = None, tz: str = "Asia/Kolkata", ctx: Ctx = D):
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from ..errors import Unprocessable
    try:
        ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise Unprocessable(f"Unknown time zone '{tz}'") from e
    data, name = reports.programme_xlsx(ctx, programme_id, tz)
    return _file(data, name, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---- Assistant (RA-069..072) ---------------------------------------------------
@router.post("/test-events/{event_id}/assistant", status_code=201, tags=["assistant"],
             summary="Generate a grounded suggestion (briefing, forecast, summary or message draft)")
def assistant_generate(event_id: UUID, data: sc.AiGenerateIn, ctx: Ctx = D):
    return assistant.generate(ctx, event_id, data.feature, data.kind)


@router.get("/test-events/{event_id}/assistant", tags=["assistant"], summary="Latest suggestions and their history")
def assistant_list(event_id: UUID, ctx: Ctx = D):
    return assistant.list_for_event(ctx, event_id)


@router.post("/assistant/suggestions/{record_id}/decision", tags=["assistant"],
             summary="Accept (send, for message drafts) or dismiss a suggestion")
def assistant_decide(record_id: UUID, data: sc.AiDecisionIn, ctx: Ctx = D):
    return assistant.decide(ctx, record_id, data.action, feedback=data.feedback, subject=data.subject,
                            intro=data.intro, exclude=data.exclude_recipients)


@router.get("/assistant/log", tags=["assistant"], summary="AI oversight log for programme, risk, audit and admin roles")
def assistant_log(feature: Optional[str] = None, status: Optional[str] = None, limit: int = Query(200, le=1000), ctx: Ctx = D):
    return assistant.oversight_log(ctx, limit, feature, status)


@router.get("/test-events/{event_id}/timeline", tags=["live"])
def timeline(event_id: UUID, ctx: Ctx = D):
    return views.timeline(ctx, event_id)


@router.get("/test-events/{event_id}/communications", tags=["communications"])
def communications(event_id: UUID, ctx: Ctx = D):
    return views.communications(ctx, event_id)


# ---- Stakeholders ------------------------------------------------------------
@router.post("/test-events/{event_id}/stakeholders", status_code=201, tags=["stakeholders"])
def add_stakeholders(event_id: UUID, data: sc.StakeholderIn, ctx: Ctx = D):
    return people.add_stakeholders(ctx, event_id, body(data))


@router.get("/test-events/{event_id}/stakeholders", tags=["stakeholders"])
def list_stakeholders(event_id: UUID, include_history: bool = False, ctx: Ctx = D):
    return people.list_stakeholders(ctx, event_id, include_history)


@router.post("/test-stakeholders/{stakeholder_id}/respond", tags=["stakeholders"])
def respond(stakeholder_id: UUID, data: sc.RespondIn, ctx: Ctx = D):
    return people.respond_to_assignment(ctx, stakeholder_id, data.accept, data.comment)


@router.post("/test-stakeholders/{stakeholder_id}/replace", tags=["stakeholders"])
def replace(stakeholder_id: UUID, data: sc.ReplaceIn, ctx: Ctx = D):
    return people.replace_stakeholder(ctx, stakeholder_id, data.new_user_id, data.reason)


@router.get("/acknowledgements/{ack_id}", tags=["communications"],
            summary="One acknowledgement request, for the person it was sent to (the one-tap page)")
def get_acknowledgement(ack_id: UUID, ctx: Ctx = D):
    return people.acknowledgement_detail(ctx, ack_id)


@router.post("/acknowledgements/{ack_id}", tags=["communications"])
def acknowledge(ack_id: UUID, data: sc.RespondIn, ctx: Ctx = D):
    return people.acknowledge(ctx, ack_id, data.accept, data.comment)


# ---- Activities & dependencies ----------------------------------------------
@router.post("/test-events/{event_id}/activities", status_code=201, tags=["activities"])
def create_activity(event_id: UUID, data: sc.ActivityIn, ctx: Ctx = D):
    return work.create_activity(ctx, event_id, body(data))


@router.get("/test-events/{event_id}/activities", tags=["activities"])
def list_activities(event_id: UUID, ctx: Ctx = D):
    return work.list_activities(ctx, event_id)


@router.patch("/test-activities/{activity_id}", tags=["activities"], summary="Update status / reassign")
def patch_activity(activity_id: UUID, data: sc.ActivityPatch, ctx: Ctx = D):
    return work.update_activity(ctx, activity_id, body(data))


@router.post("/test-activities/{activity_id}/review", tags=["activities"])
def review_activity(activity_id: UUID, data: sc.ReviewIn, ctx: Ctx = D):
    return work.review_activity(ctx, activity_id, data.accept, data.comment)


@router.post("/test-activities/{activity_id}/evidence", status_code=201, tags=["evidence"])
def activity_evidence(activity_id: UUID, data: sc.EvidenceIn, ctx: Ctx = D,
                      idempotency_key: Optional[str] = Header(default=None)):
    return idempotency.run(ctx, idempotency_key, f"evidence:{activity_id}", data.model_dump(),
                           lambda: work.submit_evidence(ctx, activity_id=activity_id, data=body(data)))


@router.post("/test-events/{event_id}/dependencies", status_code=201, tags=["dependencies"])
def add_dependency(event_id: UUID, data: sc.DependencyIn, ctx: Ctx = D):
    return work.add_dependency(ctx, event_id, body(data))


@router.put("/test-activities/{activity_id}/dependencies", tags=["dependencies"],
            summary="Set which activities must finish before this one (adds and removes; refuses cycles)")
def set_predecessors(activity_id: UUID, data: sc.PredecessorsIn, ctx: Ctx = D):
    return work.set_predecessors(ctx, activity_id, data.depends_on)


@router.get("/test-events/{event_id}/dependencies", tags=["dependencies"])
def dependency_map(event_id: UUID, ctx: Ctx = D):
    return work.dependency_map(ctx, event_id)


# ---- Readiness ---------------------------------------------------------------
@router.post("/test-events/{event_id}/readiness-items", status_code=201, tags=["readiness"])
def create_readiness_item(event_id: UUID, data: sc.ReadinessItemIn, ctx: Ctx = D):
    return work.create_readiness_item(ctx, event_id, body(data))


@router.patch("/test-readiness-items/{item_id}", tags=["readiness"])
def patch_readiness(item_id: UUID, data: sc.ReadinessPatch, ctx: Ctx = D):
    return work.update_readiness_item(ctx, item_id, body(data))


@router.put("/test-readiness-items/{item_id}/owner", tags=["readiness"],
            summary="Hand a readiness condition to someone else or another team (test manager or team lead)")
def readiness_owner(item_id: UUID, data: sc.ReadinessOwnerIn, ctx: Ctx = D):
    from ..services import checklists
    return checklists.change_owner(ctx, item_id, data.owner_user_id, data.owning_team_id, data.reason, data.set_team)


@router.post("/test-events/{event_id}/readiness-import/preview", tags=["readiness"],
             summary="Show what an Excel or CSV checklist would add (nothing is written)")
async def readiness_import_preview(event_id: UUID, file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import checklists
    return checklists.preview(ctx, event_id, file.filename or "", await file.read(checklists.MAX_BYTES + 1))


@router.post("/test-events/{event_id}/readiness-import", status_code=201, tags=["readiness"],
             summary="Import an Excel or CSV checklist as readiness conditions (rows already present are skipped)")
async def readiness_import(event_id: UUID, file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import checklists
    return checklists.import_checklist(ctx, event_id, file.filename or "", await file.read(checklists.MAX_BYTES + 1))


@router.get("/readiness-import/template.csv", tags=["readiness"], summary="A checklist file with every recognised column")
def readiness_import_template(ctx: Ctx = D):
    from ..services import checklists
    return Response(content=checklists.template_csv(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="readiness-checklist-template.csv"'})


@router.post("/programme-import/preview", tags=["programmes"],
             summary="Show what a programme workbook would add: applications, tests and activities (nothing is written)")
async def programme_import_preview(programme_id: UUID = Form(...), file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import programme_import as pi
    return pi.preview(ctx, programme_id, file.filename or "", await file.read(pi.MAX_BYTES + 1))


@router.post("/programme-import", status_code=201, tags=["programmes"],
             summary="Import a programme workbook; all or nothing, and only when no row has a problem")
async def programme_import(programme_id: UUID = Form(...), file: UploadFile = File(...), ctx: Ctx = D):
    from ..services import programme_import as pi
    return pi.import_programme(ctx, programme_id, file.filename or "", await file.read(pi.MAX_BYTES + 1))


@router.get("/programme-import/template.xlsx", tags=["programmes"], summary="The programme workbook, with examples")
def programme_import_template(ctx: Ctx = D):
    from ..services import programme_import as pi
    return Response(content=pi.template_xlsx(),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="resilienceai-programme-template.xlsx"'})


@router.get("/coverage", tags=["coverage"], summary="Testing coverage of every business service against the frequency policy")
def coverage(ctx: Ctx = D):
    from ..services import coverage as cov
    return cov.dashboard(ctx)


@router.put("/coverage/policies", tags=["coverage"], summary="Set how often each criticality must pass a test")
def coverage_policies(data: sc.CoveragePolicyIn, ctx: Ctx = D):
    from ..services import coverage as cov
    return cov.set_policies(ctx, [i.model_dump() for i in data.items])


@router.post("/test-events/{event_id}/readiness", tags=["readiness"], summary="Batch readiness update")
def batch_readiness(event_id: UUID, data: sc.ReadinessUpdateIn, ctx: Ctx = D):
    out = []
    for u in data.updates:
        p = sc.ReadinessPatch(**{k: v for k, v in u.items() if k != "id"})
        item = work.update_readiness_item(ctx, UUID(str(u["id"])), body(p))
        if item["event_id"] != event_id:
            from ..errors import Unprocessable
            raise Unprocessable("Readiness item belongs to another event")
        out.append(item)
    return out


@router.get("/ops/status", tags=["ops"], summary="System health for administrators, risk and audit")
def ops_status(ctx: Ctx = D):
    from ..authz import require_role
    from ..domain.enums import Role
    from ..services import ops
    require_role(ctx, Role.ADMIN, Role.RISK, Role.AUDITOR)
    return ops.deep_status()


@router.get("/break-glass/sessions", tags=["auth"], summary="Open break-glass sessions (administration, risk, audit)")
def break_glass_sessions(ctx: Ctx = D):
    from ..authz import require_role
    from ..domain.enums import Role
    from ..services import breakglass
    require_role(ctx, Role.ADMIN, Role.RISK, Role.AUDITOR)
    return breakglass.open_sessions(ctx.conn)


# ---- Autonomy policy (model-risk committee proposes, CISO approves) ----
@router.get("/autonomy", tags=["autonomy"], summary="The autonomy policy in force, proposals and history")
def autonomy_overview(ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.overview(ctx)


@router.post("/autonomy/policies", status_code=201, tags=["autonomy"], summary="Draft a new policy (model-risk committee)")
def autonomy_draft(data: sc.PolicyDraftIn, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.draft(ctx, data.rules, data.rationale, data.review_by)


@router.put("/autonomy/policies/{policy_id}", tags=["autonomy"], summary="Edit a draft")
def autonomy_edit(policy_id: UUID, data: sc.PolicyDraftIn, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.draft(ctx, data.rules, data.rationale, data.review_by, policy_id)


@router.post("/autonomy/policies/{policy_id}/propose", tags=["autonomy"], summary="Propose a draft to the CISO")
def autonomy_propose(policy_id: UUID, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.propose(ctx, policy_id)


@router.post("/autonomy/policies/{policy_id}/withdraw", tags=["autonomy"], summary="Take a proposal back to edit it")
def autonomy_withdraw(policy_id: UUID, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.withdraw(ctx, policy_id)


@router.post("/autonomy/policies/{policy_id}/decision", tags=["autonomy"], summary="The CISO approves or rejects")
def autonomy_decide(policy_id: UUID, data: sc.PolicyDecisionIn, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.decide(ctx, policy_id, data.approve, data.note)


@router.post("/autonomy/policies/{policy_id}/revoke", tags=["autonomy"], summary="Revoke the policy in force at once")
def autonomy_revoke(policy_id: UUID, data: sc.RevokeIn, ctx: Ctx = D):
    from ..services import autonomy
    return autonomy.revoke(ctx, policy_id, data.reason)


# ---- Execution mode ----
@router.get("/execution-mode", tags=["execution mode"], summary="The organisation's execution mode, business services, history")
def execution_overview(ctx: Ctx = D):
    from ..services import execution
    return execution.overview(ctx)


@router.post("/execution-mode/setup", tags=["execution mode"], summary="First-run choice (administrator or CISO)")
def execution_setup(data: sc.ExecutionSetupIn, ctx: Ctx = D):
    from ..services import execution
    return execution.setup(ctx, data.mode, data.reason)


@router.post("/execution-mode/changes", status_code=201, tags=["execution mode"],
             summary="Less automation: at once (CISO or administrator). More: a proposal the CISO approves")
def execution_change(data: sc.ExecutionChangeIn, ctx: Ctx = D):
    from ..services import execution
    return execution.change(ctx, data.mode, data.reason, data.apply_to_live)


@router.post("/execution-mode/changes/{change_id}/decision", tags=["execution mode"], summary="The CISO decides a proposal")
def execution_decide(change_id: UUID, data: sc.ExecutionDecisionIn, ctx: Ctx = D):
    from ..services import execution
    return execution.decide(ctx, change_id, data.approve, data.note)


@router.post("/execution-mode/changes/{change_id}/withdraw", tags=["execution mode"], summary="Take a proposal back")
def execution_withdraw(change_id: UUID, ctx: Ctx = D):
    from ..services import execution
    return execution.withdraw(ctx, change_id)


@router.put("/business-services/{service_id}/execution-mode", tags=["execution mode"],
            summary="Set a business service lower than the organisation (or lift it: CISO)")
def execution_service(service_id: UUID, data: sc.ScopedModeIn, ctx: Ctx = D):
    from ..services import execution
    return execution.set_service_mode(ctx, service_id, data.mode, data.reason, data.apply_to_live)


@router.get("/test-events/{event_id}/execution-mode", tags=["execution mode"], summary="The mode that applies to a test")
def execution_test(event_id: UUID, ctx: Ctx = D):
    from ..services import execution
    return execution.for_test(ctx, event_id)


@router.put("/test-events/{event_id}/execution-mode", tags=["execution mode"],
            summary="Set a test lower (its test manager, at once, with a reason), or lift it back")
def execution_test_set(event_id: UUID, data: sc.ScopedModeIn, ctx: Ctx = D):
    from ..services import execution
    return execution.set_test_mode(ctx, event_id, data.mode, data.reason)


# ---- Activity updates and the bank's own agents ----
@router.post("/test-activities/{activity_id}/updates", status_code=201, tags=["activities"],
             summary="Post a progress note on an activity (owner, test manager or the agent that owns it)")
def post_activity_update(activity_id: UUID, data: sc.ActivityUpdateIn, ctx: Ctx = D):
    return work.post_activity_update(ctx, activity_id, data.message)


@router.post("/test-activities/{activity_id}/runbook/run-requests", status_code=201, tags=["agents"],
             summary="An agent asks for its activity's runbook to run; a person decides")
def request_runbook_run(activity_id: UUID, data: sc.RunRequestIn, ctx: Ctx = D):
    from ..services import agents
    return agents.request_run(ctx, activity_id, data.reason)


@router.post("/run-requests/{request_id}/decision", tags=["agents"], summary="Approve or decline an agent's run request")
def decide_run_request(request_id: UUID, data: sc.RunDecisionIn, ctx: Ctx = D):
    from ..services import agents
    return agents.decide(ctx, request_id, data.approve, data.note)


@router.get("/agents", tags=["agents"], summary="Agents, what they did, and their accountable people (oversight)")
def list_agents(ctx: Ctx = D):
    from ..services import agents
    return agents.overview(ctx)


@router.post("/agents/{agent_id}/suspend", tags=["agents"], summary="Suspend an agent at once")
def suspend_agent(agent_id: UUID, data: sc.SuspendIn, ctx: Ctx = D):
    from ..services import agents
    return agents.suspend(ctx, agent_id, data.reason)


# ---- Runbook automation (Ansible Automation Platform) ----
@router.get("/automation/integrations", tags=["automation"], summary="Automation platforms this organisation has connected")
def automation_integrations(ctx: Ctx = D):
    from ..services import automation
    return automation.integrations(ctx)


@router.get("/automation/integrations/{integration_id}/job-templates", tags=["automation"],
            summary="Job templates the ResilienceAI user may run in AAP")
def automation_templates(integration_id: UUID, search: str = "", ctx: Ctx = D):
    from ..services import automation
    return automation.job_templates(ctx, integration_id, search)


@router.put("/test-activities/{activity_id}/runbook", tags=["automation"], summary="Link an activity to an AAP job template")
def link_runbook(activity_id: UUID, data: sc.RunbookLinkIn, ctx: Ctx = D):
    from ..services import automation
    return automation.link(ctx, activity_id, integration_id=data.integration_id, job_template_id=data.job_template_id,
                           extra_vars=data.extra_vars, timeout_minutes=data.timeout_minutes, launch_mode=data.launch_mode)


@router.delete("/test-activities/{activity_id}/runbook", tags=["automation"], summary="Remove a runbook link that never ran")
def unlink_runbook(activity_id: UUID, ctx: Ctx = D):
    from ..services import automation
    return automation.unlink(ctx, activity_id)


@router.post("/test-activities/{activity_id}/runbook/run", tags=["automation"],
             summary="Approve and launch the linked job template")
def run_runbook(activity_id: UUID, ctx: Ctx = D):
    from ..services import automation
    return automation.run(ctx, activity_id)


@router.post("/automation-runs/{run_id}/cancel", tags=["automation"], summary="Cancel a running job")
def cancel_run(run_id: UUID, ctx: Ctx = D):
    from ..services import automation
    return automation.cancel(ctx, run_id)


@router.get("/test-events/{event_id}/lessons", tags=["lessons"], summary="Lessons from related earlier tests")
def event_lessons(event_id: UUID, ctx: Ctx = D):
    return lessons.for_event(ctx, event_id)


@router.post("/test-events/{event_id}/lessons/{key}/apply", status_code=201, tags=["lessons"],
             summary="Turn a lesson into a readiness condition of this test")
def apply_lesson(event_id: UUID, key: str, data: sc.LessonApplyIn, ctx: Ctx = D):
    return lessons.apply(ctx, event_id, key, title=data.title, owner_user_id=data.owner_user_id,
                         mandatory=data.is_mandatory, evidence_required=data.evidence_required)


@router.post("/test-events/{event_id}/lessons/{key}/dismiss", tags=["lessons"], summary="Set a lesson aside, with a reason")
def dismiss_lesson(event_id: UUID, key: str, data: sc.LessonDismissIn, ctx: Ctx = D):
    return lessons.dismiss(ctx, event_id, key, data.reason)


@router.delete("/test-events/{event_id}/lessons/{key}/decision", tags=["lessons"], summary="Undo setting a lesson aside")
def reopen_lesson(event_id: UUID, key: str, ctx: Ctx = D):
    return lessons.reopen(ctx, event_id, key)


@router.get("/test-events/{event_id}/readiness", tags=["readiness"], summary="Screen 07 — readiness centre")
def readiness(event_id: UUID, ctx: Ctx = D):
    return work.readiness_summary(ctx, event_id)


@router.post("/test-readiness-items/{item_id}/evidence", status_code=201, tags=["evidence"])
def readiness_evidence(item_id: UUID, data: sc.EvidenceIn, ctx: Ctx = D):
    return work.submit_evidence(ctx, readiness_item_id=item_id, data=body(data))


EVIDENCE_TYPES = ("Report", "Screenshot", "Log", "Approval", "ExternalRecord", "Other")


async def _upload(ctx: Ctx, file: UploadFile, evidence_type: str, sha256: Optional[str], supersedes_id: Optional[UUID],
                  activity_id: Optional[UUID] = None, readiness_item_id: Optional[UUID] = None):
    from ..config import settings
    from ..errors import Unprocessable
    if evidence_type not in EVIDENCE_TYPES:
        raise Unprocessable(f"evidence_type must be one of {', '.join(EVIDENCE_TYPES)}")
    data = await file.read(settings.evidence_max_mb * 1024 * 1024 + 1)
    return evidence.upload(ctx, activity_id=activity_id, readiness_item_id=readiness_item_id, filename=file.filename or "",
                           data=data, content_type=file.content_type, evidence_type=evidence_type,
                           client_sha256=sha256, supersedes_id=supersedes_id)


@router.post("/test-evidence/{evidence_id}/legal-hold", tags=["evidence"],
             summary="Place or release a legal hold on an uploaded file (risk, audit, administrator)")
def legal_hold(evidence_id: UUID, data: sc.LegalHoldIn, ctx: Ctx = D):
    return evidence.set_legal_hold(ctx, evidence_id, data.on, data.reason)


@router.post("/test-activities/{activity_id}/evidence/upload", status_code=201, tags=["evidence"],
             summary="Upload an evidence file for an activity (multipart)")
async def upload_activity_evidence(activity_id: UUID, file: UploadFile = File(...), evidence_type: str = Form("Report"),
                                   sha256: Optional[str] = Form(None), supersedes_id: Optional[UUID] = Form(None), ctx: Ctx = D):
    return await _upload(ctx, file, evidence_type, sha256, supersedes_id, activity_id=activity_id)


@router.post("/test-readiness-items/{item_id}/evidence/upload", status_code=201, tags=["evidence"],
             summary="Upload an evidence file for a readiness condition (multipart)")
async def upload_readiness_evidence(item_id: UUID, file: UploadFile = File(...), evidence_type: str = Form("Report"),
                                    sha256: Optional[str] = Form(None), supersedes_id: Optional[UUID] = Form(None), ctx: Ctx = D):
    return await _upload(ctx, file, evidence_type, sha256, supersedes_id, readiness_item_id=item_id)


@router.get("/test-events/{event_id}/evidence", tags=["evidence"], summary="Screen 09 — evidence register")
def evidence_register(event_id: UUID, ctx: Ctx = D):
    return evidence.register(ctx, event_id)


@router.get("/test-evidence/{evidence_id}/download", tags=["evidence"], summary="Download (checksum verified first)")
def download_evidence(evidence_id: UUID, ctx: Ctx = D):
    from urllib.parse import quote
    from fastapi.responses import JSONResponse
    data, item, failure = evidence.download(ctx, evidence_id)
    if failure:
        return JSONResponse(status_code=409, content=failure)
    name = item["filename"] or "evidence"
    # Always served as an attachment with a neutral type, so an uploaded file can never run in the app's origin.
    return Response(content=data, media_type="application/octet-stream", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}",
        "X-Content-Type-Options": "nosniff", "X-Evidence-SHA256": item["checksum"], "Cache-Control": "no-store"})


@router.post("/test-evidence/{evidence_id}/verify", tags=["evidence"], summary="Re-check a stored file against its checksum")
def verify_evidence(evidence_id: UUID, ctx: Ctx = D):
    return evidence.verify(ctx, evidence_id)


@router.post("/test-evidence/{evidence_id}/precheck", tags=["evidence"],
             summary="Run the evidence pre-check again (rules, plus the model when enabled)")
def rerun_precheck(evidence_id: UUID, ctx: Ctx = D):
    from ..ai import prechecks
    return prechecks.rerun(ctx, evidence_id)


@router.post("/test-evidence/{evidence_id}/precheck/feedback", tags=["evidence"],
             summary="Say whether one pre-check finding is right or wrong")
def precheck_feedback(evidence_id: UUID, data: sc.PrecheckFeedbackIn, ctx: Ctx = D):
    from ..ai import prechecks
    return prechecks.feedback(ctx, evidence_id, data.key, data.verdict, data.note)


@router.post("/test-evidence/{evidence_id}/review", tags=["evidence"])
def review_evidence(evidence_id: UUID, data: sc.ReviewIn, ctx: Ctx = D):
    return work.review_evidence(ctx, evidence_id, data.accept, data.comment)


# ---- Approvals ---------------------------------------------------------------
@router.post("/test-events/{event_id}/approvals", status_code=201, tags=["approvals"])
def approve(event_id: UUID, data: sc.ApprovalIn, ctx: Ctx = D, idempotency_key: Optional[str] = Header(default=None)):
    return idempotency.run(ctx, idempotency_key, f"approval:{event_id}", data.model_dump(),
                           lambda: work.record_approval(ctx, event_id, body(data)))


@router.get("/test-events/{event_id}/decision-records", tags=["approvals"],
            summary="Sealed go/no-go decision records with dissent and verification")
def decision_records(event_id: UUID, ctx: Ctx = D):
    return decisions.list_records(ctx, event_id)


@router.post("/decision-records/{record_id}/dissent", status_code=201, tags=["approvals"],
             summary="Add your dissent or concern to a decision (append-only)")
def add_dissent(record_id: UUID, data: sc.LaterDissentIn, ctx: Ctx = D):
    return decisions.add_dissent(ctx, record_id, data.kind, data.reason)


@router.get("/test-events/{event_id}/replay", tags=["approvals"],
            summary="The test as it stood at a moment, rebuilt from the audit trail")
def replay(event_id: UUID, at: Optional[datetime] = None, ctx: Ctx = D):
    return decisions.replay(ctx, event_id, at)


@router.get("/test-events/{event_id}/audit-pack", tags=["approvals"],
            summary="ZIP of decision records, audit records, timeline, manifest and an offline verifier")
def audit_pack(event_id: UUID, ctx: Ctx = D):
    data, name = decisions.audit_pack(ctx, event_id)
    return Response(content=data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/test-events/{event_id}/approval-requests", tags=["approvals"])
def request_approval(event_id: UUID, data: sc.ApprovalRequestIn, ctx: Ctx = D):
    return work.request_approval(ctx, event_id, data.approval_type, data.approver_user_ids)


# ---- Live coordination -------------------------------------------------------
@router.post("/test-events/{event_id}/announcements", status_code=201, tags=["live"])
def announce(event_id: UUID, data: sc.AnnouncementIn, ctx: Ctx = D):
    return work.announce(ctx, event_id, data.message)


@router.post("/test-events/{event_id}/logs", status_code=201, tags=["live"])
def add_log(event_id: UUID, data: sc.LogIn, ctx: Ctx = D):
    return work.add_log_entry(ctx, event_id, body(data))


@router.patch("/test-milestones/{milestone_id}", tags=["live"])
def patch_milestone(milestone_id: UUID, data: sc.MilestonePatch, ctx: Ctx = D):
    return work.update_milestone(ctx, milestone_id, body(data))


# ---- Issues, remediation, measurements --------------------------------------
@router.post("/test-events/{event_id}/issues", status_code=201, tags=["findings"])
def create_issue(event_id: UUID, data: sc.IssueIn, ctx: Ctx = D):
    return work.create_issue(ctx, event_id, body(data))


@router.patch("/test-issues/{issue_id}", tags=["findings"])
def patch_issue(issue_id: UUID, data: sc.IssuePatch, ctx: Ctx = D):
    return work.update_issue(ctx, issue_id, body(data))


@router.post("/test-issues/{issue_id}/remediation-actions", status_code=201, tags=["findings"])
def create_remediation(issue_id: UUID, data: sc.RemediationIn, ctx: Ctx = D):
    return work.create_remediation(ctx, issue_id, body(data))


@router.patch("/test-remediation-actions/{action_id}", tags=["findings"])
def patch_remediation(action_id: UUID, data: sc.RemediationPatch, ctx: Ctx = D):
    return work.update_remediation(ctx, action_id, body(data))


@router.post("/test-events/{event_id}/measurements", status_code=201, tags=["measurements"])
def record_measurement(event_id: UUID, data: sc.MeasurementIn, ctx: Ctx = D):
    return work.record_measurement(ctx, event_id, body(data))


@router.post("/test-measurements/{measurement_id}/validate", tags=["measurements"])
def validate_measurement(measurement_id: UUID, ctx: Ctx = D):
    return work.validate_measurement(ctx, measurement_id)
