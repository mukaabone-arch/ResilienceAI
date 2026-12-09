"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { ReactNode, useEffect, useState } from "react";
import type { AccountInfo } from "@azure/msal-browser";
import { api, ApiError, useApi } from "@/lib/api";
import { BreakGlass, endBreakGlass, getBreakGlass, getDemoToken, initEntra, loadAuthConfig, setDemoToken, signInWithMicrosoft, signOut } from "@/lib/auth";
import { BreakGlassBanner, BreakGlassPage } from "./BreakGlass";
import { AskDrawer } from "./AskResilienceAI";
import { fmtDateTime, roleName } from "@/lib/format";
import { MeContext } from "@/lib/me";
import { getSession, Session, setSession } from "@/lib/session";

export function BrandMark({ className = "brand-mark" }: { className?: string }) {
  // ResilienceAI mark: a ring with three linked points (green, violet, amber) on a dark tile.
  return (
    <svg className={className} viewBox="0 0 40 40" aria-hidden="true">
      <rect x="1" y="1" width="38" height="38" rx="10" fill="#0b0a1a" stroke="#4b4494" strokeWidth="1.5" />
      <circle cx="20" cy="20" r="12.5" fill="none" stroke="#a39af0" strokeWidth="2" />
      <line x1="14.6" y1="25.4" x2="25.4" y2="14.6" stroke="#7a74c8" strokeWidth="1.6" strokeLinecap="round" />
      <circle cx="14.6" cy="25.4" r="2.7" fill="#7cc7a8" />
      <circle cx="20" cy="20" r="3.5" fill="#7b75e6" />
      <circle cx="25.4" cy="14.6" r="2.7" fill="#e0ae7a" />
    </svg>
  );
}

/* Line icons for the sections, 24-unit grid, drawn in the current text colour. */
const ICONS: Record<string, ReactNode> = {
  "/workspace": <><path d="M9 6h11M9 12h11M9 18h11" /><path d="m3.5 6 1.5 1.5L7.5 5M3.5 12l1.5 1.5L7.5 11M3.5 18l1.5 1.5L7.5 17" /></>,
  "/tests": <><path d="M9 3h6M10 3v6.5L4.8 18.2A1.8 1.8 0 0 0 6.3 21h11.4a1.8 1.8 0 0 0 1.5-2.8L14 9.5V3" /><path d="M7.5 15h9" /></>,
  "/calendar": <><rect x="3.5" y="5" width="17" height="15.5" rx="2" /><path d="M3.5 10h17M8 3v4M16 3v4" /></>,
  "/reports": <><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5M9 13h6M9 17h6" /></>,
  "/command": <><path d="M4.5 18a8.5 8.5 0 1 1 15 0" /><path d="m12 13.5 4-4" /><circle cx="12" cy="14" r="1.3" /></>,
  "/coverage": <><path d="M12 3a9 9 0 1 0 9 9h-9z" /><path d="M15 3.5A9 9 0 0 1 20.5 9H15z" /></>,
  "/applications": <><rect x="3.5" y="4" width="7" height="7" rx="1.5" /><rect x="13.5" y="4" width="7" height="7" rx="1.5" /><rect x="3.5" y="14" width="7" height="7" rx="1.5" /><rect x="13.5" y="14" width="7" height="7" rx="1.5" /></>,
  "/people": <><circle cx="9" cy="8" r="3.2" /><path d="M3.5 20a5.5 5.5 0 0 1 11 0" /><path d="M16 5.2a3 3 0 0 1 0 5.6M18 14.5a5.2 5.2 0 0 1 2.5 4.5" /></>,
  "/help": <><circle cx="12" cy="12" r="9" /><path d="M9.6 9.3a2.5 2.5 0 0 1 4.8.9c0 1.7-2.4 2.2-2.4 3.8" /><circle cx="12" cy="17.2" r="0.6" fill="currentColor" /></>,
  "/governance": <><path d="M12 3 4.5 6v5.5c0 4.5 3.2 8.2 7.5 9.5 4.3-1.3 7.5-5 7.5-9.5V6z" /><path d="m9 12 2.2 2.2L15.5 10" /></>,
};

function NavIcon({ href }: { href: string }) {
  return (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {ICONS[href]}
    </svg>
  );
}

const PORTFOLIO_ROLES = ["EnterpriseProgrammeAdministrator", "DRProgrammeManager", "RiskCompliance", "SeniorManagement", "Auditor"];
const COVERAGE_ROLES = ["EnterpriseProgrammeAdministrator", "DRProgrammeManager", "RiskCompliance", "SeniorManagement", "Auditor",
  "CISO", "ModelRiskCommittee", "TestManager"];
const APPLICATION_ROLES = ["EnterpriseProgrammeAdministrator", "DRProgrammeManager", "TestManager", "RiskCompliance", "Auditor"];
const PEOPLE_ROLES = ["EnterpriseProgrammeAdministrator", "DRProgrammeManager"];
const GOVERNANCE_ROLES = ["ModelRiskCommittee", "CISO", "EnterpriseProgrammeAdministrator", "RiskCompliance", "Auditor", "DRProgrammeManager"];

type AuthState =
  | { kind: "loading" }
  | { kind: "unreachable" }
  | { kind: "dev"; session: Session | null; demoGate: boolean; demoToken: string | null }
  | { kind: "sso"; account: AccountInfo | null; error?: string; breakGlass?: boolean };

function friendlySignInError(e: unknown): string {
  const code = (e as { errorCode?: string })?.errorCode ?? "";
  if (code === "user_cancelled") return "Sign-in was cancelled.";
  if (code === "popup_window_error" || code === "interaction_in_progress") return "A sign-in is already in progress. Try again in a moment.";
  const msg = e instanceof Error ? e.message : String(e);
  return `Microsoft sign-in didn't complete. ${msg.split("\n")[0]}`;
}

export function AppFrame({ children }: { children: ReactNode }) {
  const path = usePathname();
  const [auth, setAuth] = useState<AuthState>({ kind: "loading" });
  const [bg, setBg] = useState<BreakGlass | null>(null);
  useEffect(() => {
    const sync = () => setBg(getBreakGlass());
    sync();
    window.addEventListener("resilienceai-breakglass", sync);
    return () => window.removeEventListener("resilienceai-breakglass", sync);
  }, []);
  useEffect(() => {
    let live = true;
    let demoGate = false;
    const syncDev = () => live && setAuth({ kind: "dev", session: getSession(), demoGate, demoToken: getDemoToken() });
    loadAuthConfig()
      .then(async (cfg) => {
        if (cfg.mode === "dev") {
          demoGate = !!cfg.demo_signin;
          syncDev();
          window.addEventListener("resilienceai-session", syncDev);
          return;
        }
        try {
          const account = await initEntra(cfg);
          if (live) setAuth({ kind: "sso", account, breakGlass: cfg.break_glass });
        } catch (e) {
          if (live) setAuth({ kind: "sso", account: null, error: friendlySignInError(e), breakGlass: cfg.break_glass });
        }
      })
      .catch(() => live && setAuth({ kind: "unreachable" }));
    return () => { live = false; window.removeEventListener("resilienceai-session", syncDev); };
  }, []);
  // Emergency access works without Microsoft (and without the rest of the app's sign-in).
  if (path === "/break-glass") return <BreakGlassPage />;
  if (bg?.status === "Active") return <Shell key={"bg" + bg.request_code} breakGlass={bg}>{children}</Shell>;
  if (auth.kind === "loading") return null;
  if (auth.kind === "unreachable") return <SignIn demoToken={null} />;   // shows how to start the API
  if (auth.kind === "sso") {
    return auth.account ? <Shell key={auth.account.homeAccountId} sso>{children}</Shell>
      : <MicrosoftSignIn error={auth.error} breakGlass={auth.breakGlass} />;
  }
  if (auth.demoGate && !auth.demoToken) return <DemoSignIn />;
  if (!auth.session) return <SignIn demoToken={auth.demoGate ? auth.demoToken : null} />;
  return <Shell key={auth.session.subject + auth.session.tenantId}>{children}</Shell>;
}

/** Small-screen helpers that work for every page without per-table markup:
 *  - label each table cell with its column name, so the phone layout can show rows as labelled cards;
 *  - bring the current tab and lifecycle stage into view inside their own horizontal scroll. */
function useSmallScreenHelpers() {
  useEffect(() => {
    const root = document.querySelector("main");
    if (!root) return;
    let frame = 0;
    const apply = () => {
      frame = 0;
      root.querySelectorAll<HTMLTableElement>("table.table").forEach((table) => {
        const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent?.trim() ?? "");
        table.querySelectorAll("tbody tr").forEach((tr) => {
          [...tr.children].forEach((td, i) => {
            const label = (td as HTMLTableCellElement).colSpan > 1 ? "" : heads[i] ?? "";
            if ((td as HTMLElement).dataset.label !== label) (td as HTMLElement).dataset.label = label;
          });
        });
      });
      root.querySelectorAll<HTMLElement>(".tabs [aria-current], .track [aria-current]").forEach((el) => {
        const strip = el.parentElement;
        if (!strip || strip.scrollWidth <= strip.clientWidth || el.dataset.shown === "1") return;
        el.dataset.shown = "1";
        strip.scrollLeft = el.offsetLeft - (strip.clientWidth - el.offsetWidth) / 2;
      });
    };
    const observer = new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(apply); });
    observer.observe(root, { childList: true, subtree: true });
    apply();
    return () => { observer.disconnect(); if (frame) cancelAnimationFrame(frame); };
  }, []);
}

function Shell({ children, sso = false, breakGlass }: { children: ReactNode; sso?: boolean; breakGlass?: BreakGlass }) {
  const path = usePathname();
  const [asking, setAsking] = useState(false);
  useSmallScreenHelpers();
  const { data: me, error } = useApi<any>("/me");
  const { data: ws } = useApi<any>(me ? "/me/workspace" : null);
  const denied = error?.status === 403 || error?.status === 401;
  useEffect(() => {
    if (denied && breakGlass) { endBreakGlass(); return; }   // the session ended or expired
    if (denied && !sso) setSession(null);   // dev: the chosen person no longer exists (e.g. demo data reloaded)
  }, [denied, sso, breakGlass]);
  if (denied && sso && !breakGlass) return <AccessProblem message={error!.message} />;
  const due = ws ? ws.overdue.length + ws.pending_acknowledgements.length : 0;
  const isPortfolio = me?.roles?.some((r: string) => PORTFOLIO_ROLES.includes(r));
  const nav = [
    { href: "/workspace", label: "My work", count: due },
    { href: "/tests", label: "Tests" },
    { href: "/calendar", label: "Calendar" },
    { href: "/reports", label: "Reports" },
    ...(isPortfolio ? [{ href: "/command", label: "Command centre" }] : []),
    ...(me?.roles?.some((r: string) => COVERAGE_ROLES.includes(r)) ? [{ href: "/coverage", label: "Coverage" }] : []),
    ...(me?.roles?.some((r: string) => APPLICATION_ROLES.includes(r)) ? [{ href: "/applications", label: "Applications" }] : []),
    ...(me?.roles?.some((r: string) => PEOPLE_ROLES.includes(r)) ? [{ href: "/people", label: "People" }] : []),
    ...(me?.roles?.some((r: string) => GOVERNANCE_ROLES.includes(r)) ? [{ href: "/governance", label: "Governance" }] : []),
    { href: "/help", label: "Help" },
  ];
  return (
    <div className={breakGlass ? "shell has-bg" : "shell"}>
      {breakGlass && <BreakGlassBanner bg={breakGlass} name={me?.display_name} />}
      <aside className="rail">
        <Link href="/workspace" className="brand">
          <BrandMark />
          <span className="brand-name">ResilienceAI<span className="brand-sub">Test coordination</span></span>
        </Link>
        <nav className="nav" aria-label="Main">
          {nav.map((n) => (
            <Link key={n.href} href={n.href} aria-current={path.startsWith(n.href) && !(n.href === "/tests" && path === "/tests/new") ? "page" : undefined}>
              <NavIcon href={n.href} />
              {n.label}
              {n.count ? <span className="count" aria-label={`${n.count} need attention`}>{n.count}</span> : null}
            </Link>
          ))}
        </nav>
        {me && !me.is_agent && (
          <button type="button" className="ask-open" onClick={() => setAsking(true)} aria-haspopup="dialog">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M20 12a8 8 0 0 1-11.6 7.1L4 20l1-4.2A8 8 0 1 1 20 12z" /><path d="M9.6 10a2.4 2.4 0 0 1 4.7.7c0 1.5-2.3 1.9-2.3 3.3" /></svg>
            Ask ResilienceAI
          </button>
        )}
        <div className="rail-foot">
          {me && (
            <>
              <span className={me.is_external ? "av ext" : "av"} aria-hidden="true">{initials(me.display_name)}</span>
              <div className="who">{me.display_name}</div>
              <div className="role">{me.roles.map(roleName).join(", ")}</div>
            </>
          )}
          {breakGlass
            ? <button type="button" onClick={async () => { await endBreakGlass(); window.location.assign("/"); }}>End session</button>
            : sso
            ? <button type="button" onClick={() => signOut()}>Sign out</button>
            : <button type="button" onClick={() => setSession(null)}>Switch person</button>}
        </div>
      </aside>
      <main className="main">
        {me?.site?.read_only && (
          <div className="site-banner" role="status"><strong>Read-only{me.site.name ? `: ${me.site.name}` : ""}.</strong>{" "}
            You can view tests, plans, contacts and evidence, and download offline packs. Changes are made on the primary site.
            {me.site.database?.data_as_of && <> Data as of {fmtDateTime(me.site.database.data_as_of)}
              {me.site.database.lag_seconds != null && me.site.database.lag_seconds > 60 ? ` (${Math.round(me.site.database.lag_seconds / 60)} minutes behind)` : ""}.</>}
          </div>
        )}
        {me?.setup_needed && !me?.site?.read_only && path !== "/setup" && me.roles?.some((r: string) => ["EnterpriseProgrammeAdministrator", "CISO"].includes(r)) && (
          <div className="setup-banner" role="status"><span><strong>Finish setting up:</strong> choose how your tests are executed (manually, with approved runbooks, or automated).</span>
            <Link href="/setup" className="btn primary">Choose now</Link></div>
        )}
        {/* Pages render only once the person is known, and all read the same identity. */}
        {me ? <MeContext.Provider value={me}>{children}<AskDrawer open={asking} onClose={() => setAsking(false)} /></MeContext.Provider>
          : <p className="muted small">Loading…</p>}
      </main>
    </div>
  );
}

function SignInSide({ footnote }: { footnote: string }) {
  return (
    <section className="signin-side">
      <div className="brand brand-lg"><BrandMark /><span className="brand-name">ResilienceAI</span></div>
      <div>
        <h1>Every resilience test, one place to coordinate it.</h1>
        <p>Plan the annual programme, mobilise the people, hold the go decision to its readiness conditions,
          and keep the evidence auditors will ask for.</p>
      </div>
      <p className="xs">{footnote}</p>
    </section>
  );
}

function MicrosoftLogo() {
  return (
    <svg viewBox="0 0 21 21" width="20" height="20" aria-hidden="true">
      <rect x="1" y="1" width="9" height="9" fill="#f25022" /><rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" /><rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}

function MicrosoftSignIn({ error, breakGlass }: { error?: string; breakGlass?: boolean }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(error);
  async function go() {
    setBusy(true); setErr(undefined);
    try { await signInWithMicrosoft(); } catch (e) { setErr(friendlySignInError(e)); setBusy(false); }
  }
  return (
    <div className="signin">
      <SignInSide footnote="Single sign-on with Microsoft Entra ID. Your organisation manages your account and access." />
      <section className="signin-main sso">
        <div className="sso-card">
          <h2>Sign in</h2>
          <p className="muted small" style={{ marginTop: 6 }}>Use your work Microsoft account. You&apos;ll see the tests and actions your role allows.</p>
          {err && <div className="notice error" role="alert" style={{ marginTop: 16, marginBottom: 0 }}>{err}</div>}
          <button type="button" className="ms-btn" onClick={go} disabled={busy}>
            <MicrosoftLogo />{busy ? "Opening Microsoft sign-in…" : "Sign in with Microsoft"}
          </button>
          {breakGlass && <p className="xs muted bg-link">Microsoft sign-in down? <a href="/break-glass">Emergency access</a> for break-glass holders.</p>}
        </div>
      </section>
    </div>
  );
}

/** Signed in with Microsoft, but ResilienceAI doesn't know the person or their organisation. */
function AccessProblem({ message }: { message: string }) {
  return (
    <div className="signin">
      <SignInSide footnote="Single sign-on with Microsoft Entra ID." />
      <section className="signin-main sso">
        <div className="sso-card">
          <h2>You can&apos;t open ResilienceAI yet</h2>
          <p className="small" style={{ marginTop: 8 }}>{message}</p>
          <p className="muted small" style={{ marginTop: 8 }}>Once they&apos;ve added your work email, try again.</p>
          <div className="btn-row" style={{ marginTop: 20 }}>
            <button type="button" className="ms-btn" style={{ marginTop: 0 }} onClick={() => window.location.reload()}>Try again</button>
            <button type="button" className="ms-btn quiet" style={{ marginTop: 0 }} onClick={() => signOut()}>Use another account</button>
          </div>
        </div>
      </section>
    </div>
  );
}

function initials(name: string) {
  const words = name.replace(/\(.*?\)/g, "").trim().split(/\s+/);
  return ((words[0]?.[0] ?? "") + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
}

/** Demo only: one super-user sign-in before choosing who to act as. Organisations use their own single sign-on. */
function DemoSignIn() {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password) { setErr("Enter the user name and password."); return; }
    setBusy(true); setErr(null);
    try {
      const r = await api<{ token: string }>("POST", "/dev/demo-sign-in", { username, password });
      setSession(null);            // start from "Choose who to act as"
      setDemoToken(r.token);
    } catch (x) {
      setErr(x instanceof Error ? x.message : "Sign-in didn't complete. Try again.");
      setBusy(false);
    }
  }
  return (
    <div className="signin">
      <SignInSide footnote="Demo sign-in. Each organisation signs in with its own single sign-on." />
      <section className="signin-main sso">
        <form className="sso-card demo-card" onSubmit={submit} noValidate>
          <h2>Sign in to ResilienceAI</h2>
          <p className="small" style={{ marginTop: 8 }}>Super user access for this demo. Next, you choose which person to act as.</p>
          {err && <div className="notice error" role="alert" style={{ marginTop: 16 }}>{err}</div>}
          <div className="field" style={{ marginTop: 20 }}>
            <label htmlFor="demo-user">User name</label>
            <input id="demo-user" className="input" autoComplete="username" autoFocus value={username}
                   onChange={(e) => setUsername(e.target.value)} />
          </div>
          <div className="field" style={{ marginTop: 14 }}>
            <label htmlFor="demo-pass">Password</label>
            <input id="demo-pass" className="input" type="password" autoComplete="current-password" value={password}
                   onChange={(e) => setPassword(e.target.value)} />
          </div>
          <button type="submit" className="ms-btn" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
      </section>
    </div>
  );
}

function SignIn({ demoToken }: { demoToken: string | null }) {
  const [dir, setDir] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tenant, setTenant] = useState<string>("");
  useEffect(() => {
    api("GET", "/dev/directory", undefined, demoToken ? { "X-Demo-Token": demoToken } : undefined)
      .then((d) => { setDir(d); setTenant(d.tenants[0]?.id ?? ""); })
      .catch((e) => {
        if (e instanceof ApiError && e.details.includes("demo_signin")) { setDemoToken(null); return; }   // demo password changed
        setErr("Can't reach the ResilienceAI API. Start it with: uvicorn app.main:app (in test-coordination/).");
      });
  }, [demoToken]);
  const people = dir?.users.filter((u: any) => u.tenant_id === tenant) ?? [];
  return (
    <div className="signin">
      <SignInSide footnote="Development sign-in. Production uses your organisation's single sign-on." />
      <section className="signin-main">
        <div className="picker-head">
          <h2>Choose who to act as</h2>
          {demoToken && <button type="button" className="picker-out" onClick={() => { setSession(null); setDemoToken(null); }}>Sign out</button>}
        </div>
        <p className="muted small" style={{ marginTop: 6 }}>Each person sees only the tests and actions their role allows.</p>
        {err && <div className="notice error" style={{ marginTop: 16 }}>{err}</div>}
        {dir && dir.tenants.length > 1 && (
          <div className="field" style={{ marginTop: 16, maxWidth: 320 }}>
            <label htmlFor="tenant">Organisation</label>
            <select id="tenant" className="select" value={tenant} onChange={(e) => setTenant(e.target.value)}>
              {dir.tenants.map((t: any) => <option key={t.id} value={t.id}>{t.name}</option>)}
            </select>
          </div>
        )}
        {dir && !dir.tenants.length && (
          <div className="notice error" style={{ marginTop: 16 }}>No organisations yet. Load demo data with: python -m scripts.demo</div>
        )}
        <ul className="people">
          {people.map((u: any) => (
            <li key={u.idp_subject}>
              <button type="button" onClick={() => setSession({ tenantId: tenant, subject: u.idp_subject, displayName: u.display_name })}>
                <span className={u.roles.includes("ExternalVendor") ? "av ext" : "av"} aria-hidden="true">{initials(u.display_name)}</span>
                <span>
                  <span className="n">{u.display_name}</span>
                  <span className="r">{u.roles.map(roleName).join(", ")}</span>
                  <span className="d">{u.department}</span>
                </span>
              </button>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
