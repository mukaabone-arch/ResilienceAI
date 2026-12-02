"use client";

import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { ErrorNotice, Loading, Panel, useAction, useDialog } from "./ui";

/**
 * Execution mode: how far runbook automation may go.
 *   Manual     runbooks are off; people do the steps and upload evidence
 *   Assisted   runbooks run only when a named person approves each run
 *   Automated  runbooks may also start on their own, within the CISO-approved autonomy policy
 * The organisation sets the ceiling; a business service or a test can only be set lower. More automation is
 * proposed and approved by the CISO; less takes effect at once. A test keeps its mode once it is live.
 */
export const MODE_TEXT: Record<string, string> = {
  Manual: "Runbooks are off. People do the steps and upload evidence.",
  Assisted: "Runbooks run only when a named person approves each run.",
  Automated: "Runbooks can also start on their own, within the CISO-approved autonomy policy.",
};
const MODES = ["Manual", "Assisted", "Automated"];

export function ModeTag({ mode }: { mode: string }) {
  return <span className={`mode-tag ${mode.toLowerCase()}`}>{mode}</span>;
}

/* ---------------------------------------------------------------- test ---------------------------------------------------------------- */
export function TestModePanel({ eventId, onChanged }: { eventId: string; onChanged?: () => void }) {
  const { data, error, reload } = useApi<any>(`/test-events/${eventId}/execution-mode`);
  const { run, feedback } = useAction(() => { reload(); onChanged?.(); });
  const { ask, node } = useDialog();
  if (error) return null;
  if (!data) return <Panel title="Execution mode"><Loading /></Panel>;

  async function lower() {
    const v = await ask({ title: "Run this test with less automation", confirm: "Set it now",
      description: "This applies at once, including while the test is live. Waiting run requests expire if it becomes Manual; jobs already running aren't stopped.",
      fields: [{ name: "mode", label: "Mode for this test", kind: "select", options: data.lower_options.map((m: string) => ({ value: m, label: `${m}: ${MODE_TEXT[m]}` })) },
        { name: "reason", label: "Reason (recorded and shown on the test)", kind: "textarea", required: true }] });
    if (v) run(() => api("PUT", `/test-events/${eventId}/execution-mode`, { mode: v.mode, reason: v.reason }), `This test is now ${v.mode}`);
  }
  async function lift() {
    const v = await ask({ title: "Return this test to the usual mode?", confirm: "Return it",
      description: `It goes back to ${data.base}, as set by ${data.base === data.mode ? "its ceiling" : "the organisation or its business service"}.`,
      fields: [{ name: "reason", label: "Reason (recorded)", kind: "textarea", required: true }] });
    if (v) run(() => api("PUT", `/test-events/${eventId}/execution-mode`, { mode: null, reason: v.reason }), "Test returned to its usual mode");
  }

  return (
    <Panel title="Execution mode" action={<div className="btn-row">
      {data.can_lower && <button className="btn quiet" onClick={lower}>Use less automation</button>}
      {data.can_lift && <button className="btn quiet" onClick={lift}>Return to {data.base}</button>}
    </div>}>
      {feedback}
      <div className="mode-line"><ModeTag mode={data.mode} /><span className="small">{MODE_TEXT[data.mode]}</span></div>
      <p className="xs muted" style={{ margin: "6px 0 0" }}>
        Set by {data.source}{data.frozen && data.source !== "this test" ? "; kept for as long as the test is live" : ""}.
        {data.test_setting && <> {data.test_set_by} lowered it {fmtDateTime(data.test_set_at)}: &ldquo;{data.test_reason}&rdquo;</>}
      </p>
      {node}
    </Panel>
  );
}

/* ------------------------------------------------------------ governance ------------------------------------------------------------- */
export function ExecutionModePanel() {
  const { data, error, reload } = useApi<any>("/execution-mode");
  const { run, feedback } = useAction(reload);
  const { ask, node } = useDialog();
  if (error) return null;
  if (!data) return <Panel title="Execution mode"><Loading /></Panel>;
  const cur: string = data.mode;
  const lowerModes = MODES.filter((m) => MODES.indexOf(m) < MODES.indexOf(cur));
  const higherModes = MODES.filter((m) => MODES.indexOf(m) > MODES.indexOf(cur));
  const p = data.proposal;
  const liveNote = data.live_tests ? `${data.live_tests} test${data.live_tests === 1 ? " is" : "s are"} live now.` : "No test is live now.";

  async function pullBack() {
    const v = await ask({ title: "Move the organisation to less automation", confirm: "Change it now", danger: true,
      description: `This takes effect at once for tests that haven't gone live. ${liveNote} Waiting run requests expire on tests that become Manual; jobs already running aren't stopped, and their owners are told.`,
      fields: [{ name: "mode", label: "New mode", kind: "select", options: lowerModes.map((m) => ({ value: m, label: `${m}: ${MODE_TEXT[m]}` })) },
        { name: "live", label: "Live tests", kind: "select", options: [{ value: "no", label: "Leave live tests as they are" }, { value: "yes", label: "Change live tests too" }] },
        { name: "reason", label: "Reason (recorded)", kind: "textarea", required: true }] });
    if (v) run(() => api("POST", "/execution-mode/changes", { mode: v.mode, reason: v.reason, apply_to_live: v.live === "yes" }), `The organisation is now ${v.mode}`);
  }
  async function propose() {
    const v = await ask({ title: "Propose more automation", confirm: "Send to the CISO",
      description: "Nothing changes until the CISO approves it. Automated also needs an autonomy policy in force before any runbook starts on its own.",
      fields: [{ name: "mode", label: "Proposed mode", kind: "select", options: higherModes.map((m) => ({ value: m, label: `${m}: ${MODE_TEXT[m]}` })) },
        { name: "live", label: "When approved", kind: "select", options: [{ value: "no", label: "Apply to tests not yet live" }, { value: "yes", label: "Apply to live tests too" }] },
        { name: "reason", label: "Why the organisation is ready for it", kind: "textarea", required: true }] });
    if (v) run(() => api("POST", "/execution-mode/changes", { mode: v.mode, reason: v.reason, apply_to_live: v.live === "yes" }), "Proposal sent to the CISO");
  }
  async function decide(approve: boolean) {
    const v = await ask({ title: approve ? `Approve the move to ${p.mode}?` : `Reject the move to ${p.mode}?`,
      confirm: approve ? "Approve" : "Reject", danger: !approve,
      description: approve ? `The organisation moves from ${cur} to ${p.mode}${p.apply_to_live ? ", live tests included" : " for tests not yet live"}.` : "The proposer sees your reason.",
      fields: [{ name: "note", label: approve ? "Basis for approval (recorded)" : "Reason (recorded)", kind: "textarea", required: true }] });
    if (v) run(() => api("POST", `/execution-mode/changes/${p.id}/decision`, { approve, note: v.note }), approve ? `The organisation is now ${p.mode}` : "Proposal rejected");
  }
  async function serviceMode(s: any, lift: boolean) {
    const options = MODES.filter((m) => MODES.indexOf(m) < MODES.indexOf(cur));
    const v = await ask(lift
      ? { title: `Lift ${s.name}'s lower mode?`, confirm: "Lift it", description: `It goes back to the organisation's mode, ${cur}, for tests not yet live.`,
          fields: [{ name: "reason", label: "Reason (recorded)", kind: "textarea", required: true }] }
      : { title: `Set ${s.name} lower than the organisation`, confirm: "Set it now",
          description: `Tests of this business service run with less automation than ${cur}. Only the CISO can lift it again.`,
          fields: [{ name: "mode", label: "Mode for this service", kind: "select", options: options.map((m) => ({ value: m, label: `${m}: ${MODE_TEXT[m]}` })) },
            { name: "live", label: "Live tests", kind: "select", options: [{ value: "no", label: "Leave live tests as they are" }, { value: "yes", label: "Change live tests too" }] },
            { name: "reason", label: "Reason (recorded)", kind: "textarea", required: true }] });
    if (v) run(() => api("PUT", `/business-services/${s.id}/execution-mode`, { mode: lift ? null : v.mode, reason: v.reason, apply_to_live: v.live === "yes" }),
      lift ? `${s.name} follows the organisation again` : `${s.name} is now ${v.mode}`);
  }

  return (
    <>
      {feedback}
      <Panel title="Execution mode" meta={data.in_force ? `Since ${fmtDateTime(data.in_force.in_force_from)}` : "Not set up yet: Assisted applies"}
        action={<div className="btn-row">
          {data.can_lower && lowerModes.length > 0 && <button className="btn danger" onClick={pullBack}>Less automation</button>}
          {data.can_propose && higherModes.length > 0 && !p && <button className="btn" onClick={propose}>Propose more automation</button>}
        </div>}>
        <div className="mode-scale" role="list" aria-label="Execution modes">
          {MODES.map((m) => (
            <div key={m} role="listitem" className={m === cur ? "mode-step on" : "mode-step"} aria-current={m === cur ? "true" : undefined}>
              <strong>{m}</strong><span className="xs">{MODE_TEXT[m]}</span>
            </div>
          ))}
        </div>
        {data.in_force && <p className="xs muted" style={{ margin: "8px 0 0" }}>
          {data.in_force.decided_by_name ? `Approved by ${data.in_force.decided_by_name} (CISO)` : `Set by ${data.in_force.requested_by_name}`}: &ldquo;{data.in_force.decision_note ?? data.in_force.reason}&rdquo;. {liveNote} Live tests keep the mode they started with.</p>}
        {p && (
          <div className="mode-proposal">
            <div><strong>Waiting for the CISO:</strong> move to {p.mode}{p.apply_to_live ? ", live tests included" : ""}.
              <span className="xs muted"> Proposed by {p.requested_by_name} {fmtDateTime(p.requested_at)}: &ldquo;{p.reason}&rdquo;</span></div>
            <div className="btn-row">
              {data.can_decide && <><button className="btn primary" onClick={() => decide(true)}>Approve</button><button className="btn" onClick={() => decide(false)}>Reject</button></>}
              {(data.can_propose) && <button className="btn quiet" onClick={() => run(() => api("POST", `/execution-mode/changes/${p.id}/withdraw`), "Proposal withdrawn")}>Withdraw</button>}
            </div>
          </div>
        )}
      </Panel>
      {data.services.length > 0 && (
        <Panel title="Business services" meta="Set lower than the organisation" flush>
          <table className="table">
            <thead><tr><th>Service</th><th>Mode</th><th>Why</th><th /></tr></thead>
            <tbody>{data.services.map((s: any) => (
              <tr key={s.id}>
                <td>{s.name}<div className="sub">{s.criticality} criticality</div></td>
                <td>{s.mode ? <ModeTag mode={s.mode} /> : <span className="small muted">Follows the organisation ({cur})</span>}</td>
                <td className="small">{s.mode ? <>{s.reason}<div className="sub">{s.set_by}, {fmtDateTime(s.set_at)}</div></> : ""}</td>
                <td style={{ textAlign: "right" }}>
                  {s.mode && data.can_lift_service && <button className="btn quiet" onClick={() => serviceMode(s, true)}>Lift</button>}
                  {!s.mode && data.can_set_service && cur !== "Manual" && <button className="btn quiet" onClick={() => serviceMode(s, false)}>Set lower</button>}
                </td>
              </tr>
            ))}</tbody>
          </table>
        </Panel>
      )}
      {data.history.length > 0 && (
        <Panel title="Execution mode history" flush>
          <table className="table">
            <thead><tr><th>Change</th><th>Outcome</th><th>By</th><th>Reason</th></tr></thead>
            <tbody>{data.history.map((h: any) => (
              <tr key={h.id}>
                <td>{h.previous_mode ? `${h.previous_mode} to ${h.mode}` : `Set to ${h.mode}`}{h.apply_to_live && <div className="sub">live tests included</div>}</td>
                <td className="small">{({ InForce: "In force", Superseded: "Replaced", Proposed: "Waiting for the CISO" } as any)[h.status] ?? h.status}
                  <div className="sub">{fmtDateTime(h.decided_at ?? h.in_force_from ?? h.requested_at)}</div></td>
                <td className="small">{h.requested_by_name}{h.decided_by_name && <div className="sub">decided by {h.decided_by_name}</div>}</td>
                <td className="small">{h.reason}{h.decision_note && <div className="sub">{h.decision_note}</div>}</td>
              </tr>
            ))}</tbody>
          </table>
        </Panel>
      )}
      {node}
    </>
  );
}

/* ---------------------------------------------------------------- setup ---------------------------------------------------------------- */
export function SetupWizard({ onDone }: { onDone: () => void }) {
  const [mode, setMode] = useState("Assisted");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState<any>(null);

  async function save() {
    setBusy(true); setError(null);
    try { setDone(await api("POST", "/execution-mode/setup", { mode, reason: reason || undefined })); }
    catch (e) { setError(e); }
    setBusy(false);
  }

  if (done) return (
    <div className="setup-card">
      <h2>You&apos;re set up</h2>
      <p>Tests run in <strong>{done.in_force.mode}</strong> mode: {MODE_TEXT[done.in_force.mode]}</p>
      {done.proposal && <p>Your request for <strong>Automated</strong> is waiting for the CISO on the Governance page.
        Until it is approved, Assisted applies. Automated also needs an autonomy policy before any runbook starts on its own.</p>}
      <p className="small muted">You can change this later on the Governance page. Less automation takes effect at once; more needs the CISO&apos;s approval.</p>
      <div className="btn-row"><button className="btn primary" onClick={onDone}>Continue</button></div>
    </div>
  );

  return (
    <div className="setup-card">
      <h2>How should your tests be executed?</h2>
      <p className="small">Choose how far runbook automation may go. You can change it later on the Governance page, for example after a change in
        your organisation&apos;s controls. A business service or a single test can always be set lower.</p>
      <ErrorNotice error={error} />
      <div className="setup-options" role="radiogroup" aria-label="Execution mode">
        {MODES.map((m) => (
          <label key={m} className={mode === m ? "setup-option on" : "setup-option"}>
            <input type="radio" name="mode" value={m} checked={mode === m} onChange={() => setMode(m)} />
            <span>
              <strong>{m}{m === "Assisted" && <span className="xs muted"> (recommended to start)</span>}</strong>
              <span className="small block">{MODE_TEXT[m]}</span>
              {m === "Automated" && <span className="xs muted block">Needs the CISO&apos;s approval: Assisted applies until then.</span>}
            </span>
          </label>
        ))}
      </div>
      <div className="field"><label htmlFor="setup-reason">Note for the record (optional)</label>
        <input id="setup-reason" className="input" value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. Agreed with the CISO at the pilot kick-off" /></div>
      <div className="btn-row"><button className="btn primary" disabled={busy} onClick={save}>{busy ? "Saving…" : `Use ${mode}`}</button></div>
    </div>
  );
}
