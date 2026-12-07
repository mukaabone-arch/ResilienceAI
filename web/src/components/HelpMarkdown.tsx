import Link from "next/link";
import { Fragment, ReactNode } from "react";

/**
 * Renders the small Markdown subset the help articles and Ask ResilienceAI answers use:
 * ## and ### headings, numbered and bulleted lists (sub-points indented four spaces), > tips, paragraphs,
 * **bold**, `code` and [links](/path). Anything else shows as plain text, never as HTML.
 */
function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /\*\*([^*]+)\*\*|`([^`]+)`|\[([^\]]+)\]\(([^)\s]+)\)/g;
  let last = 0, m: RegExpExecArray | null, i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const k = `${key}-${i++}`;
    if (m[1]) out.push(<strong key={k}>{m[1]}</strong>);
    else if (m[2]) out.push(<code key={k}>{m[2]}</code>);
    else if (m[4].startsWith("/")) out.push(<Link key={k} href={m[4]}>{m[3]}</Link>);
    else out.push(m[3]);                                   // outside links are shown as text only
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

type Item = { text: string; sub: string[] };

export function HelpMarkdown({ text, className = "help-md" }: { text: string; className?: string }) {
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: Item[] } | null = null;
  let para: string[] = [];
  const flushPara = (k: number) => {
    if (para.length) blocks.push(<p key={`p${k}`}>{inline(para.join(" "), `p${k}`)}</p>);
    para = [];
  };
  const flushList = (k: number) => {
    if (!list) return;
    const L = list.ordered ? "ol" : "ul";
    blocks.push(<L key={`l${k}`}>{list.items.map((it, j) => (
      <li key={j}>{inline(it.text, `l${k}-${j}`)}
        {it.sub.length > 0 && <ul>{it.sub.map((s, n) => <li key={n}>{inline(s, `l${k}-${j}-${n}`)}</li>)}</ul>}</li>))}</L>);
    list = null;
  };
  text.split("\n").forEach((line, k) => {
    const sub = line.match(/^ {2,}[-*] (.*)/);
    const ol = line.match(/^\d+\. (.*)/);
    const ul = line.match(/^[-*] (.*)/);
    if (sub && list && list.items.length) { list.items[list.items.length - 1].sub.push(sub[1]); return; }
    if (ol || ul) {
      flushPara(k);
      const ordered = !!ol;
      if (!list || list.ordered !== ordered) { flushList(k); list = { ordered, items: [] }; }
      list.items.push({ text: (ol ?? ul)![1], sub: [] });
      return;
    }
    flushList(k);
    if (line.startsWith("### ")) { flushPara(k); blocks.push(<h4 key={k}>{inline(line.slice(4), `h${k}`)}</h4>); }
    else if (line.startsWith("## ")) { flushPara(k); blocks.push(<h3 key={k}>{inline(line.slice(3), `h${k}`)}</h3>); }
    else if (line.startsWith("> ")) { flushPara(k); blocks.push(<p key={k} className="help-tip">{inline(line.slice(2), `t${k}`)}</p>); }
    else if (!line.trim()) flushPara(k);
    else para.push(line.trim());
  });
  flushPara(-1);
  flushList(-1);
  return <div className={className}>{blocks.map((b, i) => <Fragment key={i}>{b}</Fragment>)}</div>;
}
