"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useApi } from "@/lib/api";
import { HelpMarkdown } from "@/components/HelpMarkdown";
import { ErrorNotice, Loading, Panel } from "@/components/ui";

/** One help article, with who it's for and where to go next. */
export default function HelpArticle() {
  const { id } = useParams<{ id: string }>();
  const { data: a, error } = useApi<any>(`/help/articles/${id}`);
  if (error) return <><p className="small"><Link href="/help">Help</Link></p><ErrorNotice error={error} /></>;
  if (!a) return <Loading />;
  return (
    <>
      <p className="small crumbs"><Link href="/help">Help</Link> / {a.section}</p>
      <div className="page-head">
        <div>
          <h1>{a.title}</h1>
          <p>{a.summary}</p>
        </div>
        {a.page && a.page !== "/help" && <Link className="btn" href={a.page}>Go to this page</Link>}
      </div>
      <div className="grid-2">
        <Panel title={a.role_names.length ? `For: ${a.role_names.join(", ")}` : "For everyone"}>
          {!a.for_you && <p className="small help-tip">Your role may not be able to do all of this. The people listed above usually do.</p>}
          <HelpMarkdown text={a.body} className="help-md article" />
        </Panel>
        <div className="stack">
          {a.related.length > 0 && (
            <Panel title="Related">
              <ul className="help-links">{a.related.map((r: any) => <li key={r.id}><Link href={`/help/${r.id}`}>{r.title}</Link></li>)}</ul>
            </Panel>
          )}
          {a.in_this_section.length > 0 && (
            <Panel title={`More in ${a.section}`}>
              <ul className="help-links">{a.in_this_section.map((r: any) => <li key={r.id}><Link href={`/help/${r.id}`}>{r.title}</Link></li>)}</ul>
            </Panel>
          )}
          <p className="small muted">Still stuck? Use <strong>Ask ResilienceAI</strong> in the menu.</p>
        </div>
      </div>
    </>
  );
}
