"""Load a whole testing programme from one Excel workbook: applications, tests and each test's activities.

For banks with many applications. Three sheets, found by name (case and spacing ignored):

    Applications  Code*, Name*, Criticality                       new applications; existing codes are skipped
    Tests         Test ref*, Title*, Category*, Criticality*, Start*, End or Duration (hours)*, Time zone,
                  Applications (codes, comma-separated), Test manager, Description, RTO (minutes), RPO (minutes)
    Activities    Test ref*, Activity code*, Activity*, Owner, Category, Priority, Due (hours after start) or Due,
                  Depends on (activity codes in the same test), Mandatory, Evidence required, Description

Every sheet is optional, but a file needs at least one. "Test ref" ties activities to a test in the same file; it may
also be the code of a test already registered (for example BANK-DR-2027-004), to add activities to it.

A preview shows everything that would happen; nothing is written until the person confirms with the same file, and
then only if no row has a problem, so a programme is never half loaded. Re-importing is safe: applications with the
same code, tests with the same title and start in the programme, and activities with the same code in a test are
skipped. Tests and activities are created through the same rules as the screens (blackouts, permissions, cycles).
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, insert, select

from .. import authz
from ..db import t
from ..domain import dependencies as dep
from ..domain.enums import LifecycleStatus as S
from ..domain.enums import ReviewStatus, Role
from ..errors import Unprocessable
from ..security import Ctx
from . import audit
from .common import log, row

MAX_BYTES = 10 * 1024 * 1024
LIMITS = {"applications": 2000, "tests": 1000, "activities": 20000}
OWNER_ROLE = "Activity owner"
CATEGORIES = ["Infrastructure", "Application", "Database", "Cyber", "Business"]
CRITICALITIES = ["Critical", "High", "Medium", "Low"]
CLOSED = (S.CLOSED.value, S.CANCELLED.value)

SHEETS = {
    "applications": ["applications", "application", "apps", "businessservices", "services", "systems"],
    "tests": ["tests", "test", "programme", "program", "testplan", "schedule", "annualprogramme", "testschedule"],
    "activities": ["activities", "activity", "runbook", "runbooks", "steps", "tasks"],
}
COLUMNS = {
    "applications": {
        "code": ["code", "applicationcode", "appcode", "servicecode", "appid", "applicationid"],
        "name": ["name", "applicationname", "appname", "servicename", "application", "service"],
        "criticality": ["criticality", "tier", "criticalitytier"],
        "test_manager": ["testmanager", "testmanageremail", "manager", "applicationtestmanager"],
        "business_owner": ["businessowner", "businessowneremail", "owner", "applicationowner"],
        "technical_lead": ["technicallead", "techlead", "technicalleademail", "technicalowner", "techowner"],
    },
    "tests": {
        "ref": ["testref", "ref", "testid", "testcode", "reference", "id"],
        "title": ["title", "testname", "name", "test"],
        "category": ["category", "testtype", "type", "testcategory"],
        "criticality": ["criticality", "tier"],
        "applications": ["applications", "applicationcodes", "application", "apps", "businessservices", "services",
                         "scope", "inscope"],
        "start": ["start", "starts", "startdatetime", "plannedstart", "windowstart", "startdate", "startdateandtime"],
        "end": ["end", "ends", "enddatetime", "plannedend", "windowend", "enddate", "enddateandtime"],
        "duration": ["durationhours", "duration", "hours", "durationhrs"],
        "timezone": ["timezone", "tz", "zone"],
        "manager": ["testmanager", "manager", "testmanageremail", "testmanagername"],
        "description": ["description", "details", "notes", "objectives"],
        "rto": ["rtominutes", "rto", "rtomins", "rtotargetminutes"],
        "rpo": ["rpominutes", "rpo", "rpomins", "rpotargetminutes"],
    },
    "activities": {
        "test": ["testref", "test", "testid", "testcode", "ref"],
        "code": ["activitycode", "code", "stepno", "step", "activityid", "stepid"],
        "title": ["activity", "title", "activityname", "task", "stepname", "action"],
        "owner": ["owner", "owneremail", "assignee", "responsible", "ownername"],
        "category": ["category", "phase", "stage", "section"],
        "priority": ["priority"],
        "due_hours": ["duehoursafterstart", "dueafterstarthours", "duehours", "dueoffsethours", "hoursafterstart",
                      "dueafterstart", "duehoursafterteststart"],
        "due": ["due", "dueat", "duedatetime", "duedate", "duedateandtime"],
        "depends": ["dependson", "predecessors", "waitsfor", "after", "dependencies"],
        "mandatory": ["mandatory", "required", "ismandatory"],
        "evidence": ["evidencerequired", "evidence", "proofrequired"],
        "description": ["description", "details", "notes", "instructions"],
    },
}
REQUIRED = {"applications": "code", "tests": "ref", "activities": "code"}
YES = {"y", "yes", "true", "1", "x", "✓", "mandatory", "required"}
NO = {"n", "no", "false", "0", "optional"}
DATE_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M",
                "%d %b %Y %H:%M", "%d %B %Y %H:%M", "%d/%m/%Y %I:%M %p", "%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y")


def _key(h: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _choice(v: str, options: list[str]) -> str | None:
    return next((o for o in options if o.lower() == v.strip().lower()), None)


def _yes(v: str, default: bool) -> tuple[bool, str | None]:
    s = v.strip().lower()
    if not s:
        return default, None
    if s in YES:
        return True, None
    if s in NO:
        return False, None
    return default, f"'{v}' isn't yes or no; {'yes' if default else 'no'} assumed"


def _when(v: Any, tz: ZoneInfo) -> datetime | None:
    """A date-time from an Excel date cell or text. Times without a zone are in the test's time zone."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        d = v
    elif isinstance(v, date):
        d = datetime.combine(v, time())
    else:
        s = str(v).strip()
        d = None
        try:
            d = datetime.fromisoformat(s)
        except ValueError:
            for f in DATE_FORMATS:
                try:
                    d = datetime.strptime(s, f)
                    break
                except ValueError:
                    continue
        if d is None:
            raise ValueError(s)
    return d if d.tzinfo else d.replace(tzinfo=tz)


def _number(v: Any) -> float | None:
    if v is None or v == "":
        return None
    return float(str(v).strip())


def _codes(v: str) -> list[str]:
    return [c.strip() for c in re.split(r"[,;\n]+", v) if c.strip()]


# ---------------------------------------------------------------------------
# Reading the workbook
# ---------------------------------------------------------------------------
def _read(filename: str, data: bytes) -> dict[str, dict]:
    if not data:
        raise Unprocessable("The file is empty")
    if len(data) > MAX_BYTES:
        raise Unprocessable("The file is larger than 10 MB; split the programme into more than one file")
    if not ((filename or "").lower().endswith(".xlsx") or data[:2] == b"PK"):
        raise Unprocessable("Upload the programme as an Excel workbook (.xlsx). Start from the template if unsure")
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise Unprocessable("This doesn't look like a readable Excel (.xlsx) file") from None
    found: dict[str, dict] = {}
    try:
        for ws in wb.worksheets:
            kind = next((k for k, names in SHEETS.items() if _key(ws.title) in names), None)
            if not kind or kind in found:
                continue
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            aliases = {a: f for f, names in COLUMNS[kind].items() for a in names}
            for i, r in enumerate(rows[:10]):
                cols: dict[str, int] = {}
                for j, h in enumerate(r):
                    f = aliases.get(_key(h))
                    if f and f not in cols:
                        cols[f] = j
                if REQUIRED[kind] in cols:
                    body = [(n, x) for n, x in enumerate(rows[i + 1:], start=i + 2) if any(_text(c) for c in x)]
                    if len(body) > LIMITS[kind]:
                        raise Unprocessable(f"The {ws.title} sheet has {len(body)} rows; at most {LIMITS[kind]} "
                                            "can be imported at once")
                    found[kind] = {"sheet": ws.title, "header_row": i + 1, "cols": cols, "body": body,
                                   "ignored": [_text(h) for j, h in enumerate(r) if _text(h) and j not in cols.values()]}
                    break
            else:
                raise Unprocessable(f"No header row found on the {ws.title} sheet. Its first column should be "
                                    f"'{ {'applications': 'Code', 'tests': 'Test ref', 'activities': 'Activity code'}[kind] }'; "
                                    "see the template")
    finally:
        wb.close()
    if not found:
        raise Unprocessable("No Applications, Tests or Activities sheet found. Name the sheets as in the template")
    return found


# ---------------------------------------------------------------------------
# Planning: everything the import would do, with every problem, and nothing written
# ---------------------------------------------------------------------------
def _people(ctx: Ctx):
    u = t("users")
    users = list(ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email, u.c.roles, u.c.is_external)
                                  .where(and_(u.c.is_active, u.c.left_at.is_(None)))))
    by_email = {(r.email or "").lower(): r for r in users if r.email}
    by_name: dict[str, list] = {}
    for r in users:
        by_name.setdefault(r.display_name.strip().lower(), []).append(r)

    def find(text: str) -> tuple[Any, str | None]:
        if not text:
            return None, None
        hit = by_email.get(text.lower())
        if hit:
            return hit, None
        match = by_name.get(text.lower(), [])
        if len(match) == 1:
            return match[0], None
        if len(match) > 1:
            return None, f"More than one person called '{text}'; use their email"
        return None, f"No active person '{text}'"
    find.by_id = {r.id: r for r in users}  # type: ignore[attr-defined]
    return find


def _plan(ctx: Ctx, programme_id: UUID, filename: str, data: bytes) -> dict:
    from .events import schedule_conflicts
    authz.require_role(ctx, Role.PROGRAMME_MANAGER, Role.TEST_MANAGER)
    authz.require_writer(ctx)
    prog = row(ctx, "test_programmes", programme_id)
    if prog["status"] == "Closed":
        raise Unprocessable("This programme is closed; choose another")
    sheets = _read(filename, data)
    find_person = _people(ctx)
    bs, e, a, s = t("business_services"), t("test_events"), t("test_activities"), t("test_stakeholders")
    services = {r.code.lower(): r for r in ctx.conn.execute(select(
        bs.c.id, bs.c.code, bs.c.name, bs.c.criticality, bs.c.test_manager_user_id, bs.c.business_owner_user_id,
        bs.c.technical_lead_user_id))}
    by_id = find_person.by_id  # type: ignore[attr-defined]
    app_manager: dict[str, Any] = {c: by_id.get(r.test_manager_user_id) for c, r in services.items()}
    can_add_apps = ctx.me.has(Role.PROGRAMME_MANAGER) or ctx.me.has(Role.ADMIN)

    def cell(sheet: dict, r: list, f: str) -> Any:
        j = sheet["cols"].get(f)
        return r[j] if j is not None and j < len(r) else None

    # ---- Applications
    apps: list[dict] = []
    new_codes: set[str] = set()
    if "applications" in sheets:
        sh = sheets["applications"]
        seen: set[str] = set()
        for n, r in sh["body"]:
            code, name = _text(cell(sh, r, "code")), _text(cell(sh, r, "name"))
            crit_text = _text(cell(sh, r, "criticality"))
            crit = _choice(crit_text, CRITICALITIES) if crit_text else "Medium"
            notes, problems, action = [], [], "add"
            if not code:
                problems.append("No application code")
            elif len(code) > 60:
                problems.append("Code is longer than 60 characters")
            if not name and code.lower() not in services:
                problems.append("No application name")
            elif len(name) > 200:
                problems.append("Name is longer than 200 characters")
            if crit is None:
                problems.append(f"Criticality '{crit_text}' isn't one of {', '.join(CRITICALITIES)}")
            existing = services.get(code.lower()) if code else None
            named: dict[str, Any] = {}
            for f, col, label in (("test_manager", "test_manager_user_id", "Test manager"),
                                  ("business_owner", "business_owner_user_id", "Business owner"),
                                  ("technical_lead", "technical_lead_user_id", "Technical lead")):
                who_text = _text(cell(sh, r, f))
                if not who_text:
                    continue
                person, why = find_person(who_text)
                if why:
                    problems.append(f"{label}: {why}")
                elif f == "test_manager" and not ({"TestManager", "DRProgrammeManager"} & set(person.roles or [])):
                    problems.append(f"Test manager: {person.display_name} isn't a test manager or DR programme manager")
                elif f != "technical_lead" and person.is_external:
                    problems.append(f"{label}: {person.display_name} is external")
                else:
                    named[col] = person
            if code and code.lower() in seen:
                action, notes = "skip", ["Repeated earlier in the sheet"]
            elif existing:
                changed = {c: p for c, p in named.items() if getattr(existing, c) != p.id}
                if changed and not problems:
                    action = "update"
                    labels = {"test_manager_user_id": "Test manager", "business_owner_user_id": "Business owner",
                              "technical_lead_user_id": "Technical lead"}
                    notes = [f"{labels[c]} set to {p.display_name}" for c, p in changed.items()]
                    named = changed
                    if not can_add_apps:
                        problems.append("Only a DR programme manager or administrator changes an application's people")
                else:
                    action, notes = "skip", ["Already registered"]
                if crit and crit_text and crit != existing.criticality:
                    notes.append(f"Registered as {existing.criticality}; criticality not changed")
            elif not problems and not can_add_apps:
                problems.append("Only a DR programme manager or administrator adds applications")
            if code:
                seen.add(code.lower())
            if problems:
                action = "error"
            elif action == "add":
                new_codes.add(code.lower())
            if action in ("add", "update") and "test_manager_user_id" in named:
                app_manager[code.lower()] = named["test_manager_user_id"]
            apps.append({"line": n, "code": code, "name": name or (existing.name if existing else ""),
                         "criticality": crit or "Medium", "action": action, "notes": notes, "problems": problems,
                         "service_id": existing.id if existing else None,
                         "test_manager": named["test_manager_user_id"].display_name if "test_manager_user_id" in named else None,
                         "business_owner": named["business_owner_user_id"].display_name if "business_owner_user_id" in named else None,
                         "technical_lead": named["technical_lead_user_id"].display_name if "technical_lead_user_id" in named else None,
                         "people": {c: p.id for c, p in named.items()}})

    # ---- Tests
    tests: list[dict] = []
    refs: dict[str, dict] = {}                     # file ref -> test row (or existing test)
    existing_tests = {(r.title.strip().lower(), r.planned_start_at): r for r in ctx.conn.execute(
        select(e.c.id, e.c.event_code, e.c.title, e.c.planned_start_at, e.c.lifecycle_status)
        .where(e.c.programme_id == programme_id))}
    if "tests" in sheets:
        sh = sheets["tests"]
        for n, r in sh["body"]:
            ref, title = _text(cell(sh, r, "ref")), _text(cell(sh, r, "title"))
            notes, problems, action = [], [], "add"
            cat = _choice(_text(cell(sh, r, "category")), CATEGORIES)
            crit = _choice(_text(cell(sh, r, "criticality")), CRITICALITIES)
            tz_name = _text(cell(sh, r, "timezone")) or "UTC"
            try:
                tz = ZoneInfo(tz_name)
            except (ZoneInfoNotFoundError, ValueError):
                problems.append(f"Unknown time zone '{tz_name}' (use names like Asia/Kolkata)")
                tz, tz_name = ZoneInfo("UTC"), "UTC"
            if not ref:
                problems.append("No test ref")
            elif ref.lower() in refs:
                problems.append(f"Test ref {ref} is used twice")
            if not title:
                problems.append("No title")
            elif len(title) > 250:
                problems.append("Title is longer than 250 characters")
            if not cat:
                problems.append(f"Category must be one of {', '.join(CATEGORIES)}")
            if not crit:
                problems.append(f"Criticality must be one of {', '.join(CRITICALITIES)}")
            start = end = None
            try:
                start = _when(cell(sh, r, "start"), tz)
            except ValueError as x:
                problems.append(f"Start '{x}' isn't a date and time (for example 2027-03-14 22:00)")
            try:
                end = _when(cell(sh, r, "end"), tz)
            except ValueError as x:
                problems.append(f"End '{x}' isn't a date and time")
            try:
                hours = _number(cell(sh, r, "duration"))
            except ValueError:
                hours = None
                problems.append("Duration must be a number of hours")
            if start is None and not any("Start" in p for p in problems):
                problems.append("No start date and time")
            if start and end is None and hours:
                end = start + timedelta(hours=hours)
            if start and end is None and not any(p.startswith(("End", "Duration")) for p in problems):
                problems.append("Give an end date and time, or a duration in hours")
            if start and end and end <= start:
                problems.append("The end must be after the start")
            rto = rpo = None
            for f, label, low in (("rto", "RTO", 1), ("rpo", "RPO", 0)):
                v = _text(cell(sh, r, f))
                if v:
                    try:
                        num = int(float(v))
                        if num < low or num > 100000:
                            raise ValueError
                        if f == "rto":
                            rto = num
                        else:
                            rpo = num
                    except ValueError:
                        problems.append(f"{label} must be a whole number of minutes")
            app_codes = _codes(_text(cell(sh, r, "applications")))
            app_ids, app_names = [], []
            for c in app_codes:
                if c.lower() in services:
                    app_ids.append(services[c.lower()].id)
                    app_names.append(services[c.lower()].name)
                elif c.lower() in new_codes:
                    app_names.append(next(x["name"] for x in apps if x["code"].lower() == c.lower()))
                else:
                    problems.append(f"Application {c} isn't registered or in the Applications sheet")
            manager_text = _text(cell(sh, r, "manager"))
            manager, why = find_person(manager_text)
            if why:
                problems.append(f"Test manager: {why}")
            elif manager and not ({"TestManager", "DRProgrammeManager"} & set(manager.roles or [])):
                problems.append(f"Test manager: {manager.display_name} isn't a test manager or DR programme manager")
            if not manager_text and app_codes:
                crit_of = {c.lower(): (services[c.lower()].criticality if c.lower() in services else
                                       next((x["criticality"] for x in apps if x["code"].lower() == c.lower()), "Low"))
                           for c in app_codes}
                for c in sorted(app_codes, key=lambda c: CRITICALITIES.index(crit_of[c.lower()])):
                    if app_manager.get(c.lower()):
                        manager = app_manager[c.lower()]
                        notes.append(f"Test manager {manager.display_name} comes from application {c}")
                        break
            dup = existing_tests.get((title.lower(), start)) if title and start else None
            if dup and not problems:
                action, notes = "skip", [f"Already registered as {dup.event_code}"]
            elif start and end and not problems:
                clash = schedule_conflicts(ctx, start, end, manager=manager.id if manager else None,
                                           service_ids=app_ids or None)
                for b in clash["blackouts"]:
                    problems.append(f"Falls in the blackout period {b['name']}; move it, or register it from New test "
                                    "with an approved override")
                for x in clash["shared_service_overlaps"]:
                    notes.append(f"Overlaps {x['event_code']} on a shared application")
                if clash["test_manager_overlaps"]:
                    notes.append("The test manager has another test at the same time")
            if problems:
                action = "error"
            item = {"line": n, "ref": ref, "title": title, "category": cat, "criticality": crit,
                    "start": start, "end": end, "timezone": tz_name, "applications": app_codes,
                    "application_names": app_names, "manager": manager.display_name if manager else None,
                    "manager_id": manager.id if manager else None, "description": _text(cell(sh, r, "description")) or None,
                    "rto": rto, "rpo": rpo, "action": action, "notes": notes, "problems": problems,
                    "existing_id": dup.id if dup else None, "event_code": dup.event_code if dup else None}
            tests.append(item)
            if ref:
                refs.setdefault(ref.lower(), item)

    # ---- Activities
    acts: list[dict] = []
    if "activities" in sheets:
        sh = sheets["activities"]
        codes_by_event = {r.event_code.lower(): r for r in ctx.conn.execute(
            select(e.c.id, e.c.event_code, e.c.title, e.c.lifecycle_status, e.c.owner_user_id, e.c.test_manager_user_id,
                   e.c.planned_start_at, e.c.timezone, e.c.tenant_id, e.c.programme_id))}
        existing_codes: dict[UUID, set[str]] = {}
        file_codes: dict[str, set[str]] = {}       # test key -> activity codes in the file (non-error rows)
        for n, r in sh["body"]:
            ref, code, title = _text(cell(sh, r, "test")), _text(cell(sh, r, "code")), _text(cell(sh, r, "title"))
            notes, problems, action = [], [], "add"
            target, key, start, tz = None, None, None, ZoneInfo("UTC")
            if not ref:
                problems.append("No test ref")
            elif ref.lower() in refs:
                target = refs[ref.lower()]
                key = ref.lower()
                start = target["start"]
                tz = ZoneInfo(target["timezone"])
                if target["action"] == "error":
                    problems.append(f"Test {ref} has a problem in the Tests sheet")
            elif ref.lower() in codes_by_event:
                ev = codes_by_event[ref.lower()]
                target = {"existing_id": ev.id, "event_code": ev.event_code, "title": ev.title}
                key, start, tz = ref.lower(), ev.planned_start_at, ZoneInfo(ev.timezone or "UTC")
                if ev.lifecycle_status in CLOSED:
                    problems.append(f"{ev.event_code} is {ev.lifecycle_status}")
                elif not authz.can_manage_event(ctx, {"owner_user_id": ev.owner_user_id,
                                                       "test_manager_user_id": ev.test_manager_user_id}):
                    problems.append(f"Only the test manager, owner or a programme manager adds activities to {ev.event_code}")
            else:
                problems.append(f"No test {ref} in the Tests sheet or among registered tests")
            if not code:
                problems.append("No activity code")
            elif len(code) > 60:
                problems.append("Activity code is longer than 60 characters")
            if not title:
                problems.append("No activity name")
            elif len(title) > 250:
                problems.append("Activity name is longer than 250 characters")
            prio_text = _text(cell(sh, r, "priority"))
            prio = _choice(prio_text, CRITICALITIES) if prio_text else "Medium"
            if prio is None:
                problems.append(f"Priority must be one of {', '.join(CRITICALITIES)}")
            due = None
            try:
                due_hours = _number(cell(sh, r, "due_hours"))
                if due_hours is not None and start:
                    due = start + timedelta(hours=due_hours)
            except ValueError:
                problems.append("Due (hours after start) must be a number")
            try:
                due = _when(cell(sh, r, "due"), tz) or due
            except ValueError as x:
                problems.append(f"Due '{x}' isn't a date and time")
            mandatory, why = _yes(_text(cell(sh, r, "mandatory")), True)
            if why:
                notes.append(why)
            evidence, why = _yes(_text(cell(sh, r, "evidence")), False)
            if why:
                notes.append(why)
            owner, why = find_person(_text(cell(sh, r, "owner")))
            if why:
                problems.append(f"Owner: {why}")
            depends = _codes(_text(cell(sh, r, "depends")))
            if code and code in depends:
                problems.append("An activity can't depend on itself")
            if key and code:
                taken = file_codes.setdefault(key, set())
                eid = target.get("existing_id") if target else None
                if eid and eid not in existing_codes:
                    existing_codes[eid] = {c for (c,) in ctx.conn.execute(
                        select(a.c.activity_code).where(a.c.event_id == eid))}
                if code in taken:
                    problems.append(f"Activity code {code} is used twice for this test")
                elif eid and code in existing_codes[eid]:
                    action, notes = "skip", ["Already in this test"]
                if not problems and action == "add":
                    taken.add(code)
            if problems:
                action = "error"
            acts.append({"line": n, "test": ref, "key": key, "code": code, "title": title,
                         "owner": owner.display_name if owner else None, "owner_id": owner.id if owner else None,
                         "category": _text(cell(sh, r, "category"))[:100] or None, "priority": prio or "Medium",
                         "due": due, "depends_on": depends, "is_mandatory": mandatory, "evidence_required": evidence,
                         "description": _text(cell(sh, r, "description")) or None, "existing_id":
                             target.get("existing_id") if target else None,
                         "action": action, "notes": notes, "problems": problems})
        # Depends on: every code known for the test, and no loops.
        for key, codes in file_codes.items():
            group = [x for x in acts if x["key"] == key]
            eid = next((x["existing_id"] for x in group if x["existing_id"]), None)
            known = codes | existing_codes.get(eid, set()) if eid else codes
            ids = {c: uuid4() for c in known}
            edges: list[dep.Edge] = []
            if eid:
                d = t("test_dependencies")
                code_of = {r.id: r.activity_code for r in ctx.conn.execute(
                    select(a.c.id, a.c.activity_code).where(a.c.event_id == eid))}
                for r in ctx.conn.execute(select(d.c.predecessor_activity_id, d.c.successor_activity_id)
                                          .where(d.c.event_id == eid)):
                    p, q = code_of.get(r.predecessor_activity_id), code_of.get(r.successor_activity_id)
                    if p in ids and q in ids:
                        edges.append(dep.Edge(ids[p], ids[q], True))
            for x in group:
                if x["action"] != "add":
                    continue
                for p in x["depends_on"]:
                    if p not in known:
                        x["problems"].append(f"Depends on {p}, which isn't an activity of this test")
                        continue
                    edge = dep.Edge(ids[p], ids[x["code"]], True)
                    try:
                        dep.validate_new_edge(edges, edge)
                        edges.append(edge)
                    except dep.DependencyError:
                        x["problems"].append(f"Waiting for {p} makes a loop: {p} already waits for {x['code']}")
                if x["problems"]:
                    x["action"] = "error"
        # People who will be invited to a test as activity owners.
        invited: set[tuple] = set()
        for x in acts:
            if x["action"] == "add" and x["owner_id"]:
                on = False
                if x["existing_id"]:
                    on = ctx.conn.execute(select(s.c.id).where(and_(
                        s.c.event_id == x["existing_id"], s.c.user_id == x["owner_id"], s.c.is_active))).first() is not None
                if not on and (x["key"], x["owner_id"]) not in invited:
                    invited.add((x["key"], x["owner_id"]))
                    x["notes"].append(f"{x['owner']} will be invited to the test as {OWNER_ROLE.lower()}")

    def counts(rows: list[dict]) -> dict:
        return {k: sum(1 for x in rows if x["action"] == k) for k in ("add", "update", "skip", "error")}
    c = {"applications": counts(apps), "tests": counts(tests), "activities": counts(acts)}
    return {"filename": filename, "sha256": hashlib.sha256(data).hexdigest(),
            "programme": {"id": prog["id"], "name": prog["name"]},
            "sheets": {k: {"sheet": v["sheet"], "header_row": v["header_row"], "ignored_columns": v["ignored"]}
                       for k, v in sheets.items()},
            "applications": apps, "tests": tests, "activities": acts, "counts": c,
            "problems": sum(x["error"] for x in c.values()),
            "changes": sum(x["add"] + x["update"] for x in c.values())}


def preview(ctx: Ctx, programme_id: UUID, filename: str, data: bytes) -> dict:
    return _public(_plan(ctx, programme_id, filename, data))


def _public(plan: dict) -> dict:
    """Drop internal keys from the rows."""
    hide = {"manager_id", "owner_id", "key", "existing_id", "service_id", "people"}
    out = dict(plan)
    for k in ("applications", "tests", "activities"):
        out[k] = [{f: v for f, v in x.items() if f not in hide} for x in plan[k]]
    return out


# ---------------------------------------------------------------------------
# Import: all or nothing
# ---------------------------------------------------------------------------
def import_programme(ctx: Ctx, programme_id: UUID, filename: str, data: bytes) -> dict:
    from . import events, people
    plan = _plan(ctx, programme_id, filename, data)
    if plan["problems"]:
        raise Unprocessable(f"{plan['problems']} row(s) have problems. Fix them in the file and check it again; "
                            "nothing has been imported")
    if not plan["changes"]:
        raise Unprocessable("Everything in this file is already in ResilienceAI; nothing to import")
    bs = t("business_services")
    service_ids = {r.code.lower(): r.id for r in ctx.conn.execute(select(bs.c.id, bs.c.code))}
    from . import applications
    for x in plan["applications"]:
        if x["action"] == "update":
            applications.update_application(ctx, x["service_id"], dict(x["people"]))
            continue
        if x["action"] != "add":
            continue
        new = dict(ctx.conn.execute(insert(bs).values(tenant_id=ctx.me.tenant_id, code=x["code"], name=x["name"],
                                                      criticality=x["criticality"], **x["people"]).returning(bs)).mappings().one())
        service_ids[x["code"].lower()] = new["id"]
        audit.record(ctx, "business_service.created", "BusinessService", new["id"],
                     new={"code": new["code"], "name": new["name"], "criticality": new["criticality"], "source": filename})

    event_of: dict[str, UUID] = {}
    created_tests = []
    for x in plan["tests"]:
        if x["action"] == "skip":
            event_of[x["ref"].lower()] = x["existing_id"]
            continue
        ev = events.create_event(ctx, {
            "programme_id": programme_id, "title": x["title"], "description": x["description"],
            "category": x["category"], "criticality": x["criticality"], "planned_start_at": x["start"],
            "planned_end_at": x["end"], "timezone": x["timezone"], "test_manager_user_id": x["manager_id"],
            "business_service_ids": [service_ids[c.lower()] for c in x["applications"]],
            "rto_target_minutes": x["rto"], "rpo_target_minutes": x["rpo"]})
        event_of[x["ref"].lower()] = ev["id"]
        created_tests.append(ev["event_code"])
        log(ctx, ev["id"], "Status", f"Registered from the programme workbook {filename} by {ctx.me.display_name}")

    s = t("test_stakeholders")
    added = 0
    groups: dict[UUID, list[dict]] = {}
    for x in plan["activities"]:
        if x["action"] == "add":
            groups.setdefault(x["existing_id"] or event_of[x["key"]], []).append(x)
    for event_id, rows in groups.items():
        stake: dict[UUID, UUID] = {r.user_id: r.id for r in ctx.conn.execute(
            select(s.c.id, s.c.user_id).where(and_(s.c.event_id == event_id, s.c.is_active)))}
        for uid in dict.fromkeys(x["owner_id"] for x in rows if x["owner_id"]):
            if uid not in stake:
                stake[uid] = people.add_stakeholders(ctx, event_id, {"user_id": uid, "event_role": OWNER_ROLE})[0]["id"]
        # Activities and their dependencies go in as one batch per test, already checked by the plan (codes unique,
        # every predecessor known, no loops). One audit entry per test lists every activity it added.
        a, d = t("test_activities"), t("test_dependencies")
        made = ctx.conn.execute(insert(a).returning(a.c.id, a.c.activity_code), [dict(
            tenant_id=ctx.me.tenant_id, event_id=event_id, activity_code=x["code"], title=x["title"],
            description=x["description"], category=x["category"], priority=x["priority"], due_at=x["due"],
            stakeholder_id=stake.get(x["owner_id"]) if x["owner_id"] else None, is_mandatory=x["is_mandatory"],
            evidence_required=x["evidence_required"], review_status=ReviewStatus.NOT_REQUIRED.value) for x in rows])
        ids = {r.activity_code: r.id for r in made}
        all_ids = {r.activity_code: r.id for r in ctx.conn.execute(
            select(a.c.id, a.c.activity_code).where(a.c.event_id == event_id))}
        edges = [dict(tenant_id=ctx.me.tenant_id, event_id=event_id, predecessor_activity_id=all_ids[p],
                      successor_activity_id=ids[x["code"]], dependency_type="finish-to-start", is_mandatory=True)
                 for x in rows for p in dict.fromkeys(x["depends_on"])]
        if edges:
            ctx.conn.execute(insert(d), edges)
        added += len(rows)
        audit.record(ctx, "activity.imported", "Event", event_id, event_id=event_id, new={
            "file": filename, "sha256": plan["sha256"], "count": len(rows),
            "activities": [{"code": x["code"], "title": x["title"], "owner": x["owner"], "depends_on": x["depends_on"]}
                           for x in rows]})
        log(ctx, event_id, "Status", f"{len(rows)} activit{'y' if len(rows) == 1 else 'ies'} imported from "
            f"{filename} by {ctx.me.display_name}")

    summary = {k: v["add"] for k, v in plan["counts"].items()}
    summary["applications_updated"] = plan["counts"]["applications"]["update"]
    audit.record(ctx, "programme.imported", "Programme", programme_id,
                 new={"file": filename, "sha256": plan["sha256"], "added": summary,
                      "skipped": {k: v["skip"] for k, v in plan["counts"].items()}, "tests": created_tests})
    return {"added": summary, "skipped": {k: v["skip"] for k, v in plan["counts"].items()},
            "tests": created_tests, "programme": plan["programme"]}


# ---------------------------------------------------------------------------
# Template
# ---------------------------------------------------------------------------
def template_xlsx() -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    head_fill, head_font = PatternFill("solid", fgColor="15133A"), Font(name="Arial", bold=True, color="FFFFFF")
    body_font, note_font = Font(name="Arial", size=10), Font(name="Arial", size=10, italic=True, color="5A5780")

    def sheet(ws, headers: list[tuple[str, int]], example: list[list]):
        for j, (h, w) in enumerate(headers, start=1):
            c = ws.cell(row=1, column=j, value=h)
            c.font, c.fill = head_font, head_fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[c.column_letter].width = w
        for i, r in enumerate(example, start=2):
            for j, v in enumerate(r, start=1):
                ws.cell(row=i, column=j, value=v).font = body_font
        ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = 30

    ws = wb.active
    ws.title = "Read me"
    lines = [
        ("ResilienceAI programme workbook", Font(name="Arial", bold=True, size=14, color="15133A")),
        ("Load your applications, the year's tests and each test's activities in one upload.", body_font),
        ("", body_font),
        ("Applications: one row per application. Test manager, Business owner and Technical lead are optional; new tests", body_font),
        ("for the application use its test manager and invite the other two. For a registered code, only those people change.", body_font),
        ("Tests: one row per test. Test ref is your own short key (for example T-001) that the Activities sheet uses.", body_font),
        ("Activities: one row per step. Depends on lists activity codes of the same test, separated by commas.", body_font),
        ("", body_font),
        ("Dates and times: Excel date cells, or text such as 2027-03-14 22:00. They are in the test's time zone.", body_font),
        ("Owners and test managers: their email, or their full name if it is unique.", body_font),
        ("Due (hours after start): hours from the test's start, for example 1.5. Or give an exact Due date and time.", body_font),
        ("Mandatory and Evidence required: Yes or No. Mandatory is Yes when empty.", body_font),
        ("", body_font),
        ("Delete the example rows before uploading. ResilienceAI shows everything it would do before anything changes,",
         note_font),
        ("and imports nothing until every row is correct. Uploading the same file again skips what already exists.", note_font),
    ]
    for i, (txt, f) in enumerate(lines, start=1):
        ws.cell(row=i, column=1, value=txt).font = f
    ws.column_dimensions["A"].width = 120

    apps = wb.create_sheet("Applications")
    sheet(apps, [("Code", 14), ("Name", 36), ("Criticality", 14), ("Test manager", 26), ("Business owner", 26),
                 ("Technical lead", 26)],
          [["CBS", "Core Banking", "Critical", "", "", ""], ["UPI", "UPI Payments Switch", "Critical", "", "", ""],
           ["NETB", "Internet Banking", "High", "", "", ""]])
    tests = wb.create_sheet("Tests")
    sheet(tests, [("Test ref", 10), ("Title", 38), ("Category", 16), ("Criticality", 12), ("Applications", 18),
                  ("Start", 18), ("End", 18), ("Duration (hours)", 12), ("Time zone", 16), ("Test manager", 26),
                  ("Description", 40), ("RTO (minutes)", 12), ("RPO (minutes)", 12)],
          [["T-001", "Core Banking DR switchover H1", "Application", "Critical", "CBS, UPI",
            datetime(2027, 3, 13, 22, 0), datetime(2027, 3, 14, 18, 0), None, "Asia/Kolkata", "",
            "Run Core Banking from the DR site for a full working day", 240, 15],
           ["T-002", "Internet Banking failover", "Application", "High", "NETB",
            datetime(2027, 4, 10, 23, 0), None, 6, "Asia/Kolkata", "", "", 120, 30]])
    for c in ("F", "G"):
        for r in (2, 3):
            tests[f"{c}{r}"].number_format = "yyyy-mm-dd hh:mm"
    dv = DataValidation(type="list", formula1='"' + ",".join(CATEGORIES) + '"', allow_blank=False)
    dc = DataValidation(type="list", formula1='"' + ",".join(CRITICALITIES) + '"', allow_blank=False)
    tests.add_data_validation(dv)
    tests.add_data_validation(dc)
    dv.add("C2:C1001")
    dc.add("D2:D1001")
    acts = wb.create_sheet("Activities")
    sheet(acts, [("Test ref", 10), ("Activity code", 13), ("Activity", 42), ("Owner", 26), ("Category", 16),
                 ("Priority", 10), ("Due (hours after start)", 14), ("Due", 18), ("Depends on", 16),
                 ("Mandatory", 11), ("Evidence required", 12), ("Description", 40)],
          [["T-001", "CBS-01", "Confirm DR database replication is in sync", "", "Pre-checks", "Critical", 1, None, "",
            "Yes", "Yes", "Lag under 5 minutes"],
           ["T-001", "CBS-02", "Stop application services at the primary site", "", "Switchover", "Critical", 2, None,
            "CBS-01", "Yes", "No", ""],
           ["T-001", "CBS-03", "Start Core Banking at the DR site", "", "Switchover", "Critical", 3, None, "CBS-02",
            "Yes", "Yes", ""],
           ["T-002", "NB-01", "Fail over the web tier to DR", "", "Switchover", "High", 1, None, "", "Yes", "Yes", ""]])
    da = DataValidation(type="list", formula1='"' + ",".join(CRITICALITIES) + '"', allow_blank=True)
    acts.add_data_validation(da)
    da.add("F2:F20001")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
