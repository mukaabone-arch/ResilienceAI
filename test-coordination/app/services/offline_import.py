"""Bring progress recorded offline back into ResilienceAI.

When ResilienceAI was unreachable, or read-only at the standby site, teams log progress on the offline pack's Excel
workbook: "Done at", "Done by" and "Notes" on the Sequence sheet. Importing that workbook:

- completes each activity at the time written in the pack, not the time of the upload, so recovery-time measurements
  and the timeline stay true;
- marks it "Recorded offline", keeping "Done by" as written and who entered it;
- keeps the workbook as evidence on every activity it completed (one stored file);
- puts notes without a time on the timeline.

Like the programme import it has a preview (nothing written) and an import that applies all rows or none. It only
accepts a pack made from this test (matched by its code and fingerprint), skips activities already done online,
and refuses times in the future or before an activity's mandatory prerequisites finished.
"""
from __future__ import annotations

import hashlib
import io
import re
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import and_, select, update

from .. import authz
from ..db import t
from ..domain.enums import ActivityStatus as A
from ..domain.enums import LifecycleStatus as S
from ..domain.enums import ReviewStatus as R
from ..errors import Conflict, Unprocessable
from ..security import Ctx
from . import audit
from .common import log, now, row

MAX_BYTES = 10 * 1024 * 1024
WORKABLE = {S.MOBILISING, S.READINESS, S.READY, S.LIVE, S.PAUSED, S.CLOSURE}
DONE = {A.SUBMITTED.value, A.COMPLETED.value}
FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M", "%d %b %Y %H:%M",
           "%d %b %Y, %H:%M", "%d/%m/%Y %I:%M %p", "%H:%M")


def _key(v: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(v or "").lower())


def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _when(v: Any, tz: ZoneInfo, day: date) -> datetime | None:
    """Excel date cells or text, in the test's time zone; a bare time (22:15) is on the test's start day."""
    if v in (None, ""):
        return None
    if isinstance(v, datetime):
        d = v
    elif isinstance(v, time):
        d = datetime.combine(day, v)
    elif isinstance(v, date):
        d = datetime.combine(v, time())
    else:
        s, d = str(v).strip(), None
        try:
            d = datetime.fromisoformat(s)
        except ValueError:
            for f in FORMATS:
                try:
                    d = datetime.strptime(s, f)
                    if f == "%H:%M":
                        d = datetime.combine(day, d.time())
                    break
                except ValueError:
                    continue
        if d is None:
            raise ValueError(s)
    return d if d.tzinfo else d.replace(tzinfo=tz)


def _read(filename: str, data: bytes) -> dict:
    if not data:
        raise Unprocessable("The file is empty")
    if len(data) > MAX_BYTES:
        raise Unprocessable("The file is larger than 10 MB")
    if not ((filename or "").lower().endswith(".xlsx") or data[:2] == b"PK"):
        raise Unprocessable("Upload the offline pack's Excel workbook (.xlsx) that the team filled in")
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise Unprocessable("This doesn't look like a readable Excel (.xlsx) file") from None
    try:
        names = {_key(ws.title): ws for ws in wb.worksheets}
        if "sequence" not in names:
            raise Unprocessable("No Sequence sheet found. Upload the Excel offline pack downloaded from this test")
        code = fp = None
        if "test" in names:
            rows = [list(r) for r in names["test"].iter_rows(max_row=40, values_only=True)]
            if len(rows) > 1 and rows[1] and rows[1][0]:
                code = _text(rows[1][0]).split()[0]
            for r in rows:
                if r and _key(r[0]) == "fingerprint" and len(r) > 1:
                    fp = _text(r[1]).split()[0] if _text(r[1]) else None
        body, cols, header_row = [], {}, None
        for n, r in enumerate(names["sequence"].iter_rows(values_only=True), start=1):
            r = list(r)
            if header_row is None:
                keys = [_key(c) for c in r]
                if "code" in keys and "doneat" in keys:
                    cols = {k: keys.index(k) for k in ("code", "activity", "doneat", "doneby", "notes") if k in keys}
                    header_row = n
                continue
            if any(_text(c) for c in r):
                body.append((n, r))
        if header_row is None:
            raise Unprocessable("The Sequence sheet has no Code and Done at columns. Upload the pack as downloaded, "
                                "with the yellow columns filled in")
        return {"code": code, "fingerprint": fp, "cols": cols, "rows": body}
    finally:
        wb.close()


def _downloaded_fingerprints(ctx: Ctx, event_id: UUID) -> set[str]:
    al = t("test_event_audit")
    out = set()
    for (v,) in ctx.conn.execute(select(al.c.new_values).where(and_(
            al.c.event_id == event_id, al.c.action == "offline_pack.downloaded"))):
        if v and v.get("fingerprint"):
            out.add(v["fingerprint"][:16])
    return out


def _people_lookup(ctx: Ctx):
    u = t("users")
    users = list(ctx.conn.execute(select(u.c.id, u.c.display_name, u.c.email)))
    by = {}
    for p in users:
        by.setdefault(p.display_name.strip().lower(), []).append(p)
        if p.email:
            by.setdefault(p.email.lower(), []).append(p)
    return lambda s: (by.get(s.strip().lower()) or [None])[0] if s and len(by.get(s.strip().lower(), [])) == 1 else None


def _plan(ctx: Ctx, event_id: UUID, filename: str, data: bytes) -> dict:
    from . import offline
    ev = row(ctx, "test_events", event_id)
    authz.require_manage(ctx, ev)
    authz.require_writer(ctx)
    if S(ev["lifecycle_status"]) not in WORKABLE:
        raise Conflict(f"Offline progress can't be imported while the test is {ev['lifecycle_status']}")
    book = _read(filename, data)
    if book["code"] and book["code"].upper() != ev["event_code"].upper():
        raise Unprocessable(f"This pack is for {book['code']}, not {ev['event_code']}. Open that test to import it")
    known = _downloaded_fingerprints(ctx, event_id)
    current = offline.fingerprint(offline._plan(ctx, ev))[:16]
    notices: list[str] = []
    if not book["fingerprint"] or book["fingerprint"] not in known | {current}:
        raise Unprocessable("This workbook isn't an offline pack downloaded from this test (its fingerprint doesn't "
                            "match). Download the pack from the test's Overview tab and use that")
    if book["fingerprint"] != current:
        notices.append("The pack was made before the plan last changed. Rows are matched by activity code.")
    tz = ZoneInfo(ev["timezone"] or "UTC")
    day = ev["planned_start_at"].astimezone(tz).date()
    a, d = t("test_activities"), t("test_dependencies")
    acts = {r["activity_code"].lower(): dict(r) for r in ctx.conn.execute(select(a).where(a.c.event_id == event_id)).mappings()}
    by_id = {x["id"]: x for x in acts.values()}
    preds: dict[UUID, list[UUID]] = {}
    for r in ctx.conn.execute(select(d.c.predecessor_activity_id, d.c.successor_activity_id)
                              .where(and_(d.c.event_id == event_id, d.c.is_mandatory))):
        preds.setdefault(r.successor_activity_id, []).append(r.predecessor_activity_id)
    who = _people_lookup(ctx)
    c, at = book["cols"], now()

    def cell(r, k):
        j = c.get(k)
        return r[j] if j is not None and j < len(r) else None

    rows, seen = [], set()
    for n, r in book["rows"]:
        code = _text(cell(r, "code"))
        done_by, notes = _text(cell(r, "doneby"))[:200], _text(cell(r, "notes"))[:2000]
        raw = cell(r, "doneat")
        item = {"line": n, "code": code, "title": _text(cell(r, "activity")), "done_at": None, "done_by": done_by or None,
                "notes": notes or None, "action": "skip", "notes_out": [], "problems": []}
        if not code:
            continue
        act = acts.get(code.lower())
        if act is None:
            item["problems"].append(f"No activity {code} in this test")
        elif code.lower() in seen:
            item["problems"].append(f"{code} appears twice on the sheet")
        else:
            item["title"] = act["title"]
            seen.add(code.lower())
        try:
            item["done_at"] = _when(raw, tz, day)
        except ValueError as x:
            item["problems"].append(f"Done at '{x}' isn't a date and time (for example {day:%Y-%m-%d} 22:15)")
        if act is not None and not item["problems"]:
            if item["done_at"] is None and not notes and not done_by:
                continue                                         # an untouched row
            if item["done_at"] is None:
                item["action"] = "note" if notes else "skip"
                if done_by and not notes:
                    item["notes_out"].append("Done by without Done at: nothing to record")
            elif act["status"] in DONE:
                item["notes_out"].append(f"Already {act['status'].lower()} in ResilienceAI; left as it is")
            elif item["done_at"] > at + timedelta(minutes=5):
                item["problems"].append("Done at is in the future")
            elif item["done_at"] < ev["planned_start_at"] - timedelta(days=7):
                item["problems"].append("Done at is more than a week before the test window")
            else:
                item["action"] = "complete"
                if item["done_at"] < ev["planned_start_at"]:
                    item["notes_out"].append("Before the planned window start")
                if not done_by:
                    item["problems"].append("Done by is empty: say who did it")
                elif not who(done_by):
                    item["notes_out"].append(f"'{done_by}' kept as written (not matched to a person)")
                if act["reviewer_user_id"]:
                    item["notes_out"].append("Goes to its reviewer to accept")
            item["activity_id"] = act["id"]
        if item["problems"]:
            item["action"] = "error"
        rows.append(item)

    # A step can't finish before a mandatory prerequisite finished (online or in this pack).
    finished = {x["id"]: x["completed_at"] for x in acts.values() if x["completed_at"]}
    finished.update({x["activity_id"]: x["done_at"] for x in rows if x["action"] == "complete"})
    for x in rows:
        if x["action"] != "complete":
            continue
        for p in preds.get(x["activity_id"], []):
            pc = by_id[p]["activity_code"]
            if p not in finished:
                x["problems"].append(f"Waits for {pc}, which isn't done online or in this pack")
            elif finished[p] > x["done_at"]:
                x["problems"].append(f"Finished before {pc}, which it waits for")
        if x["problems"]:
            x["action"] = "error"
    counts = {k: sum(1 for x in rows if x["action"] == k) for k in ("complete", "note", "skip", "error")}
    return {"event": {"id": ev["id"], "code": ev["event_code"], "title": ev["title"], "timezone": ev["timezone"]},
            "filename": filename, "sha256": hashlib.sha256(data).hexdigest(), "fingerprint": book["fingerprint"],
            "notices": notices, "rows": rows, "counts": counts, "problems": counts["error"],
            "changes": counts["complete"] + counts["note"]}


def _public(plan: dict) -> dict:
    out = dict(plan)
    out["rows"] = [{k: v for k, v in x.items() if k != "activity_id"} | {"notes": x["notes"], "remarks": x["notes_out"]}
                   for x in plan["rows"]]
    for x in out["rows"]:
        x.pop("notes_out", None)
    return out


def preview(ctx: Ctx, event_id: UUID, filename: str, data: bytes) -> dict:
    return _public(_plan(ctx, event_id, filename, data))


def import_progress(ctx: Ctx, event_id: UUID, filename: str, data: bytes, content_type: str | None) -> dict:
    from . import evidence, work
    from .execution import mode_for
    plan = _plan(ctx, event_id, filename, data)
    if plan["problems"]:
        raise Unprocessable(f"{plan['problems']} row(s) have problems. Fix them in the workbook and check it again; "
                            "nothing has been imported")
    if not plan["changes"]:
        raise Unprocessable("Nothing to import: no new Done at times or notes in this workbook")
    ev = row(ctx, "test_events", event_id)
    a, rb, ru = t("test_activities"), t("activity_runbooks"), t("automation_runs")
    entered = now()
    todo = sorted([x for x in plan["rows"] if x["action"] == "complete"], key=lambda x: x["done_at"])
    stored = None
    done = []
    for x in todo:
        act = dict(ctx.conn.execute(select(a).where(a.c.id == x["activity_id"]).with_for_update()).mappings().one())
        if act["status"] in DONE:
            raise Conflict(f"{act['activity_code']} was updated online while you were checking. Check the file again")
        # The workbook is the evidence: stored once, then attached to each activity it completes.
        if stored is None:
            stored = evidence.upload(ctx, activity_id=act["id"], readiness_item_id=None, filename=filename, data=data,
                                     content_type=content_type, evidence_type="ExternalRecord", client_sha256=None,
                                     supersedes_id=None)
        else:
            work.submit_evidence(ctx, activity_id=act["id"], data={
                "evidence_type": "ExternalRecord", "storage_reference": stored["storage_reference"],
                "filename": stored["filename"], "checksum": stored["checksum"], "storage_backend": stored["storage_backend"],
                "size_bytes": stored["size_bytes"], "content_type": stored["content_type"], "scan_status": stored["scan_status"],
                "scan_engine": stored["scan_engine"], "scanned_at": stored["scanned_at"], "encryption": stored["encryption"],
                "retain_until": stored["retain_until"]})
        linked = ctx.conn.execute(select(rb.c.id).where(rb.c.activity_id == act["id"])).first()
        runs = [r for (r,) in ctx.conn.execute(select(ru.c.status).where(ru.c.activity_id == act["id"]))]
        how = ("Runbook" if "Successful" in runs else "ManualAfterFailedRun" if runs else "ManualRunbookUnused") \
            if linked else "Manual"
        note = "Done while ResilienceAI was unavailable, recorded in the offline pack" + \
            (f". {x['notes']}" if x["notes"] else "")
        review = bool(act["reviewer_user_id"])
        values = {"status": (A.SUBMITTED if review else A.COMPLETED).value,
                  "review_status": (R.PENDING if review else R.NOT_REQUIRED).value,
                  "completed_at": x["done_at"], "completed_how": how, "completed_mode": mode_for(ctx.conn, ev),
                  "completed_note": note[:2000], "blocked_reason": None, "recorded_offline": True,
                  "offline_done_by": x["done_by"], "offline_entered_by": ctx.me.user_id, "offline_entered_at": entered}
        new = dict(ctx.conn.execute(update(a).where(a.c.id == act["id"]).values(
            **values, version=act["version"] + 1, updated_at=entered).returning(a)).mappings().one())
        audit.record(ctx, "activity.recorded_offline", "Activity", act["id"], event_id=event_id,
                     old={"status": act["status"]},
                     new={"status": new["status"], "done_at": x["done_at"].isoformat(), "done_by": x["done_by"],
                          "notes": x["notes"], "file": filename, "sha256": plan["sha256"]})
        log(ctx, event_id, "Status", f"{act['activity_code']} done offline by {x['done_by']}"
            + (f": {x['notes']}" if x["notes"] else "") + f" (entered by {ctx.me.display_name} from {filename})",
            activity_id=act["id"], occurred_at=x["done_at"])
        done.append(act["activity_code"])
    for x in plan["rows"]:
        if x["action"] == "note":
            log(ctx, event_id, "Status", f"Offline note on {x['code']}"
                + (f" by {x['done_by']}" if x["done_by"] else "") + f": {x['notes']} (entered by {ctx.me.display_name})",
                activity_id=x["activity_id"])
    audit.record(ctx, "offline_progress.imported", "Event", event_id, event_id=event_id,
                 new={"file": filename, "sha256": plan["sha256"], "fingerprint": plan["fingerprint"],
                      "completed": done, "notes": plan["counts"]["note"]})
    return {"completed": len(done), "notes": plan["counts"]["note"], "codes": done,
            "awaiting_review": sum(1 for x in todo if row(ctx, "test_activities", x["activity_id"])["status"] == A.SUBMITTED.value)}
