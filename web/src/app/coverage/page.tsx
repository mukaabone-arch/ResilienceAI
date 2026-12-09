"use client";

import Link from "next/link";
import { useState } from "react";
import { api, useApi } from "@/lib/api";
import { fmtDate, fmtDateTime } from "@/lib/format";
import { ErrorNotice, Loading, Panel, useAction, useDialog } from "@/components/ui";

/** Testing coverage: is every business service tested as often as the bank's policy requires? */
const STATUSES = ["Overdue", "Never tested", "Due soon", "Planned", "Covered", "No policy"] as const;
const TONE: Record<string, string> = { Overdue: "bad", "Never tested": "bad", "Due soon": "warn", Planned: "ok", Covered: "good", "No policy": "idle" };
const EXPLAIN: Record<string, string> = {
  Overdue: "Past due, and no test planned in time",
  "Never tested": "No passing test yet, and none planned",
  "Due soon": "Due within the warning window, nothing planned in time",
  Planned: "A test is planned on or before the due date",
  Covered: "Passed recently enough",
  "No policy": "No testing frequency set for this criticality",
};

function due(r: any) {
  if (r.due_at == null) return <span className="muted">-</span>;
  if (r.never_passed) return <>Due now<div className="sub">no passing test yet</div></>;
  const d = r.days_to_due;
  return <>{fmtDate(r.due_at)}<div className="sub">{r.never_passed ? "no pass yet" : d < 0 ? `${-d} days overdue` : d === 0 ? "today" : `in ${d} days`}</div></>;
}

export default function Coverage() {
  const { data, error, reload } = useApi<any>("/coverage");
  const [filter, setFilter] = useState<string | null>(null);
  const { run, feedback } = useAction(reload);
  const { ask, node } = useDialog();
  if (error) return <ErrorNotice error={error} />;
  if (!data) return <Loading what="Working out coverage" />;
  const rows = data.services.filter((r: any) => !filter || r.status === filter);
  const pol: Record<string, any> = Object.fromEntries(data.policies.map((p: any) => [p.criticality, p]));

  async function editPolicy() {
    const v = await ask({ title: "Testing frequency", confirm: "Save policy",
      description: "How often a business service of each criticality must pass a test (Successful or Partial). Leave a criticality empty to have no rule for it. A failed or aborted test doesn't count.",
      fields: [
        ...data.criticalities.map((c: string) => ({ name: c, label: `${c}: every … months`, initial: pol[c]?.frequency_months?.toString() ?? "",
          hint: c === "Critical" ? "1 to 60, for example 6 or 12" : undefined })),
        { name: "soon", label: "Warn this many days before a service is due", initial: (data.policies[0]?.due_soon_days ?? 60).toString(), required: true },
      ] });
    if (!v) return;
    const bad = [...data.criticalities, "soon"].find((k: string) => (v as any)[k] && !/^\d+$/.test((v as any)[k]));
    if (bad) return run(async () => { throw new Error("Use whole numbers"); }, "");
    run(() => api("PUT", "/coverage/policies", { items: data.criticalities.map((c: string) => ({
      criticality: c, frequency_months: (v as any)[c] ? Number((v as any)[c]) : null, due_soon_days: Number(v.soon) })) }), "Testing frequency saved");
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Testing coverage</h1>
          <p>Whether every business service is tested as often as your policy requires. Worked out from closed tests and the calendar, as of {fmtDateTime(data.as_of)}.</p>
        </div>
        {data.can_edit_policy && <button className="btn" onClick={editPolicy}>{data.policy_set ? "Edit testing frequency" : "Set testing frequency"}</button>}
      </div>
      {feedback}
      {!data.policy_set && (
        <div className="setup-banner" role="status"><span><strong>No testing frequency set yet.</strong> Say how often each criticality must pass a test,
          and every service is checked against it.{!data.can_edit_policy && " An administrator or programme manager sets it."}</span>
          {data.can_edit_policy && <button className="btn primary" onClick={editPolicy}>Set testing frequency</button>}</div>
      )}
      <div className="cov-tiles" role="group" aria-label="Filter by status">
        {STATUSES.map((s) => (
          <button key={s} type="button" className={`cov-tile ${TONE[s]} ${data.counts[s] ? "" : "zero"}`} aria-pressed={filter === s}
            onClick={() => setFilter(filter === s ? null : s)} title={EXPLAIN[s]}>
            <strong>{data.counts[s]}</strong><span>{s}</span>
          </button>
        ))}
      </div>
      <div className="grid-cov">
        <Panel title={filter ? `${filter}: ${EXPLAIN[filter].toLowerCase()}` : "All business services"} meta={`${rows.length} of ${data.total}`} flush
          action={filter ? <button className="btn quiet" onClick={() => setFilter(null)}>Show all</button> : undefined}>
          {!rows.length && <p className="panel-empty">{data.total ? "No services with this status." : "No business services yet."}</p>}
          {rows.length > 0 && <div className="table-scroll"><table className="table">
            <thead><tr><th>Service</th><th>Status</th><th>Due</th><th>Last test</th><th>Next planned</th><th>Open actions</th></tr></thead>
            <tbody>{rows.map((r: any) => (
              <tr key={r.service_id}>
                <td>{r.name}<div className="sub">{r.criticality}{r.frequency_months ? `, every ${r.frequency_months} months` : ""}</div>
                  <div className="sub">{r.test_manager ? <>Test manager {r.test_manager.name}{r.test_manager.left && <strong className="overdue"> (left)</strong>}</>
                    : "No test manager named"}</div></td>
                <td><span className={`cov-status ${TONE[r.status]}`}>{r.status}</span></td>
                <td className="small">{due(r)}</td>
                <td className="small">{r.last_test ? <>
                  <Link href={`/tests/${r.last_test.id}`}>{r.last_test.code}</Link> {r.last_test.outcome}
                  <div className="sub">{fmtDate(r.last_test.date)}{r.targets && ` · RTO ${r.targets.RTO ?? "-"}, RPO ${r.targets.RPO ?? "-"}`}</div>
                  {r.last_pass && r.last_pass.id !== r.last_test.id && <div className="sub">Last pass {r.last_pass.code}, {fmtDate(r.last_pass.date)}</div>}
                </> : <span className="muted">Never tested</span>}</td>
                <td className="small">{r.next_test ? <><Link href={`/tests/${r.next_test.id}`}>{r.next_test.code}</Link>
                  <div className="sub">{fmtDate(r.next_test.date)}, {r.next_test.status}</div></> : <span className="muted">None</span>}</td>
                <td className="small">{r.open_actions ? <strong className="overdue">{r.open_actions}</strong> : <span className="muted">0</span>}</td>
              </tr>
            ))}</tbody>
          </table></div>}
        </Panel>
        <Panel title="Testing frequency" meta={data.policy_set ? "Your policy" : "Not set"}>
          {data.criticalities.map((c: string) => (
            <div key={c} className="cov-pol"><span>{c}</span><strong>{pol[c] ? `every ${pol[c].frequency_months} months` : "no rule"}</strong></div>
          ))}
          <p className="xs muted" style={{ marginTop: 10 }}>Only Successful or Partial tests count. Warning {data.policies[0]?.due_soon_days ?? 60} days before due.
            {data.policies[0] && ` Last changed by ${data.policies[0].updated_by_name}, ${fmtDate(data.policies[0].updated_at)}.`}</p>
        </Panel>
      </div>
      {node}
    </>
  );
}
