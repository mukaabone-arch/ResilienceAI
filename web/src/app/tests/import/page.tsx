"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ErrorNotice, Loading } from "@/components/ui";
import { apiUpload, downloadFile, useApi } from "@/lib/api";
import { useMe } from "@/lib/me";
import { fmtDateTime } from "@/lib/format";

/**
 * Load a whole programme from one Excel workbook: applications, tests and each test's activities.
 * Check the file first (nothing changes), then import. Nothing is imported while any row has a problem.
 */
type Outcome = { action: "add" | "update" | "skip" | "error"; notes: string[]; problems: string[]; line: number };
type AppRow = Outcome & { code: string; name: string; criticality: string; test_manager?: string; business_owner?: string;
  technical_lead?: string };
type TestRow = Outcome & { ref: string; title: string; category?: string; criticality?: string; start?: string; end?: string;
  timezone: string; applications: string[]; manager?: string; event_code?: string };
type ActRow = Outcome & { test: string; code: string; title: string; owner?: string; priority: string; due?: string;
  depends_on: string[] };
type Counts = { add: number; update: number; skip: number; error: number };
type Preview = { filename: string; programme: { id: string; name: string };
  sheets: Record<string, { sheet: string; header_row: number; ignored_columns: string[] }>;
  applications: AppRow[]; tests: TestRow[]; activities: ActRow[];
  counts: { applications: Counts; tests: Counts; activities: Counts }; problems: number; changes: number };

const KINDS = [
  { key: "applications", label: "Applications" },
  { key: "tests", label: "Tests" },
  { key: "activities", label: "Activities" },
] as const;
type Kind = (typeof KINDS)[number]["key"];
const SHOW = 300;
const OUTCOME = { add: "Add", update: "Update", skip: "Skip", error: "Problem" };

function plural(n: number, one: string, many: string) { return `${n.toLocaleString("en-IN")} ${n === 1 ? one : many}`; }

export default function ImportProgramme() {
  const { data: me } = useMe() as { data: any };
  const { data: programmes } = useApi<any[]>("/test-programmes");
  const [programme, setProgramme] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [kind, setKind] = useState<Kind>("tests");
  const [onlyIssues, setOnlyIssues] = useState(false);
  const [busy, setBusy] = useState<"" | "check" | "import">("");
  const [error, setError] = useState<unknown>(null);
  const [fileKey, setFileKey] = useState(0);
  const [done, setDone] = useState<{ added: Record<string, number>; skipped: Record<string, number>; programme: { name: string } } | null>(null);

  useEffect(() => {
    if (programmes?.length && !programme) setProgramme((programmes.find((p) => p.status === "Active") ?? programmes[0]).id);
  }, [programmes, programme]);

  const allowed = me?.roles?.some((r: string) => ["DRProgrammeManager", "TestManager"].includes(r));

  function reset() { setPreview(null); setDone(null); setError(null); }
  async function send(path: string) {
    const form = new FormData();
    form.append("programme_id", programme);
    form.append("file", file as File);
    return apiUpload(path, form);
  }
  async function check() {
    if (!file || !programme) return;
    setBusy("check"); reset();
    try {
      const p: Preview = await send("/programme-import/preview");
      setPreview(p);
      const first = KINDS.find((k) => p.counts[k.key].error) ?? KINDS.find((k) => p[k.key].length) ?? KINDS[1];
      setKind(first.key);
      setOnlyIssues(p.problems > 0);
    } catch (e) { setError(e); }
    setBusy("");
  }
  async function run() {
    setBusy("import"); setError(null);
    try { setDone(await send("/programme-import")); setPreview(null); setFile(null); setFileKey((k) => k + 1); } catch (e) { setError(e); }
    setBusy("");
  }

  const rows = useMemo(() => {
    if (!preview) return [];
    const all = preview[kind] as Outcome[];
    return onlyIssues ? all.filter((r) => r.action === "error" || r.notes.length) : all;
  }, [preview, kind, onlyIssues]);

  if (!me || !programmes) return <Loading what="Loading" />;
  if (!allowed) {
    return <div className="notice error" role="alert">Only a DR programme manager or a test manager imports a programme.</div>;
  }

  const c = preview?.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Import a programme from Excel</h1>
          <p>Load your applications, the year&apos;s tests and each test&apos;s activities in one workbook. You&apos;ll see everything
            that would change before anything is saved, and nothing is imported until every row is correct.</p>
        </div>
        <Link className="btn" href="/tests">Back to tests</Link>
      </div>

      {done && (
        <div className="notice ok" role="status">
          Imported into {done.programme.name}: {plural(done.added.applications, "application", "applications")},{" "}
          {plural(done.added.tests, "test", "tests")} and {plural(done.added.activities, "activity", "activities")}.
          {(done.skipped.tests + done.skipped.activities + done.skipped.applications) > 0 &&
            ` ${(done.skipped.tests + done.skipped.activities + done.skipped.applications).toLocaleString("en-IN")} rows were already there and were skipped.`}
          {" "}Activity owners have been invited to their tests. <Link href="/tests">Open the tests</Link>
        </div>
      )}

      <section className="panel">
        <div className="panel-body">
          <ErrorNotice error={error} />
          <div className="pi-form">
            <div className="field">
              <label htmlFor="pi-prog">Programme</label>
              <select id="pi-prog" className="select" value={programme} onChange={(e) => { setProgramme(e.target.value); reset(); }}>
                {programmes.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </div>
            <div className="field">
              <label htmlFor="pi-file">Programme workbook</label>
              <input key={fileKey} id="pi-file" type="file" className="input" accept=".xlsx"
                onChange={(e) => { setFile(e.target.files?.[0] ?? null); reset(); }} />
            </div>
            <button type="button" className="btn primary" onClick={check} disabled={!file || !programme || !!busy}>
              {busy === "check" ? "Checking…" : "Check the file"}</button>
          </div>
          <p className="hint" style={{ marginTop: 10 }}>
            Excel (.xlsx) with an Applications, a Tests and an Activities sheet; any can be left out. Up to 10 MB, 1,000 tests and
            20,000 activities.{" "}
            <button type="button" className="linklike"
              onClick={() => downloadFile("/programme-import/template.xlsx", "resilienceai-programme-template.xlsx").catch(setError)}>
              Download the template</button>, which explains each column and has example rows.
          </p>
        </div>
      </section>

      {preview && c && (
        <section className="panel" style={{ marginTop: 20 }}>
          <div className="panel-head">
            <h2>What this file would do</h2>
            <span className="meta">{preview.filename} into {preview.programme.name}</span>
          </div>
          <div className="panel-body">
            {preview.problems > 0 ? (
              <div className="notice error" role="alert">
                {plural(preview.problems, "row has a problem", "rows have problems")}. Fix {preview.problems === 1 ? "it" : "them"} in
                the file and check it again; nothing is imported until every row is correct.
              </div>
            ) : preview.changes === 0 ? (
              <div className="notice ok">Everything in this file is already in ResilienceAI. There&apos;s nothing to import.</div>
            ) : (
              <div className="notice ok">The file is ready to import. Rows marked Skip are already in ResilienceAI; Update changes an application&apos;s people.</div>
            )}
            <div className="pi-counts">
              {KINDS.map((k) => (
                <button key={k.key} type="button" className="pi-count" aria-pressed={kind === k.key} onClick={() => setKind(k.key)}>
                  <span className="pi-count-label">{k.label}</span>
                  <span className="pi-count-num">{c[k.key].add.toLocaleString("en-IN")}<span> to add</span></span>
                  <span className="pi-count-sub">
                    {c[k.key].update ? `${c[k.key].update} updated, ` : ""}
                    {c[k.key].skip ? `${c[k.key].skip.toLocaleString("en-IN")} already there` : "None already there"}
                    {c[k.key].error ? <strong className="overdue">{`, ${c[k.key].error} with problems`}</strong> : null}
                  </span>
                </button>
              ))}
            </div>
            <div className="btn-row" style={{ justifyContent: "space-between", margin: "16px 0 8px" }}>
              <span className="small muted">
                {preview.sheets[kind] ? `Sheet "${preview.sheets[kind].sheet}", header on row ${preview.sheets[kind].header_row}`
                  + (preview.sheets[kind].ignored_columns.length ? `. Ignored columns: ${preview.sheets[kind].ignored_columns.join(", ")}` : "")
                  : "This sheet isn't in the file"}
              </span>
              <label className="small"><input type="checkbox" checked={onlyIssues} onChange={(e) => setOnlyIssues(e.target.checked)} />{" "}
                Only rows with problems or notes</label>
            </div>
            {rows.length === 0 ? <p className="panel-empty">{onlyIssues ? "No problems or notes on this sheet." : "No rows on this sheet."}</p> : (
              <div className="ci-table pi-table">
                <table className="table">
                  <thead>{kind === "applications"
                    ? <tr><th>Row</th><th>Code</th><th>Name</th><th>Criticality</th><th>People</th><th>Outcome</th></tr>
                    : kind === "tests"
                      ? <tr><th>Row</th><th>Test</th><th>Window</th><th>Applications</th><th>Test manager</th><th>Outcome</th></tr>
                      : <tr><th>Row</th><th>Test</th><th>Activity</th><th>Owner</th><th>Due</th><th>Depends on</th><th>Outcome</th></tr>}
                  </thead>
                  <tbody>{rows.slice(0, SHOW).map((r) => (
                    <tr key={r.line} className={`ci-${r.action}`}>
                      <td className="small">{r.line}</td>
                      {kind === "applications" && (() => { const x = r as AppRow; return <>
                        <td>{x.code || <em className="muted">empty</em>}</td><td>{x.name}</td><td className="small">{x.criticality}</td>
                        <td className="small">{[x.test_manager && `Test manager ${x.test_manager}`, x.business_owner && `Business owner ${x.business_owner}`,
                          x.technical_lead && `Technical lead ${x.technical_lead}`].filter(Boolean).map((t) => <div key={t as string}>{t}</div>)}</td></>; })()}
                      {kind === "tests" && (() => { const x = r as TestRow; return <>
                        <td><span className="xs muted">{x.ref} </span>{x.title || <em className="muted">empty</em>}
                          <div className="sub">{[x.category, x.criticality].filter(Boolean).join(", ")}</div></td>
                        <td className="small">{x.start ? fmtDateTime(x.start, x.timezone) : "-"}
                          <div className="sub">to {x.end ? fmtDateTime(x.end, x.timezone) : "-"} ({x.timezone})</div></td>
                        <td className="small">{x.applications.join(", ") || "-"}</td>
                        <td className="small">{x.manager ?? "-"}</td></>; })()}
                      {kind === "activities" && (() => { const x = r as ActRow; return <>
                        <td className="small">{x.test}</td>
                        <td><span className="xs muted">{x.code} </span>{x.title || <em className="muted">empty</em>}</td>
                        <td className="small">{x.owner ?? "Test manager"}</td>
                        <td className="small">{x.due ? fmtDateTime(x.due) : "-"}</td>
                        <td className="small">{x.depends_on.join(", ") || "-"}</td></>; })()}
                      <td className="small"><strong>{OUTCOME[r.action]}</strong>
                        {[...r.problems, ...r.notes].map((n, i) => <div key={i} className="sub">{n}</div>)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
            {rows.length > SHOW && <p className="small muted" style={{ marginTop: 8 }}>
              Showing the first {SHOW} of {rows.length.toLocaleString("en-IN")} rows. All of them are checked and imported.</p>}
            <div className="btn-row" style={{ justifyContent: "flex-end", marginTop: 16 }}>
              <button type="button" className="btn primary" onClick={run} disabled={!!busy || preview.problems > 0 || preview.changes === 0}>
                {busy === "import" ? "Importing… this can take a minute for a large programme"
                  : `Import ${plural(c.tests.add, "test", "tests")} and ${plural(c.activities.add, "activity", "activities")}`
                    + (c.applications.add ? ` (${plural(c.applications.add, "new application", "new applications")})` : "")}
              </button>
            </div>
          </div>
        </section>
      )}
    </>
  );
}
