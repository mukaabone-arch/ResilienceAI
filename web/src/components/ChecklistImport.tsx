"use client";

import { useState } from "react";
import { apiUpload, downloadFile } from "@/lib/api";
import { ErrorNotice } from "./ui";

/**
 * Import the bank's own readiness checklist (Excel or CSV) into a test. Step 1 picks the file and shows a preview of
 * exactly what would be added; step 2 imports it. Rows already in the test are skipped, so a file can be imported again.
 */
type Row = { line: number; title: string; reference?: string; category?: string; team?: string; owner?: string;
  is_mandatory: boolean; evidence_required: boolean; action: "add" | "skip" | "error"; notes: string[]; problems: string[] };
type Preview = { filename: string; header_row: number; columns: Record<string, string>; ignored_columns: string[];
  rows: Row[]; counts: { add: number; skip: number; error: number } };

const FIELD: Record<string, string> = { title: "Condition", description: "Description", team: "Owning team", owner: "Owner",
  mandatory: "Mandatory", evidence: "Evidence required", reference: "Reference", category: "Category" };

export function ChecklistImport({ eventId, onClose, onDone }: { eventId: string; onClose: () => void; onDone: (msg: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function send(path: string) {
    const form = new FormData();
    form.append("file", file as File);
    return apiUpload(path, form);
  }
  async function check() {
    if (!file) return;
    setBusy(true); setError(null); setPreview(null);
    try { setPreview(await send(`/test-events/${eventId}/readiness-import/preview`)); } catch (e) { setError(e); }
    setBusy(false);
  }
  async function confirm() {
    setBusy(true); setError(null);
    try {
      const out = await send(`/test-events/${eventId}/readiness-import`);
      onDone(`${out.added} readiness condition${out.added === 1 ? "" : "s"} imported` + (out.skip ? `; ${out.skip} already present` : ""));
    } catch (e) { setError(e); setBusy(false); }
  }

  return (
    <div className="dialog-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="dialog wide" role="dialog" aria-modal="true" aria-labelledby="ci-title">
        <header>
          <h2 id="ci-title">Import a readiness checklist</h2>
          <p>Bring in your own checklist from Excel or CSV, one condition per row. You&apos;ll see exactly what would be added before anything changes.</p>
        </header>
        <div className="body">
          <ErrorNotice error={error} />
          <div className="field">
            <label htmlFor="ci-file">Checklist file</label>
            <input id="ci-file" type="file" className="input" accept=".xlsx,.csv"
              onChange={(e) => { setFile(e.target.files?.[0] ?? null); setPreview(null); setError(null); }} />
            <span className="hint">Excel (.xlsx, first sheet) or CSV, up to 2 MB and 500 rows. Columns such as Condition, Owning team, Owner,
              Mandatory, Evidence required, Ref and Category are recognised by name, in any order.{" "}
              <button type="button" className="linklike" onClick={() => downloadFile("/readiness-import/template.csv", "readiness-checklist-template.csv")}>
                Download a template</button></span>
          </div>
          {preview && (
            <div className="ci-preview">
              <p className="small">
                <strong>{preview.counts.add}</strong> to add, {preview.counts.skip} already present or repeated
                {preview.counts.error ? <>, <strong className="overdue">{preview.counts.error} with problems</strong> (not imported)</> : ""}.
                <span className="muted"> Header found on row {preview.header_row}: {Object.entries(preview.columns).map(([f, h]) => `${FIELD[f]} = "${h}"`).join(", ")}.
                  {preview.ignored_columns.length > 0 && ` Ignored: ${preview.ignored_columns.join(", ")}.`}</span>
              </p>
              <div className="ci-table">
                <table className="table">
                  <thead><tr><th>Row</th><th>Condition</th><th>Team and owner</th><th>Rules</th><th>Outcome</th></tr></thead>
                  <tbody>{preview.rows.map((r) => (
                    <tr key={r.line} className={`ci-${r.action}`}>
                      <td className="small">{r.line}</td>
                      <td>{r.reference && <span className="xs muted">{r.reference} </span>}{r.title || <em className="muted">empty</em>}
                        {r.category && <div className="sub">{r.category}</div>}</td>
                      <td className="small">{r.team ?? "-"}<div className="sub">{r.owner ?? "No owner (test manager)"}</div></td>
                      <td className="small">{r.is_mandatory ? "Mandatory" : "Optional"}{r.evidence_required && <div className="sub">Evidence required</div>}</td>
                      <td className="small"><strong>{{ add: "Add", skip: "Skip", error: "Not imported" }[r.action]}</strong>
                        {[...r.problems, ...r.notes].map((n, i) => <div key={i} className="sub">{n}</div>)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            </div>
          )}
        </div>
        <footer>
          <button type="button" className="btn" onClick={onClose} disabled={busy}>Cancel</button>
          {preview && preview.counts.add > 0
            ? <button type="button" className="btn primary" onClick={confirm} disabled={busy}>{busy ? "Importing…" : `Import ${preview.counts.add} condition${preview.counts.add === 1 ? "" : "s"}`}</button>
            : <button type="button" className="btn primary" onClick={check} disabled={busy || !file}>{busy ? "Checking…" : "Check the file"}</button>}
        </footer>
      </div>
    </div>
  );
}
