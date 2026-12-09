"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate } from "@/lib/format";
import { ErrorNotice, Loading, Panel, useAction, useDialog } from "@/components/ui";

/**
 * People: hand over what someone holds (leaving, moving role, long leave) and mark leavers.
 * DR programme managers and administrators only.
 */
type Item = { kind: string; id: string; label: string; title: string; event_id: string | null; event_code: string | null;
  detail: string | null };
type Holdings = { person: { id: string; display_name: string; email: string; department: string; roles: string[];
  is_external: boolean; left: boolean; left_at: string | null; left_reason: string | null }; items: Item[]; count: number };

const MANAGERS = ["TestManager", "DRProgrammeManager"];
const NEEDS_MANAGER = new Set(["test_manager", "application_test_manager"]);
const INTERNAL_ONLY = new Set(["test_manager", "test_owner", "reviewer", "application_test_manager",
  "application_business_owner", "team_lead", "programme_owner", "agent"]);

export default function People() {
  const [q, setQ] = useState("");
  const [showLeft, setShowLeft] = useState(false);
  const { data: list, error, reload: reloadList } = useApi<any[]>("/people");
  const { data: attention, reload: reloadAttention } = useApi<any>("/people/attention");
  const { data: users } = useApi<any[]>("/users");
  const [chosen, setChosen] = useState<string | null>(null);
  const { data: h, reload: reloadHoldings } = useApi<Holdings>(chosen ? `/people/${chosen}/holdings` : null);
  const reloadAll = () => { reloadList(); reloadAttention(); reloadHoldings(); };
  const { run, busy, feedback } = useAction(reloadAll);
  const { ask, node } = useDialog();
  const [everyone, setEveryone] = useState("");
  const [to, setTo] = useState<Record<string, string>>({});
  const [reason, setReason] = useState("");

  useEffect(() => { setTo({}); setEveryone(""); setReason(h?.person.left_reason ?? ""); }, [h]);

  const people = useMemo(() => (list ?? []).filter((p) => {
    if (!showLeft && p.left && !p.holds) return false;
    const s = q.trim().toLowerCase();
    return !s || p.display_name.toLowerCase().includes(s) || (p.email ?? "").toLowerCase().includes(s);
  }), [list, q, showLeft]);

  if (error) return <ErrorNotice error={error} />;
  if (!list || !users) return <Loading what="Loading people" />;

  const candidates = (kind: string) => users.filter((u) => u.id !== chosen && !u.is_agent
    && (!INTERNAL_ONLY.has(kind) || !u.is_external)
    && (!NEEDS_MANAGER.has(kind) || u.roles?.some((r: string) => MANAGERS.includes(r))));
  const target = (it: Item) => to[`${it.kind}:${it.id}`] ?? (candidates(it.kind).some((u) => u.id === everyone) ? everyone : "");
  const planned = (h?.items ?? []).filter((it) => target(it));

  async function handOver() {
    if (!h) return;
    const v = await ask({ title: `Hand over ${planned.length} of ${h.count} responsibilities`,
      description: `Each new person is told what they've taken on. Closed tests and finished work keep ${h.person.display_name}'s name.`,
      confirm: "Hand over" });
    if (!v) return;
    run(() => api("POST", `/people/${h.person.id}/handover`, {
      reason, assignments: planned.map((it) => ({ kind: it.kind, id: it.id, to: target(it) })) }),
      (r: any) => `${r.moved} handed over.` + (r.still_held ? ` ${r.still_held} still held by ${h.person.display_name}.` : ""));
  }

  async function markLeft() {
    if (!h) return;
    const v = await ask({ title: `Mark ${h.person.display_name} as left`, danger: true, confirm: "Mark as left",
      description: (h.count ? `They still hold ${h.count} responsibilit${h.count === 1 ? "y" : "ies"}; hand them over too. ` : "")
        + "They can no longer sign in or be assigned. Their history stays as it is. Also remove their access in Entra.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true, initial: reason || "Left the bank" }] });
    if (v) run(() => api("POST", `/people/${h.person.id}/left`, { reason: v.reason }), `${h.person.display_name} marked as left`);
  }

  async function reinstate() {
    if (!h) return;
    const v = await ask({ title: `Reinstate ${h.person.display_name}`, confirm: "Reinstate",
      description: "Only for someone marked as left by mistake. They can sign in and be assigned again; nothing handed over comes back.",
      fields: [{ name: "reason", label: "Reason", kind: "textarea", required: true }] });
    if (v) run(() => api("POST", `/people/${h.person.id}/reinstate`, { reason: v.reason }), `${h.person.display_name} reinstated`);
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>People</h1>
          <p>Hand over someone&apos;s responsibilities when they leave, move role or go on long leave, and mark leavers so they can&apos;t
            sign in or be assigned. Their access itself is removed in Entra by your identity team.</p>
        </div>
      </div>
      {feedback}
      {attention?.count > 0 && (
        <div className="notice error" role="alert">
          {attention.tests.length > 0 && <>{attention.tests.length} open test{attention.tests.length === 1 ? " has" : "s have"} a test manager or owner who has left. </>}
          {attention.applications.length > 0 && <>{attention.applications.length} application{attention.applications.length === 1 ? " names" : "s name"} someone who has left. </>}
          Choose the person below and hand over what they held.
        </div>
      )}
      <div className="grid-people">
        <Panel title="Everyone" meta={`${people.length} people`} flush
          action={<label className="small"><input type="checkbox" checked={showLeft} onChange={(e) => setShowLeft(e.target.checked)} /> Show leavers</label>}>
          <div style={{ padding: "10px 16px" }}>
            <input className="input" placeholder="Search name or email" aria-label="Search people" value={q} onChange={(e) => setQ(e.target.value)} />
          </div>
          <ul className="rows people-list">{people.map((p) => (
            <li key={p.id}>
              <button type="button" className="people-row" aria-pressed={chosen === p.id} onClick={() => setChosen(p.id)}>
                <span className="grow"><strong>{p.display_name}</strong>{p.left && <span className="overdue small"> Left</span>}
                  <span className="sub">{p.department || (p.is_external ? "External" : "")}</span></span>
                <span className={`small ${p.holds ? "" : "muted"}`}>{p.holds ? `${p.holds} held` : "Nothing held"}</span>
              </button>
            </li>
          ))}</ul>
        </Panel>

        {!chosen ? (
          <Panel title="Hand over"><p className="panel-empty">Choose a person to see everything they still hold.</p></Panel>
        ) : !h ? <Loading what="Loading" /> : (
          <Panel title={h.person.display_name}
            meta={h.person.left ? `Left${h.person.left_at ? ` ${fmtDate(h.person.left_at)}` : ""}${h.person.left_reason ? `: ${h.person.left_reason}` : ""}`
              : [h.person.department, h.person.email].filter(Boolean).join(", ")}
            action={h.person.left
              ? <button className="btn" onClick={reinstate} disabled={busy}>Reinstate</button>
              : <button className="btn danger" onClick={markLeft} disabled={busy}>Mark as left</button>}>
            {h.count === 0 ? (
              <p className="panel-empty">{h.person.display_name} holds nothing open. Closed tests and finished work keep their name.</p>
            ) : (
              <>
                <div className="pi-form" style={{ gridTemplateColumns: "minmax(220px, 1fr) minmax(260px, 1.4fr)" }}>
                  <div className="field">
                    <label htmlFor="ho-all">Give everything to</label>
                    <select id="ho-all" className="select" value={everyone} onChange={(e) => { setEveryone(e.target.value); setTo({}); }}>
                      <option value="">Choose per item</option>
                      {candidates("participant").map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}
                    </select>
                  </div>
                  <div className="field">
                    <label htmlFor="ho-reason">Reason</label>
                    <input id="ho-reason" className="input" value={reason} placeholder="For example: Left the bank on 30 November"
                      onChange={(e) => setReason(e.target.value)} />
                  </div>
                </div>
                <p className="hint" style={{ marginTop: 8 }}>Test manager roles go only to test managers or DR programme managers; a row left on
                  &quot;Keep with&quot; stays where it is.</p>
                <div className="ci-table" style={{ marginTop: 12, maxHeight: "52vh" }}>
                  <table className="table">
                    <thead><tr><th>Responsibility</th><th>Test</th><th>Give to</th></tr></thead>
                    <tbody>{h.items.map((it) => {
                      const k = `${it.kind}:${it.id}`;
                      return (
                        <tr key={k}>
                          <td>{it.label}<div className="sub">{it.title}{it.detail ? `, ${it.detail}` : ""}</div></td>
                          <td className="small">{it.event_id ? <Link href={`/tests/${it.event_id}`}>{it.event_code}</Link> : <span className="muted">-</span>}</td>
                          <td>
                            <select className="select" aria-label={`Give ${it.label} ${it.title} to`} value={target(it)}
                              onChange={(e) => setTo({ ...to, [k]: e.target.value })}>
                              <option value="">Keep with {h.person.display_name.split(" ")[0]}</option>
                              {candidates(it.kind).map((u) => <option key={u.id} value={u.id}>{u.display_name}</option>)}
                            </select>
                          </td>
                        </tr>
                      );
                    })}</tbody>
                  </table>
                </div>
                <div className="btn-row" style={{ justifyContent: "flex-end", marginTop: 14 }}>
                  <button className="btn primary" onClick={handOver} disabled={busy || !planned.length || !reason.trim()}>
                    {planned.length ? `Hand over ${planned.length} of ${h.count}` : "Choose who takes each item"}
                  </button>
                </div>
              </>
            )}
          </Panel>
        )}
      </div>
      {node}
    </>
  );
}
