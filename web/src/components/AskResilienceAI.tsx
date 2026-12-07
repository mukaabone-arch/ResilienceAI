"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { FormEvent, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { useMe } from "@/lib/me";
import { HelpMarkdown } from "./HelpMarkdown";

/**
 * Ask ResilienceAI: how-to questions answered from the help articles. It knows the person's roles and the page
 * they're on, never test data. Each answer names the articles it came from and can be marked helpful or not.
 */
type Answer = { id: string | null; question: string; answer: string; answered: boolean; sources: { id: string; title: string }[];
  provider: string; note: string; helpful?: boolean };

const SUGGEST: { roles: string[]; questions: string[] }[] = [
  { roles: ["EnterpriseProgrammeAdministrator", "CISO", "ModelRiskCommittee"],
    questions: ["How do I give someone access?", "How do I switch to manual mode?", "How often must critical services be tested?"] },
  { roles: ["TestManager", "DRProgrammeManager"],
    questions: ["How do I import my checklist?", "Who can approve the go decision?", "How do I close a test?"] },
  { roles: ["TechnicalStakeholder", "TeamLead", "ExternalVendor", "BusinessOwner"],
    questions: ["How do I report a blocker?", "How do I add evidence?", "Ansible is down, how do I finish my step?"] },
];
const DEFAULT = ["What's in the offline pack?", "What does Mobilising mean?", "Who can do what?"];

export function suggestionsFor(roles: string[] = []) {
  return SUGGEST.find((s) => s.roles.some((r) => roles.includes(r)))?.questions ?? DEFAULT;
}

export function AskBox({ autoFocus = false, compact = false }: { autoFocus?: boolean; compact?: boolean }) {
  const { data: me } = useMe();
  const path = usePathname();
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [thread, setThread] = useState<Answer[]>([]);
  const input = useRef<HTMLInputElement>(null);
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => { if (autoFocus) input.current?.focus(); }, [autoFocus]);
  useEffect(() => { end.current?.scrollIntoView({ block: "nearest" }); }, [thread.length, busy]);

  async function ask(question: string, e?: FormEvent) {
    e?.preventDefault();
    const text = question.trim();
    if (text.length < 3 || busy) return;
    setBusy(true); setErr(null);
    try {
      const a = await api<Answer>("POST", "/help/ask", { question: text, page: path });
      setThread((t) => [...t, a].slice(-6));
      setQ("");
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Couldn't get an answer. Try again.");
    } finally {
      setBusy(false);
      input.current?.focus();
    }
  }

  async function rate(i: number, helpful: boolean) {
    const a = thread[i];
    if (!a.id) return;
    setThread((t) => t.map((x, j) => (j === i ? { ...x, helpful } : x)));
    try { await api("PUT", `/help/questions/${a.id}/feedback`, { helpful }); } catch { /* feedback is best effort */ }
  }

  return (
    <div className={compact ? "ask compact" : "ask"}>
      {thread.length === 0 && !busy && (
        <div className="ask-start">
          <p className="small muted">Ask how to do something in ResilienceAI. Answers come from the help articles and take your role into account.</p>
          <div className="ask-suggest" aria-label="Example questions">
            {suggestionsFor(me?.roles).map((s) => <button key={s} type="button" className="chip" onClick={() => ask(s)}>{s}</button>)}
          </div>
        </div>
      )}
      <div className="ask-thread" aria-live="polite">
        {thread.map((a, i) => (
          <article key={i} className="ask-turn">
            <p className="ask-q">{a.question}</p>
            <div className={a.answered ? "ask-a" : "ask-a miss"}>
              <HelpMarkdown text={a.answer} />
              {a.sources.length > 0 && (
                <p className="ask-src xs">{a.answered ? "From" : "Try"}:{" "}
                  {a.sources.map((s, j) => <span key={s.id}>{j > 0 && ", "}<Link href={`/help/${s.id}`}>{s.title}</Link></span>)}</p>)}
              <div className="ask-foot">
                <span className="xs muted">{a.answered ? a.note : ""}</span>
                {a.id && a.helpful === undefined && (
                  <span className="btn-row">
                    <button type="button" className="btn quiet" onClick={() => rate(i, true)}>Helpful</button>
                    <button type="button" className="btn quiet" onClick={() => rate(i, false)}>Not helpful</button>
                  </span>)}
                {a.helpful !== undefined && <span className="xs muted">{a.helpful ? "Thanks." : "Thanks. This helps us improve the articles."}</span>}
              </div>
            </div>
          </article>
        ))}
        {busy && <p className="ask-wait small muted">Looking through the help…</p>}
        <div ref={end} />
      </div>
      {err && <p className="small overdue" role="alert">{err}</p>}
      <form className="ask-form" onSubmit={(e) => ask(q, e)}>
        <label htmlFor={compact ? "ask-q-drawer" : "ask-q"} className="sr-only">Your question</label>
        <input ref={input} id={compact ? "ask-q-drawer" : "ask-q"} className="input" maxLength={500} value={q}
          onChange={(e) => setQ(e.target.value)} placeholder={thread.length ? "Ask another question" : "For example: how do I import my checklist?"} />
        <button className="btn primary" disabled={busy || q.trim().length < 3}>Ask</button>
      </form>
    </div>
  );
}

export function AskDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="ask-drawer-backdrop" onClick={onClose}>
      <aside className="ask-drawer" role="dialog" aria-modal="true" aria-labelledby="ask-title" onClick={(e) => e.stopPropagation()}>
        <header>
          <h2 id="ask-title">Ask ResilienceAI</h2>
          <div className="btn-row">
            <Link href="/help" className="btn quiet" onClick={onClose}>All help articles</Link>
            <button type="button" className="btn quiet" onClick={onClose} aria-label="Close">Close</button>
          </div>
        </header>
        <AskBox autoFocus compact />
      </aside>
    </div>
  );
}
