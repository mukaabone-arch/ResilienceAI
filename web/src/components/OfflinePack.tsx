"use client";

import { useState } from "react";
import { api, apiUpload, downloadFile, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { ErrorNotice, Panel, useAction } from "./ui";

/**
 * The test's offline pack: the plan, sequence, contacts and phone numbers as a PDF or Excel workbook, for when ResilienceAI, email or
 * chat are unreachable during the test. Shows whether the last pack downloaded is still current.
 */
export function OfflinePackPanel({ eventId, code, canImport = false, timezone }:
  { eventId: string; code: string; canImport?: boolean; timezone?: string }) {
  const { data, error, reload } = useApi<any>(`/test-events/${eventId}/offline-pack/status`);
  const { run, feedback } = useAction(reload);
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState<"" | "pdf" | "xlsx">("");
  if (error || !data) return null;
  const last = data.last_download;

  async function download(fmt: "pdf" | "xlsx") {
    setBusy(fmt);
    await run(() => downloadFile(`/test-events/${eventId}/offline-pack.${fmt}`, `${code}-offline-pack.${fmt}`), "Offline pack downloaded");
    setBusy("");
  }

  return (
    <Panel title="Offline pack" meta={last ? (last.up_to_date ? "Current" : "Out of date") : "Not downloaded yet"}
      action={<div className="btn-row">
        <button className="btn primary" onClick={() => download("pdf")} disabled={!!busy}>{busy === "pdf" ? "Preparing…" : "Download PDF"}</button>
        <button className="btn" onClick={() => download("xlsx")} disabled={!!busy}>{busy === "xlsx" ? "Preparing…" : "Download Excel"}</button>
      </div>}>
      {feedback}
      <p className="small" style={{ margin: 0 }}>Sequence, contacts with phone numbers, readiness and milestones, for use if ResilienceAI,
        email or chat are unavailable during the test. The Excel version has columns to log progress offline. {data.advice.split(".")[0]}.</p>
      {last && <p className={`xs ${last.up_to_date ? "muted" : "overdue"}`} style={{ margin: "8px 0 0" }}>
        Last downloaded ({last.format === "xlsx" ? "Excel" : "PDF"}) by {last.by}, {fmtDateTime(last.at)}.{" "}
        {last.up_to_date ? "The plan hasn't changed since." : "The plan has changed since: download a fresh copy."}</p>}
      {data.missing_phones.length > 0 && <p className="xs muted" style={{ margin: "6px 0 0" }}>
        No phone number yet for {data.missing_phones.slice(0, 4).join(", ")}{data.missing_phones.length > 4 ? ` and ${data.missing_phones.length - 4} more` : ""}.</p>}
      {canImport && <OfflineProgressImport eventId={eventId} timezone={timezone} onDone={reload} />}
      {!data.my_phone && (
        <form className="op-phone" onSubmit={(e) => { e.preventDefault(); run(() => api("PUT", "/me/contact", { phone }), "Your phone number is saved"); }}>
          <label htmlFor="op-phone" className="xs">Your phone, so you appear in offline packs</label>
          <div className="btn-row"><input id="op-phone" className="input" placeholder="+91 98200 12345" value={phone} onChange={(e) => setPhone(e.target.value)} />
            <button className="btn" disabled={!phone.trim()}>Save</button></div>
        </form>
      )}
    </Panel>
  );
}

type Row = { line: number; code: string; title: string; done_at: string | null; done_by: string | null; notes: string | null;
  action: "complete" | "note" | "skip" | "error"; remarks: string[]; problems: string[] };
type Check = { filename: string; notices: string[]; rows: Row[]; problems: number; changes: number;
  counts: { complete: number; note: number; skip: number; error: number } };
const OUTCOME = { complete: "Complete", note: "Note", skip: "Skip", error: "Problem" };

/** Bring progress logged in the Excel offline pack back in: activities complete at the times written in the pack. */
function OfflineProgressImport({ eventId, timezone, onDone }: { eventId: string; timezone?: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [key, setKey] = useState(0);
  const [check, setCheck] = useState<Check | null>(null);
  const [busy, setBusy] = useState<"" | "check" | "import">("");
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<string | null>(null);

  async function send(path: string) {
    const form = new FormData();
    form.append("file", file as File);
    return apiUpload(`/test-events/${eventId}/${path}`, form);
  }
  async function runCheck() {
    setBusy("check"); setError(null); setCheck(null); setDone(null);
    try { setCheck(await send("offline-progress/preview")); } catch (e) { setError(e); }
    setBusy("");
  }
  async function runImport() {
    setBusy("import"); setError(null);
    try {
      const r = await send("offline-progress");
      setDone(`${r.completed} activit${r.completed === 1 ? "y" : "ies"} completed at the times in the pack`
        + (r.awaiting_review ? ` (${r.awaiting_review} waiting for review)` : "")
        + (r.notes ? `, ${r.notes} note${r.notes === 1 ? "" : "s"} added to the timeline` : "")
        + ". The workbook is attached to each as evidence.");
      setCheck(null); setFile(null); setKey((k) => k + 1); onDone();
    } catch (e) { setError(e); }
    setBusy("");
  }

  if (!open) {
    return (
      <div className="op-import">
        <p className="small" style={{ margin: 0 }}>Worked offline? Upload the filled-in Excel pack to record each step at the time written in it.</p>
        <button className="btn" onClick={() => setOpen(true)}>Import offline progress</button>
      </div>
    );
  }
  const shown = (check?.rows ?? []).filter((r) => r.action !== "skip" || r.remarks.length);
  return (
    <div className="op-import open">
      <h3 style={{ margin: 0, fontSize: "var(--t-md)" }}>Import offline progress</h3>
      <p className="small" style={{ margin: "4px 0 10px" }}>Use the Excel pack downloaded from this test, with Done at, Done by and Notes filled
        in. Times are read in the test&apos;s time zone{timezone ? ` (${timezone})` : ""}. Nothing changes until you choose Import.</p>
      <ErrorNotice error={error} />
      {done && <div className="notice ok" role="status">{done}</div>}
      <div className="btn-row">
        <input key={key} type="file" accept=".xlsx" className="input" aria-label="Filled-in offline pack (Excel)"
          onChange={(e) => { setFile(e.target.files?.[0] ?? null); setCheck(null); setDone(null); }} />
        <button className="btn primary" onClick={runCheck} disabled={!file || !!busy}>{busy === "check" ? "Checking…" : "Check the file"}</button>
        <button className="btn quiet" onClick={() => { setOpen(false); setCheck(null); setError(null); }}>Close</button>
      </div>
      {check && (
        <div style={{ marginTop: 12 }}>
          {check.notices.map((n) => <p key={n} className="xs muted" style={{ margin: "0 0 6px" }}>{n}</p>)}
          <div className={`notice ${check.problems ? "error" : "ok"}`} role={check.problems ? "alert" : "status"}>
            {check.problems
              ? `${check.problems} row${check.problems === 1 ? " has a problem" : "s have problems"}. Fix the workbook and check it again; nothing is imported until every row is correct.`
              : check.changes
                ? `${check.counts.complete} activit${check.counts.complete === 1 ? "y" : "ies"} to complete and ${check.counts.note} note${check.counts.note === 1 ? "" : "s"} to add.`
                : "Nothing new to import: every step in this pack is already recorded."}
          </div>
          {shown.length > 0 && (
            <div className="ci-table" style={{ maxHeight: "40vh", marginTop: 8 }}>
              <table className="table">
                <thead><tr><th>Activity</th><th style={{ width: "38%" }}>Outcome</th></tr></thead>
                <tbody>{shown.map((r) => (
                  <tr key={r.line} className={`ci-${r.action === "complete" ? "add" : r.action}`}>
                    <td><span className="xs muted">{r.code} </span>{r.title}
                      {(r.done_at || r.done_by) && <div className="sub">{[r.done_at && `Done ${fmtDateTime(r.done_at, timezone)}`,
                        r.done_by && `by ${r.done_by}`].filter(Boolean).join(" ")}</div>}
                      {r.notes && <div className="sub">&ldquo;{r.notes}&rdquo;</div>}</td>
                    <td className="small"><strong>{OUTCOME[r.action]}</strong>
                      {[...r.problems, ...r.remarks].map((m, i) => <div key={i} className="sub">{m}</div>)}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          <div className="btn-row" style={{ justifyContent: "flex-end", marginTop: 10 }}>
            <button className="btn primary" onClick={runImport} disabled={!!busy || check.problems > 0 || check.changes === 0}>
              {busy === "import" ? "Importing…" : `Import ${check.counts.complete} step${check.counts.complete === 1 ? "" : "s"}`
                + (check.counts.note ? ` and ${check.counts.note} note${check.counts.note === 1 ? "" : "s"}` : "")}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
