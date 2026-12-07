"use client";

import Link from "next/link";
import { useMemo, useState } from "react";
import { useApi } from "@/lib/api";
import { fmtDateTime } from "@/lib/format";
import { hasRole, useMe } from "@/lib/me";
import { AskBox } from "@/components/AskResilienceAI";
import { ErrorNotice, Loading, Panel } from "@/components/ui";

/** The help centre: Ask ResilienceAI, then every article by section, with the ones for your role first. */
export default function Help() {
  const { data: me } = useMe();
  const { data, error } = useApi<any>("/help/articles");
  const [filter, setFilter] = useState("");
  const [mine, setMine] = useState(true);
  const insights = hasRole(me, "EnterpriseProgrammeAdministrator", "DRProgrammeManager");
  const groups = useMemo(() => {
    if (!data) return [];
    const f = filter.trim().toLowerCase();
    return data.sections.map((s: string) => ({
      section: s,
      items: data.articles.filter((a: any) => a.section === s && (!mine || a.for_you)
        && (!f || `${a.title} ${a.summary}`.toLowerCase().includes(f))),
    })).filter((g: any) => g.items.length);
  }, [data, filter, mine]);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Help</h1>
          <p>Ask a question, or browse step-by-step articles for every part of a test.</p>
        </div>
      </div>
      <div className="grid-2">
        <div className="stack">
          <Panel title="Ask ResilienceAI">
            <AskBox />
          </Panel>
          {insights && <UnansweredPanel />}
        </div>
        <Panel title="Articles" meta={data ? `${data.articles.length} in all` : ""}>
          {error && <ErrorNotice error={error} />}
          {!data ? <Loading /> : (
            <>
              <div className="help-filter">
                <label htmlFor="help-filter" className="sr-only">Filter articles</label>
                <input id="help-filter" className="input" placeholder="Filter by title" value={filter} onChange={(e) => setFilter(e.target.value)} />
                <label className="xs help-mine"><input type="checkbox" checked={mine} onChange={(e) => setMine(e.target.checked)} /> Only for my role</label>
              </div>
              {!groups.length && <p className="small muted">No articles match. Clear the filter or untick “Only for my role”.</p>}
              {groups.map((g: any) => (
                <section key={g.section} className="help-group">
                  <h3>{g.section}</h3>
                  <ul>
                    {g.items.map((a: any) => (
                      <li key={a.id}><Link href={`/help/${a.id}`}>{a.title}</Link><span className="xs muted">{a.summary}</span></li>
                    ))}
                  </ul>
                </section>
              ))}
            </>
          )}
        </Panel>
      </div>
    </>
  );
}

function UnansweredPanel() {
  const { data } = useApi<any>("/help/questions?limit=15");
  if (!data) return null;
  const t = data.totals;
  return (
    <Panel title="Questions the help didn't answer" meta={`${t.asked} asked, ${t.unanswered} unanswered, ${t.not_helpful} not helpful`}>
      {!data.needs_attention.length ? <p className="small muted">Nothing yet. Questions with no answer, or marked not helpful, appear here so the articles can be improved.</p> : (
        <ul className="help-unanswered">
          {data.needs_attention.map((q: any) => (
            <li key={q.id}><span>{q.question}</span>
              <span className="xs muted">{q.answered ? "Not helpful" : "No answer"}, {fmtDateTime(q.created_at)}{q.page ? `, on ${q.page}` : ""}</span></li>
          ))}
        </ul>
      )}
    </Panel>
  );
}
