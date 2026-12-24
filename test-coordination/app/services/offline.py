"""The offline pack: what a team needs to run a test when ResilienceAI, email or chat are unreachable.

A PDF or an Excel workbook per test, downloaded before go-live (people are reminded when the test is marked ready):

    the test        window, stage, criticality, managers, execution mode, recovery targets, business services
    contacts        every stakeholder with role, team, email and phone, plus the test manager, owner and alternates
    sequence        the activities in the order they can run (dependencies first), owner, planned time, runbook
    readiness       each condition and its state when the pack was made
    milestones      planned times
    if sign-in fails  the break-glass holders (names only: credentials are kept in the vault, never here)

Each pack carries a fingerprint of its content. The test shows when the latest pack was downloaded, by whom, and
whether the plan has changed since (then a fresh pack is needed). Downloads are audited. Both formats carry the same
content and fingerprint, so either one counts as the current pack. The workbook adds blank "Done at" and "Notes"
columns, so the team can log progress offline and upload it as evidence afterwards.
"""
from __future__ import annotations

import hashlib
import io
import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import and_, desc, select, update

from ..db import t
from ..domain.enums import LifecycleStatus as S
from ..errors import Forbidden, Unprocessable
from ..security import Ctx
from . import audit
from .common import event, now


def _plan(ctx: Ctx, ev: dict) -> dict:
    """Everything the pack shows, as plain data (the fingerprint is taken from this)."""
    u, st, tm = t("users"), t("test_stakeholders"), t("teams")
    a, dep, ri, ms = t("test_activities"), t("test_dependencies"), t("test_readiness_items"), t("test_milestones")
    sc, rb, bg = t("test_scope_items"), t("activity_runbooks"), t("break_glass_accounts")
    people = {r.id: r for r in ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email, u.c.phone))}
    teams = {r.id: r.name for r in ctx.conn.execute(select(tm.c.id, tm.c.name))}

    def person(uid):
        p = people.get(uid)
        return {"name": p.display_name, "email": p.email, "phone": p.phone} if p else None

    stakeholders = []
    for s in ctx.conn.execute(select(st).where(and_(st.c.event_id == ev["id"], st.c.is_active))
                              .order_by(st.c.event_role)).mappings():
        p = person(s["user_id"]) or {}
        stakeholders.append({"id": str(s["id"]), **p, "role": s["event_role"], "team": teams.get(s["team_id"]),
                             "alternate": (person(s["alternate_user_id"]) or {}).get("name"),
                             "acknowledged": bool(s["acknowledged_at"])})
    owner_of = {s["id"]: s for s in stakeholders}
    acts = [dict(r) for r in ctx.conn.execute(select(a).where(a.c.event_id == ev["id"])).mappings()]
    deps = [(r.predecessor_activity_id, r.successor_activity_id)
            for r in ctx.conn.execute(select(dep.c.predecessor_activity_id, dep.c.successor_activity_id)
                                      .where(dep.c.event_id == ev["id"]))]
    runbooks = {r.activity_id: r.job_template_name for r in ctx.conn.execute(
        select(rb.c.activity_id, rb.c.job_template_name).where(rb.c.activity_id.in_([x["id"] for x in acts])))} if acts else {}
    code = {x["id"]: x["activity_code"] for x in acts}
    # Dependencies first; ties by planned start, then code.
    order, placed, pending = [], set(), sorted(acts, key=lambda x: (x["planned_start_at"] or datetime.max.replace(tzinfo=ev["planned_start_at"].tzinfo), x["activity_code"]))
    while pending:
        ready = [x for x in pending if all(p in placed for p, s in deps if s == x["id"])]
        nxt = ready[0] if ready else pending[0]            # a cycle can't be stored, but never loop forever
        order.append(nxt)
        placed.add(nxt["id"])
        pending.remove(nxt)
    sequence = [{"code": x["activity_code"], "title": x["title"], "description": x["description"], "status": x["status"],
                 "owner": (owner_of.get(str(x["stakeholder_id"])) or {}).get("name"),
                 "owner_phone": (owner_of.get(str(x["stakeholder_id"])) or {}).get("phone"),
                 "planned_start_at": x["planned_start_at"], "due_at": x["due_at"],
                 "after": [code[p] for p, s in deps if s == x["id"] and p in code], "runbook": runbooks.get(x["id"])}
                for x in order]
    readiness = [{"reference": r["reference"], "title": r["title"], "status": r["status"], "mandatory": r["is_mandatory"],
                  "owner": (person(r["owner_user_id"]) or {}).get("name"), "team": teams.get(r["owning_team_id"])}
                 for r in ctx.conn.execute(select(ri).where(ri.c.event_id == ev["id"]).order_by(ri.c.reference, ri.c.title)).mappings()]
    milestones = [{"title": m["title"], "planned_at": m["planned_at"], "status": m["status"]}
                  for m in ctx.conn.execute(select(ms).where(ms.c.event_id == ev["id"]).order_by(ms.c.sequence_number)).mappings()]
    services = [r.name for r in ctx.conn.execute(select(sc.c.name).where(sc.c.event_id == ev["id"]).order_by(sc.c.name))]
    holders = [people[r.user_id].display_name for r in ctx.conn.execute(select(bg.c.user_id).where(bg.c.disabled_at.is_(None)))
               if r.user_id in people]
    from .execution import effective
    return {"event": {"code": ev["event_code"], "title": ev["title"], "stage": ev["lifecycle_status"],
                      "criticality": ev["criticality"], "category": ev["category"], "timezone": ev["timezone"],
                      "planned_start_at": ev["planned_start_at"], "planned_end_at": ev["planned_end_at"],
                      "rto_target_minutes": ev.get("rto_target_minutes"), "rpo_target_minutes": ev.get("rpo_target_minutes"),
                      "execution_mode": effective(ctx.conn, ev)["mode"]},
            "test_manager": person(ev["test_manager_user_id"]), "owner": person(ev["owner_user_id"]),
            "services": services, "stakeholders": stakeholders, "sequence": sequence, "readiness": readiness,
            "milestones": milestones, "break_glass_holders": sorted(holders)}


def fingerprint(plan: dict) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True, default=str).encode()).hexdigest()


def _can(ctx: Ctx, ev: dict) -> None:
    if ctx.me.is_agent or ctx.me.is_automation:
        raise Forbidden("Offline packs are for people")
    if ctx.me.is_external:
        raise Forbidden("The offline pack lists everyone's contact details, so it isn't available to external vendors")
    if ev["lifecycle_status"] in (S.CANCELLED.value,):
        raise Unprocessable("This test was cancelled")


def status(ctx: Ctx, event_id: UUID) -> dict:
    ev = event(ctx, event_id)
    _can(ctx, ev)
    au, u = t("test_event_audit"), t("users")
    last = ctx.conn.execute(select(au.c.occurred_at, au.c.new_values, u.c.display_name).outerjoin(u, u.c.id == au.c.actor_user_id)
                            .where(and_(au.c.event_id == event_id, au.c.action == "offline_pack.downloaded"))
                            .order_by(desc(au.c.seq)).limit(1)).mappings().first()
    me_phone = ctx.conn.execute(select(u.c.phone).where(u.c.id == ctx.me.user_id)).scalar()
    plan = _plan(ctx, ev)
    current = fingerprint(plan)
    missing = sorted({s["name"] for s in plan["stakeholders"] if s.get("name") and not s.get("phone")})
    return {"current_fingerprint": current,
            "last_download": {"at": last["occurred_at"], "by": last["display_name"],
                              "fingerprint": (last["new_values"] or {}).get("fingerprint"),
                              "format": (last["new_values"] or {}).get("format", "pdf"),
                              "up_to_date": (last["new_values"] or {}).get("fingerprint") == current} if last else None,
            "my_phone": me_phone, "missing_phones": missing,
            "advice": "Download it before go-live and keep it where you can reach it without ResilienceAI."}


def _prepare(ctx: Ctx, event_id: UUID) -> tuple[dict, str]:
    ev = event(ctx, event_id)
    _can(ctx, ev)
    plan = _plan(ctx, ev)
    return plan, fingerprint(plan)


def _downloaded(ctx: Ctx, event_id: UUID, plan: dict, fp: str, fmt: str) -> None:
    audit.record(ctx, "offline_pack.downloaded", "Event", event_id, event_id=event_id,
                 new={"fingerprint": fp, "stage": plan["event"]["stage"], "format": fmt})


def pdf(ctx: Ctx, event_id: UUID) -> tuple[bytes, str]:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .reports import _dt, _tenant_name, _txt
    plan, fp = _prepare(ctx, event_id)
    e, tz = plan["event"], plan["event"]["timezone"]
    generated = now()

    INK, MUTED, LINE, BAD = colors.HexColor("#16233b"), colors.HexColor("#4b5768"), colors.HexColor("#d3d9d0"), colors.HexColor("#b42318")
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["Normal"], fontName="Helvetica", fontSize=9, leading=12, textColor=INK)
    small = ParagraphStyle("s", parent=body, fontSize=7.5, leading=9.5, textColor=MUTED)
    h1 = ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=16, leading=20)
    h2 = ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=11, leading=14, spaceBefore=9, spaceAfter=3)
    cell = ParagraphStyle("c", parent=body, fontSize=8, leading=10)
    cellb = ParagraphStyle("cb", parent=cell, fontName="Helvetica-Bold")

    def P(v, s=cell):
        return Paragraph(_txt(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br/>"), s)

    W = landscape(A4)[0] - 30 * mm

    def table(header, rows, widths):
        tb = Table([[P(h, cellb) for h in header]] + [[P(c) for c in r] for r in rows] or [[P("None")]],
                   colWidths=[W * w for w in widths], repeatRows=1)
        tb.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, INK), ("LINEBELOW", (0, 1), (-1, -1), 0.3, LINE),
                                ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 3),
                                ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5)]))
        return tb

    def who(p):
        return "-" if not p else p["name"] + "".join(f"\n{x}" for x in (p.get("phone"), p.get("email")) if x)

    story = [Paragraph(_txt(f"{_tenant_name(ctx)}  |  Offline pack for use when ResilienceAI is unavailable"), small),
             Paragraph(_txt(f"{e['code']}  {e['title']}"), h1),
             Paragraph(_txt(f"Made {_dt(generated, tz)} ({tz}) by {ctx.me.display_name}, when the test was {e['stage']}. "
                            "Printed copies go out of date: use the live system again as soon as it is reachable."),
                       ParagraphStyle("w", parent=body, textColor=BAD, fontName="Helvetica-Bold")),
             Spacer(1, 6)]
    rto = f"{e['rto_target_minutes']} minutes" if e["rto_target_minutes"] else "not set"
    rpo = f"{e['rpo_target_minutes']} minutes" if e["rpo_target_minutes"] else "not set"
    facts = [["Window", f"{_dt(e['planned_start_at'], tz)} to {_dt(e['planned_end_at'], tz)} ({tz})", "Criticality", e["criticality"]],
             ["Test manager", who(plan["test_manager"]), "Owner", who(plan["owner"])],
             ["Recovery targets", f"RTO {rto}; RPO {rpo}", "Execution mode", e["execution_mode"]],
             ["Business services", ", ".join(plan["services"]) or "-", "Category", e["category"]]]
    ft = Table([[P(a, cellb), P(b), P(c, cellb), P(d)] for a, b, c, d in facts], colWidths=[W * .14, W * .42, W * .14, W * .30])
    ft.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.3, LINE),
                            ("LEFTPADDING", (0, 0), (-1, -1), 3), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story.append(ft)

    story.append(Paragraph("Contacts", h2))
    story.append(table(["Name", "Role", "Team", "Phone", "Email", "Alternate"],
                       [[s.get("name"), s["role"], s.get("team") or "-", s.get("phone") or "not given", s.get("email") or "-",
                         s.get("alternate") or "-"] for s in plan["stakeholders"]],
                       [.18, .17, .17, .14, .22, .12]))

    story.append(Paragraph("Sequence of activities", h2))
    story.append(Paragraph(_txt("In the order they can run: an activity starts once those in 'After' are done. "
                                "Runbooks run in the bank's Ansible Automation Platform; if it is unavailable, do the step by "
                                "hand and keep evidence to upload later."), small))
    story.append(table(["#", "Activity", "Owner", "Planned", "After", "Runbook", "Status when made"],
                       [[i, f"{x['code']}  {x['title']}" + (f"\n{x['description']}" if x["description"] else ""),
                         (x["owner"] or "-") + (f"\n{x['owner_phone']}" if x["owner_phone"] else ""),
                         _dt(x["planned_start_at"], tz, "%d %b %H:%M") if x["planned_start_at"]
                         else (f"due {_dt(x['due_at'], tz, '%d %b %H:%M')}" if x["due_at"] else "-"),
                         ", ".join(x["after"]) or "-", x["runbook"] or "-", x["status"]]
                        for i, x in enumerate(plan["sequence"], start=1)],
                       [.04, .38, .15, .1, .1, .13, .1]))

    if plan["milestones"]:
        story.append(Paragraph("Milestones", h2))
        story.append(table(["Milestone", "Planned", "Status when made"],
                           [[m["title"], _dt(m["planned_at"], tz), m["status"]] for m in plan["milestones"]], [.6, .25, .15]))
    story.append(Paragraph("Readiness", h2))
    story.append(table(["Ref", "Condition", "Owner", "Team", "Mandatory", "Status when made"],
                       [[r["reference"] or "-", r["title"], r["owner"] or "Test manager", r["team"] or "-",
                         "Yes" if r["mandatory"] else "No", r["status"]] for r in plan["readiness"]],
                       [.08, .4, .16, .16, .08, .12]))
    story.append(Paragraph("If you can't sign in", h2))
    story.append(P(("If Microsoft sign-in is down, a break-glass holder can open ResilienceAI with a second holder's approval: "
                    + ", ".join(plan["break_glass_holders"]) + ". Their credentials are in the bank's vault, never in this pack.")
                   if plan["break_glass_holders"] else
                   "No break-glass holders are set up. If Microsoft sign-in is down, coordinate from this pack.", body))
    story.append(Spacer(1, 8))
    story.append(Paragraph(_txt(f"Fingerprint {fp[:16]}: the test page shows whether this pack is still current."), small))

    def frame(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(15 * mm, 8 * mm, _txt(f"{e['code']}  |  Offline pack made {_dt(generated, tz)} ({tz})  |  {fp[:16]}"))
        canvas.drawRightString(landscape(A4)[0] - 15 * mm, 8 * mm, f"Page {doc.page}")
        canvas.restoreState()

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm, topMargin=12 * mm,
                      bottomMargin=14 * mm, title=f"{e['code']} offline pack", author="ResilienceAI").build(story, onFirstPage=frame, onLaterPages=frame)
    _downloaded(ctx, event_id, plan, fp, "pdf")
    return buf.getvalue(), f"{e['code']}-offline-pack.pdf"


def xlsx(ctx: Ctx, event_id: UUID) -> tuple[bytes, str]:
    """The same pack as an Excel workbook: one sheet per section, filterable, with columns to log progress offline."""
    from zoneinfo import ZoneInfo

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    from .reports import _tenant_name
    plan, fp = _prepare(ctx, event_id)
    e, tz = plan["event"], plan["event"]["timezone"]
    zone, generated = ZoneInfo(tz), now()

    def local(v):                       # Excel has no time zones: show the test's local time, as the PDF does
        if not v:
            return None
        if isinstance(v, str):
            v = datetime.fromisoformat(v.replace("Z", "+00:00"))
        return v.astimezone(zone).replace(tzinfo=None)

    F = "Arial"
    base, bold, head = Font(name=F, size=10), Font(name=F, size=10, bold=True), Font(name=F, size=10, bold=True, color="FFFFFF")
    title, warn, muted = Font(name=F, size=14, bold=True), Font(name=F, size=10, bold=True, color="B42318"), Font(name=F, size=9, color="4B5768")
    head_fill, fill_in = PatternFill("solid", fgColor="16233B"), PatternFill("solid", fgColor="FFF4C2")
    line = Border(bottom=Side(style="thin", color="D3D9D0"))
    wrap = Alignment(wrap_text=True, vertical="top")
    DT = "dd mmm yyyy hh:mm"

    wb = Workbook()

    def sheet(name, header, rows, widths, dates=(), to_fill=(), intro=None):
        ws = wb.create_sheet(name)
        r0 = 1
        if intro:
            ws.cell(1, 1, intro).font = muted
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(header))
            ws.cell(1, 1).alignment = wrap
            ws.row_dimensions[1].height = 30
            r0 = 3
        for c, h in enumerate(header, 1):
            x = ws.cell(r0, c, h)
            x.font, x.fill, x.alignment = head, head_fill, wrap
        for i, row in enumerate(rows, r0 + 1):
            for c, v in enumerate(row, 1):
                x = ws.cell(i, c, v)
                x.font, x.alignment, x.border = base, wrap, line
                if c in dates and v is not None:
                    x.number_format = DT
                if c in to_fill:
                    x.fill = fill_in
        if not rows:
            ws.cell(r0 + 1, 1, "None").font = muted
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
        ws.freeze_panes = ws.cell(r0 + 1, 1)
        if rows:
            ws.auto_filter.ref = f"A{r0}:{get_column_letter(len(header))}{r0 + len(rows)}"
        ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = f"{r0}:{r0}"
        ws.oddFooter.left.text = f"{e['code']} offline pack made {generated.astimezone(zone):%d %b %Y %H:%M} ({tz})"
        ws.oddFooter.right.text = "Page &P of &N"
        return ws

    # The test: facts, the warning, sign-in fallback and the fingerprint
    ws = wb.active
    ws.title = "Test"

    def who(p):
        return "-" if not p else ", ".join(x for x in (p["name"], p.get("phone"), p.get("email")) if x)

    rto = f"{e['rto_target_minutes']} minutes" if e["rto_target_minutes"] else "not set"
    rpo = f"{e['rpo_target_minutes']} minutes" if e["rpo_target_minutes"] else "not set"
    rows = [(f"{_tenant_name(ctx)}: offline pack for use when ResilienceAI is unavailable", muted),
            (f"{e['code']}  {e['title']}", title),
            (f"Made {generated.astimezone(zone):%d %b %Y, %H:%M} ({tz}) by {ctx.me.display_name}, when the test was "
             f"{e['stage']}. Copies go out of date: use the live system again as soon as it is reachable.", warn), None]
    for i, r in enumerate(rows, 1):
        if r:
            ws.cell(i, 1, r[0]).font = r[1]
            ws.merge_cells(start_row=i, start_column=1, end_row=i, end_column=2)
            ws.cell(i, 1).alignment = wrap
    ws.row_dimensions[3].height = 30
    facts = [("Window starts", local(e["planned_start_at"])), ("Window ends", local(e["planned_end_at"])), ("Time zone", tz),
             ("Stage when made", e["stage"]), ("Criticality", e["criticality"]), ("Category", e["category"]),
             ("Test manager", who(plan["test_manager"])), ("Owner", who(plan["owner"])),
             ("Recovery time objective (RTO)", rto), ("Recovery point objective (RPO)", rpo),
             ("Execution mode", e["execution_mode"]), ("Business services", ", ".join(plan["services"]) or "-"),
             ("If you can't sign in", ("If Microsoft sign-in is down, a break-glass holder can open ResilienceAI with a second "
                                       "holder's approval: " + ", ".join(plan["break_glass_holders"]) + ". Their credentials are "
                                       "in the bank's vault, never in this pack.") if plan["break_glass_holders"] else
              "No break-glass holders are set up. If Microsoft sign-in is down, coordinate from this pack."),
             ("Runbooks unavailable?", "Runbooks run in the bank's Ansible Automation Platform. If it is unavailable, do the "
                                       "step by hand, log it on the Sequence sheet and keep evidence to upload later."),
             ("Fingerprint", f"{fp[:16]} (the test page shows whether this pack is still current)")]
    for i, (k, v) in enumerate(facts, 5):
        a, b = ws.cell(i, 1, k), ws.cell(i, 2, v)
        a.font, b.font, a.alignment, b.alignment, a.border, b.border = bold, base, wrap, wrap, line, line
        if isinstance(v, datetime):
            b.number_format = DT
            b.alignment = Alignment(horizontal="left", vertical="top")
    ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 30, 100
    ws.page_setup.orientation, ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = "landscape", 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True

    sheet("Contacts", ["Name", "Role", "Team", "Phone", "Email", "Alternate"],
          [[s.get("name"), s["role"], s.get("team") or "-", s.get("phone") or "not given", s.get("email") or "-",
            s.get("alternate") or "-"] for s in plan["stakeholders"]], [24, 20, 24, 18, 32, 22])
    sheet("Sequence", ["#", "Code", "Activity", "Details", "Owner", "Owner phone", "Planned start", "Due", "After",
                       "Runbook", "Status when made", "Done at", "Done by", "Notes"],
          [[i, x["code"], x["title"], x["description"] or "", x["owner"] or "-", x["owner_phone"] or "",
            local(x["planned_start_at"]), local(x["due_at"]), ", ".join(x["after"]) or "-", x["runbook"] or "-",
            x["status"], None, None, None] for i, x in enumerate(plan["sequence"], start=1)],
          [5, 10, 30, 36, 18, 16, 17, 17, 12, 22, 14, 17, 16, 36], dates=(7, 8), to_fill=(12, 13, 14),
          intro="In the order they can run: an activity starts once those in 'After' are done. "
                "Fill in the yellow columns as you go (Done at in the test's local time). When ResilienceAI is back, "
                "the test manager imports this file on the test: Overview, Offline pack, Import offline progress.")
    sheet("Readiness", ["Ref", "Condition", "Owner", "Team", "Mandatory", "Status when made"],
          [[r["reference"] or "-", r["title"], r["owner"] or "Test manager", r["team"] or "-",
            "Yes" if r["mandatory"] else "No", r["status"]] for r in plan["readiness"]], [10, 50, 22, 24, 11, 16])
    sheet("Milestones", ["Milestone", "Planned", "Status when made"],
          [[m["title"], local(m["planned_at"]), m["status"]] for m in plan["milestones"]], [50, 18, 16], dates=(2,))

    wb.properties.title, wb.properties.creator = f"{e['code']} offline pack", "ResilienceAI"
    buf = io.BytesIO()
    wb.save(buf)
    _downloaded(ctx, event_id, plan, fp, "xlsx")
    return buf.getvalue(), f"{e['code']}-offline-pack.xlsx"


def set_my_phone(ctx: Ctx, phone: str | None) -> dict:
    if ctx.me.is_agent or ctx.me.is_automation:
        raise Forbidden("Only people have a phone number here")
    p = (phone or "").strip()
    if p and (len(p) < 6 or not all(ch.isdigit() or ch in "+ -()." for ch in p)):
        raise Unprocessable("Use digits, spaces and + - ( ) only, for example +91 98200 12345")
    u = t("users")
    ctx.conn.execute(update(u).where(u.c.id == ctx.me.user_id).values(phone=p or None))
    audit.record(ctx, "user.phone_set", "User", ctx.me.user_id, new={"set": bool(p)})
    return {"phone": p or None}
