"use client";

import { useState } from "react";
import { api, downloadFile, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { Panel, useAction } from "./ui";

/**
 * The test's offline pack: the plan, sequence, contacts and phone numbers as a PDF or Excel workbook, for when ResilienceAI, email or
 * chat are unreachable during the test. Shows whether the last pack downloaded is still current.
 */
export function OfflinePackPanel({ eventId, code }: { eventId: string; code: string }) {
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
