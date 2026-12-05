"""The bank's own readiness checklist, imported into a test, and owning teams.

Import: an Excel (.xlsx) or CSV file, one condition per row. Columns are recognised by their usual names, in any order;
others are ignored and listed. A preview shows exactly what would be added; nothing is written until the test
manager confirms, with the same file. Rows already in the test (same title) are skipped, so a file can be imported
again after changes.

    Recognised columns (case and punctuation ignored)
      condition   Condition, Item, Check, Checklist item, Readiness item, Title, Task, Control       (required)
      description Description, Details, Notes, Acceptance criteria, How to verify
      team        Owning team, Team, Responsible team, Owner team, Department, Function
      owner       Owner, Owner email, Responsible, Assignee, Accountable
      mandatory   Mandatory, Required, Must have, Critical          (Y / Yes / True / 1 / Mandatory: mandatory)
      evidence    Evidence required, Evidence, Proof required       (Y / Yes / True / 1: evidence required)
      reference   Ref, Reference, ID, Item no, #, Number
      category    Category, Phase, Section, Area, Stage

Owning teams: each condition can belong to one of the bank's teams. Without a named owner, the team lead owns it.
The test manager, or the lead of the owning team, can hand a condition to someone else, or to another team.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from uuid import UUID

from sqlalchemy import and_, func, insert, select, update

from ..db import t
from ..domain.enums import LifecycleStatus as S
from ..errors import Conflict, Forbidden, NotFound, Unprocessable
from ..security import Ctx
from . import audit, notifications
from .common import child_of_event, event, log, now

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 500
OPEN_FOR_EDIT = (S.DRAFT.value, S.PLANNED.value, S.MOBILISING.value, S.READINESS.value)

COLUMNS = {
    "title": ["condition", "item", "check", "checklistitem", "readinessitem", "readinesscondition", "title", "task",
              "control", "checkpoint", "requirement"],
    "description": ["description", "details", "notes", "acceptancecriteria", "howtoverify", "verification", "comments"],
    "team": ["owningteam", "team", "responsibleteam", "ownerteam", "department", "function", "group"],
    "owner": ["owner", "owneremail", "responsible", "assignee", "accountable", "responsibleperson", "email"],
    "mandatory": ["mandatory", "required", "musthave", "critical", "ismandatory"],
    "evidence": ["evidencerequired", "evidence", "proofrequired", "evidenceneeded"],
    "reference": ["ref", "reference", "id", "itemno", "no", "number", "checkid", "refno"],
    "category": ["category", "phase", "section", "area", "stage", "domain"],
}
YES = {"y", "yes", "true", "1", "mandatory", "required", "x", "✓", "must"}
NO = {"n", "no", "false", "0", "optional", "nice to have", ""}


def _key(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def _read_rows(filename: str, data: bytes) -> list[list[str]]:
    if not data:
        raise Unprocessable("The file is empty")
    if len(data) > MAX_BYTES:
        raise Unprocessable("The file is larger than 2 MB")
    name = (filename or "").lower()
    if name.endswith(".xlsx") or data[:2] == b"PK":
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise Unprocessable("This doesn't look like a readable Excel (.xlsx) file")
        ws = wb.worksheets[0]
        rows = [["" if v is None else str(v).strip() for v in r] for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    if name.endswith((".xls", ".xlsm")):
        raise Unprocessable("Save the checklist as .xlsx or .csv first")
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise Unprocessable("The CSV file isn't UTF-8 or Windows text")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text), dialect)]


def _map_header(rows: list[list[str]]) -> tuple[int, dict[str, int], list[str]]:
    """Find the header row (the first of the top ten rows with a recognisable condition column)."""
    aliases = {a: field for field, names in COLUMNS.items() for a in names}
    for i, r in enumerate(rows[:10]):
        found: dict[str, int] = {}
        for j, h in enumerate(r):
            f = aliases.get(_key(h))
            if f and f not in found:
                found[f] = j
        if "title" in found:
            unmapped = [h for j, h in enumerate(r) if h and j not in found.values()]
            return i, found, unmapped
    raise Unprocessable("No condition column found. Name one column Condition, Item, Check or Title; "
                        "see the checklist template for all recognised columns")


def _yes(v: str, default: bool) -> tuple[bool, str | None]:
    s = (v or "").strip().lower()
    if s in YES:
        return True, None
    if s in NO:
        return (default if s == "" else False), None
    return default, f"'{v}' isn't yes or no; {'mandatory' if default else 'optional'} assumed"


def _plan(ctx: Ctx, ev: dict, filename: str, data: bytes) -> dict:
    rows = _read_rows(filename, data)
    hi, cols, unmapped = _map_header(rows)
    body = [r for r in rows[hi + 1:] if any(c for c in r)]
    if len(body) > MAX_ROWS:
        raise Unprocessable(f"The checklist has {len(body)} rows; at most {MAX_ROWS} can be imported at once")
    tm, u, ri = t("teams"), t("users"), t("test_readiness_items")
    teams = {r.name.strip().lower(): r for r in ctx.conn.execute(select(tm.c.id, tm.c.name, tm.c.lead_user_id))}
    users = [r for r in ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email).where(u.c.is_active))]
    by_email = {(r.email or "").lower(): r for r in users if r.email}
    by_name: dict[str, list] = {}
    for r in users:
        by_name.setdefault(r.display_name.strip().lower(), []).append(r)
    existing = {x.lower() for (x,) in ctx.conn.execute(select(func.trim(ri.c.title)).where(ri.c.event_id == ev["id"]))}
    names = {r.id: r.display_name for r in users}
    seen: set[str] = set()
    out = []

    def cell(r, f):
        j = cols.get(f)
        return r[j].strip() if j is not None and j < len(r) and r[j] is not None else ""

    for n, r in enumerate(body, start=hi + 2):
        title = cell(r, "title")
        notes: list[str] = []
        problems: list[str] = []
        action = "add"
        if not title:
            problems.append("No condition text")
        elif len(title) > 250:
            problems.append("Condition is longer than 250 characters")
        if title and title.lower() in existing:
            action, notes = "skip", ["Already in this test"]
        elif title and title.lower() in seen:
            action, notes = "skip", ["Repeated earlier in the file"]
        if title:
            seen.add(title.lower())
        mandatory, why = _yes(cell(r, "mandatory"), True)
        if why:
            notes.append(why)
        evidence, why = _yes(cell(r, "evidence"), False)
        if why:
            notes.append(why)
        team_name, team = cell(r, "team"), None
        if team_name:
            team = teams.get(team_name.lower())
            if not team:
                notes.append(f"No team called '{team_name}'; left without a team")
        owner_text, owner = cell(r, "owner"), None
        if owner_text:
            owner = by_email.get(owner_text.lower())
            if not owner:
                match = by_name.get(owner_text.lower(), [])
                if len(match) == 1:
                    owner = match[0]
                elif len(match) > 1:
                    notes.append(f"More than one person called '{owner_text}'; use their email")
                else:
                    notes.append(f"No active person '{owner_text}'")
        owner_id = owner.id if owner else (team.lead_user_id if team else None)
        if not owner and team and team.lead_user_id:
            notes.append(f"Owned by the team lead, {names.get(team.lead_user_id)}")
        if problems:
            action = "error"
        out.append({"line": n, "title": title, "description": cell(r, "description") or None,
                    "reference": (cell(r, "reference") or None) and cell(r, "reference")[:60],
                    "category": (cell(r, "category") or None) and cell(r, "category")[:100],
                    "team_id": team.id if team else None, "team": team.name if team else (team_name or None),
                    "owner_user_id": owner_id, "owner": names.get(owner_id), "is_mandatory": mandatory,
                    "evidence_required": evidence, "action": action, "notes": notes, "problems": problems})
    if not out:
        raise Unprocessable("The checklist has a header row but no conditions under it")
    counts = {k: sum(1 for x in out if x["action"] == k) for k in ("add", "skip", "error")}
    return {"filename": filename, "sha256": hashlib.sha256(data).hexdigest(), "header_row": hi + 1,
            "columns": {f: rows[hi][j] for f, j in cols.items()}, "ignored_columns": unmapped,
            "rows": out, "counts": counts}


def _editable(ctx: Ctx, event_id: UUID) -> dict:
    from .. import authz
    ev = event(ctx, event_id)
    authz.require_manage(ctx, ev)
    if ev["lifecycle_status"] not in OPEN_FOR_EDIT:
        raise Conflict("Readiness conditions can only be imported before the test is Ready")
    return ev


def preview(ctx: Ctx, event_id: UUID, filename: str, data: bytes) -> dict:
    return _plan(ctx, _editable(ctx, event_id), filename, data)


def import_checklist(ctx: Ctx, event_id: UUID, filename: str, data: bytes) -> dict:
    ev = _editable(ctx, event_id)
    plan = _plan(ctx, ev, filename, data)
    ri = t("test_readiness_items")
    added = []
    for x in plan["rows"]:
        if x["action"] != "add":
            continue
        added.append(ctx.conn.execute(insert(ri).values(
            tenant_id=ctx.me.tenant_id, event_id=event_id, title=x["title"], description=x["description"],
            owner_user_id=x["owner_user_id"], owning_team_id=x["team_id"], category=x["category"],
            reference=x["reference"], is_mandatory=x["is_mandatory"], evidence_required=x["evidence_required"],
            source="Import").returning(ri.c.id)).scalar_one())
    audit.record(ctx, "readiness.checklist_imported", "Event", event_id, event_id=event_id,
                 new={"file": filename, "sha256": plan["sha256"], **plan["counts"]})
    log(ctx, event_id, "Status", f"{len(added)} readiness condition(s) imported from {filename} by {ctx.me.display_name}"
        + (f"; {plan['counts']['skip']} already present" if plan["counts"]["skip"] else "")
        + (f"; {plan['counts']['error']} row(s) with problems not imported" if plan["counts"]["error"] else ""))
    owners = {x["owner_user_id"] for x in plan["rows"] if x["action"] == "add" and x["owner_user_id"]}
    for uid in owners:
        n = sum(1 for x in plan["rows"] if x["action"] == "add" and x["owner_user_id"] == uid)
        notifications.enqueue(ctx, "assignment", event=ev, recipients=[uid], actor=None,
                              subject=f"[{ev['event_code']}] {n} readiness condition(s) assigned to you",
                              body=f"{ctx.me.display_name} imported the readiness checklist for {ev['title']}. "
                                   "Open the Readiness and go tab to see your conditions.",
                              dedupe=f"import:{plan['sha256']}:{uid}")
    return {**plan["counts"], "added": len(added), "rows": plan["rows"]}


def template_csv() -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Ref", "Category", "Condition", "Description", "Owning team", "Owner email", "Mandatory", "Evidence required"])
    w.writerow(["EXAMPLE-01", "Infrastructure", "DR site capacity confirmed for the test window",
                "Compute and storage reserved; confirmation from the infrastructure lead", "Infrastructure",
                "", "Yes", "Yes"])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Owning teams
# ---------------------------------------------------------------------------
def change_owner(ctx: Ctx, item_id: UUID, owner_user_id: UUID | None, owning_team_id: UUID | None,
                 reason: str | None, set_team: bool) -> dict:
    """Hand a condition to someone else or to another team. The test manager, or the lead of its owning team."""
    from .. import authz
    from .common import row
    if ctx.me.is_agent or ctx.me.is_automation:
        raise Forbidden("Only people change who owns a readiness condition")
    tm, mbr, u = t("teams"), t("team_members"), t("users")
    raw = row(ctx, "test_readiness_items", item_id, for_update=True)
    lead = ctx.conn.execute(select(tm.c.lead_user_id).where(tm.c.id == raw["owning_team_id"])).scalar() \
        if raw["owning_team_id"] else None
    if lead and lead == ctx.me.user_id:            # the owning team's lead, whether or not they take part in the test
        item, ev = raw, row(ctx, "test_events", raw["event_id"], for_update=True)
    else:
        item, ev = child_of_event(ctx, "test_readiness_items", item_id, for_update=True)
    if not (authz.can_manage_event(ctx, ev) or (lead and lead == ctx.me.user_id)):
        raise Forbidden("The test manager or the lead of the owning team changes the owner")
    if ev["lifecycle_status"] in (S.CLOSURE.value, S.CLOSED.value, S.CANCELLED.value):
        raise Conflict("Readiness is closed for this test")
    team_id = owning_team_id if set_team else item["owning_team_id"]
    if team_id:
        team = ctx.conn.execute(select(tm).where(tm.c.id == team_id)).mappings().first()
        if not team:
            raise NotFound("Team not found")
    else:
        team = None
    if owner_user_id:
        person = ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.is_active).where(u.c.id == owner_user_id)).first()
        if not person or not person.is_active:
            raise NotFound("Person not found")
        if team and not ctx.conn.execute(select(mbr.c.user_id).where(and_(mbr.c.team_id == team["id"], mbr.c.user_id == owner_user_id))).first() \
                and team["lead_user_id"] != owner_user_id:
            raise Unprocessable(f"{person.display_name} isn't in the {team['name']} team; change the team too, or pick a member")
    elif team and set_team:
        owner_user_id = team["lead_user_id"]
    if owner_user_id == item["owner_user_id"] and team_id == item["owning_team_id"]:
        raise Conflict("Nothing to change")
    ri = t("test_readiness_items")
    new = dict(ctx.conn.execute(update(ri).where(ri.c.id == item_id).values(
        owner_user_id=owner_user_id, owning_team_id=team_id, version=item["version"] + 1, updated_at=now())
        .returning(ri)).mappings().one())
    names = {r.id: r.display_name for r in ctx.conn.execute(
        select(u.c.id, u.c.display_name).where(u.c.id.in_([x for x in (owner_user_id, item["owner_user_id"]) if x])))}
    why = (reason or "").strip()
    audit.record(ctx, "readiness.owner_changed", "ReadinessItem", item_id, event_id=ev["id"],
                 old={"owner_user_id": item["owner_user_id"], "owning_team_id": item["owning_team_id"]},
                 new={"owner_user_id": owner_user_id, "owning_team_id": team_id, "reason": why or None})
    log(ctx, ev["id"], "Status", f"Readiness '{item['title']}' handed to "
        + (names.get(owner_user_id) or "no one") + (f" ({team['name']})" if team else "")
        + f" by {ctx.me.display_name}" + (f": {why}" if why else ""))
    if owner_user_id and owner_user_id != item["owner_user_id"]:
        notifications.enqueue(ctx, "assignment", event=ev, recipients=[owner_user_id], actor=None,
                              subject=f"[{ev['event_code']}] Readiness condition assigned to you: {item['title']}",
                              body=f"{ctx.me.display_name} handed you this readiness condition for {ev['title']}."
                                   + (f" Reason: {why}" if why else ""),
                              dedupe=f"owner:{item_id}:{new['version']}")
    return new


def decorate(ctx: Ctx, ev: dict, items: list[dict]) -> list[dict]:
    """Add team names, owner names and whether the caller may hand each item on."""
    from .. import authz
    tm, u = t("teams"), t("users")
    teams = {r.id: r for r in ctx.conn.execute(select(tm.c.id, tm.c.name, tm.c.lead_user_id))}
    owners = {r.id: r.display_name for r in ctx.conn.execute(
        select(u.c.id, u.c.display_name).where(u.c.id.in_([x["owner_user_id"] for x in items if x.get("owner_user_id")])))}
    manages = authz.can_manage_event(ctx, ev) and not ctx.me.is_agent
    closed = ev["lifecycle_status"] in (S.CLOSURE.value, S.CLOSED.value, S.CANCELLED.value)
    for x in items:
        team = teams.get(x.get("owning_team_id"))
        x["owning_team_name"] = team.name if team else None
        x["owner_name"] = owners.get(x.get("owner_user_id"))
        x["can_change_owner"] = not closed and (manages or bool(team and team.lead_user_id == ctx.me.user_id))
    return items

