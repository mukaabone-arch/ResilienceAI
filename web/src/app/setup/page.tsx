"use client";

import { SetupWizard } from "@/components/ExecutionMode";
import { useMe } from "@/lib/me";

/** First-run setup: the organisation chooses how tests are executed. */
export default function Setup() {
  const { data: me } = useMe();
  const allowed = me?.roles?.some((r: string) => ["EnterpriseProgrammeAdministrator", "CISO"].includes(r));
  return (
    <>
      <div className="page-head"><div>
        <h1>Set up ResilienceAI</h1>
        <p>One decision before your teams start: how far runbook automation may go in your organisation.</p>
      </div></div>
      {!allowed ? <p className="small">An administrator or the CISO chooses this. Ask them to sign in and finish setup.</p>
        : !me?.setup_needed ? <p className="small">Setup is done. Change the execution mode on the <a href="/governance">Governance page</a>.</p>
        : <SetupWizard onDone={() => window.location.assign("/governance")} />}
    </>
  );
}
