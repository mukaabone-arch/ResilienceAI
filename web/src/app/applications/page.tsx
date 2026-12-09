"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { api, useApi } from "@/lib/api";
import { ErrorNotice, Loading, Panel, useAction, useDialog } from "@/components/ui";

/** Applications and who is accountable for each: test manager, business owner and technical lead. */
type Person = { id: string; name: string; email?: string; left: boolean } | null;
type App = { id: string; code: string; name: string; criticality: string; test_manager: Person; business_owner: Person;
  technical_lead: Person; test_manager_user_id: string | null; business_owner_user_id: string | null;
  technical_lead_user_id: string | null; needs_attention: boolean };
const FILTERS = [
  { key: "all", label: "All" },
  { key: "no_test_manager", label: "No test manager" },
  { key: "no_business_owner", label: "No business owner" },
  { key: "needs_attention", label: "Someone has left" },
] as const;
type FilterKey = (typeof FILTERS)[number]["key"];
const MANAGERS = ["TestManager", "DRProgrammeManager"];

function Who({ p }: { p: Person }) {
  if (!p) return <span className="muted">Not named</span>;
  return <>{p.name}{p.left && <strong className="overdue"> (left)</strong>}</>;
}

export default function Applications() {
  const { data, error, reload } = useApi<{ applications: App[]; can_edit: boolean; counts: Record<string, number> }>("/applications");
  const { data: users } = useApi<any[]>("/users");
  const [filter, setFilter] = useState<FilterKey>("all");
  const [q, setQ] = useState("");
  const { run, feedback } = useAction(reload);
  const { ask, node } = useDialog();

  const rows = useMemo(() => (data?.applications ?? []).filter((a) => {
    if (filter === "no_test_manager" && a.test_manager) return false;
    if (filter === "no_business_owner" && a.business_owner) return false;
    if (filter === "needs_attention" && !a.needs_attention) return false;
    const s = q.trim().toLowerCase();
    return !s || a.code.toLowerCase().includes(s) || a.name.toLowerCase().includes(s);
  }), [data, filter, q]);

  if (error) return <ErrorNotice error={error} />;
  if (!data || !users) return <Loading what="Loading applications" />;

  const internal = users.filter((u) => !u.is_external && !u.is_agent);
  const pick = (list: any[], none: string) => [{ value: "", label: none }, ...list.map((u) => ({ value: u.id, label: u.display_name }))];

  async function edit(a?: App) {
    const v = await ask({
      title: a ? `${a.code} ${a.name}` : "Add an application",
      description: "New tests for this application use its test manager, unless one is chosen, and invite its business owner and technical lead.",
      confirm: a ? "Save" : "Add application",
      fields: [
        ...(a ? [] : [{ name: "code", label: "Code", required: true, hint: "Short and unique, for example CBS" }]),
        { name: "name", label: "Name", required: true, initial: a?.name ?? "" },
        { name: "criticality", label: "Criticality", kind: "select" as const, initial: a?.criticality ?? "Medium",
          options: ["Critical", "High", "Medium", "Low"].map((c) => ({ value: c, label: c })) },
        { name: "tm", label: "Test manager", kind: "select" as const, initial: a?.test_manager_user_id ?? "",
          options: pick(internal.filter((u) => u.roles?.some((r: string) => MANAGERS.includes(r))), "Nobody named"),
          hint: "Test managers and DR programme managers" },
        { name: "bo", label: "Business owner", kind: "select" as const, initial: a?.business_owner_user_id ?? "",
          options: pick(internal, "Nobody named") },
        { name: "tl", label: "Technical lead", kind: "select" as const, initial: a?.technical_lead_user_id ?? "",
          options: pick((users ?? []).filter((u) => !u.is_agent), "Nobody named") },
      ],
    });
    if (!v) return;
    const body = { name: v.name, criticality: v.criticality, test_manager_user_id: v.tm || null,
      business_owner_user_id: v.bo || null, technical_lead_user_id: v.tl || null };
    if (a) run(() => api("PATCH", `/applications/${a.id}`, body), `${a.code} saved`);
    else run(() => api("POST", "/applications", { ...body, code: v.code }), `${v.code} added`);
  }

  const c = data.counts;
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Applications</h1>
          <p>Who is accountable for each application. New tests take the application&apos;s test manager and invite its business owner and
            technical lead. To load many at once, use <Link href="/tests/import">Import from Excel</Link>.</p>
        </div>
        {data.can_edit && <button className="btn primary" onClick={() => edit()}>Add application</button>}
      </div>
      {feedback}
      {c.needs_attention > 0 && (
        <div className="notice error" role="alert">
          {c.needs_attention} application{c.needs_attention === 1 ? " names" : "s name"} someone who has left. Choose a replacement here, or hand
          over everything they held on <Link href="/people">People</Link>.
        </div>
      )}
      <div className="btn-row" style={{ justifyContent: "space-between", marginBottom: 12 }}>
        <div className="seg" role="group" aria-label="Show">
          {FILTERS.map((f) => (
            <button key={f.key} type="button" aria-pressed={filter === f.key} onClick={() => setFilter(f.key)}>
              {f.label}{f.key !== "all" && ` (${c[f.key] ?? 0})`}
            </button>
          ))}
        </div>
        <input className="input" style={{ maxWidth: 260 }} placeholder="Search code or name" aria-label="Search applications"
          value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <Panel title="Applications" meta={`${rows.length} of ${c.total}`} flush>
        {!rows.length ? <p className="panel-empty">{c.total ? "No applications match." : "No applications yet."}</p> : (
          <div className="table-scroll"><table className="table">
            <thead><tr><th>Application</th><th>Criticality</th><th>Test manager</th><th>Business owner</th><th>Technical lead</th>
              {data.can_edit && <th><span className="sr-only">Actions</span></th>}</tr></thead>
            <tbody>{rows.map((a) => (
              <tr key={a.id}>
                <td><span className="xs muted">{a.code} </span>{a.name}</td>
                <td className="small">{a.criticality}</td>
                <td className="small"><Who p={a.test_manager} /></td>
                <td className="small"><Who p={a.business_owner} /></td>
                <td className="small"><Who p={a.technical_lead} /></td>
                {data.can_edit && <td><button className="btn quiet" onClick={() => edit(a)}>Edit</button></td>}
              </tr>
            ))}</tbody>
          </table></div>
        )}
      </Panel>
      {node}
    </>
  );
}
