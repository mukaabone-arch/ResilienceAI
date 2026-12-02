-- ResilienceAI — Test Coordination, migration 015: execution mode
-- How far runbook automation may go, set by the organisation and lowered (never raised) per business service or test:
--   Manual     runbooks are off; people do the steps and upload evidence
--   Assisted   runbooks run only when a named person approves each run (the default)
--   Automated  runbooks may also start on their own, within the CISO-approved autonomy policy
-- Moving the organisation towards more automation is proposed and then approved by the CISO; moving back takes effect
-- at once. A test's mode is frozen when it goes live, so a change never lands halfway through a failover unless the
-- person making it says so. Each completed step records how it was done.
BEGIN;

CREATE TABLE execution_mode_changes (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id       uuid NOT NULL REFERENCES tenants(id),
  mode            varchar(12) NOT NULL CHECK (mode IN ('Manual', 'Assisted', 'Automated')),
  previous_mode   varchar(12) CHECK (previous_mode IN ('Manual', 'Assisted', 'Automated')),
  status          varchar(12) NOT NULL CHECK (status IN ('Proposed', 'InForce', 'Superseded', 'Rejected', 'Withdrawn')),
  reason          text NOT NULL,
  apply_to_live   boolean NOT NULL DEFAULT false,     -- also change tests that are live now
  requested_by    uuid NOT NULL REFERENCES users(id),
  requested_at    timestamptz NOT NULL DEFAULT now(),
  decided_by      uuid REFERENCES users(id),          -- the CISO, for a move towards more automation
  decided_at      timestamptz,
  decision_note   text,
  in_force_from   timestamptz,
  CHECK (decided_by IS NULL OR decided_by <> requested_by),          -- nobody approves their own request
  CHECK ((status = 'InForce') <= (in_force_from IS NOT NULL))
);
CREATE UNIQUE INDEX ux_execution_mode_in_force ON execution_mode_changes (tenant_id) WHERE status = 'InForce';
CREATE UNIQUE INDEX ux_execution_mode_proposed ON execution_mode_changes (tenant_id) WHERE status = 'Proposed';

ALTER TABLE execution_mode_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE execution_mode_changes FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON execution_mode_changes USING (tenant_id = current_tenant_id())
  WITH CHECK (tenant_id = current_tenant_id());

-- A lower ceiling for one business service (NULL: the organisation's mode).
ALTER TABLE business_services
  ADD COLUMN execution_mode        varchar(12) CHECK (execution_mode IN ('Manual', 'Assisted')),
  ADD COLUMN execution_mode_reason text,
  ADD COLUMN execution_mode_set_by uuid REFERENCES users(id),
  ADD COLUMN execution_mode_set_at timestamptz;

-- A lower ceiling for one test, and the mode frozen when it went live.
ALTER TABLE test_events
  ADD COLUMN execution_mode        varchar(12) CHECK (execution_mode IN ('Manual', 'Assisted')),
  ADD COLUMN execution_mode_reason text,
  ADD COLUMN execution_mode_set_by uuid REFERENCES users(id),
  ADD COLUMN execution_mode_set_at timestamptz,
  ADD COLUMN mode_at_go_live       varchar(12) CHECK (mode_at_go_live IN ('Manual', 'Assisted', 'Automated'));

-- How each step was done, recorded when it is submitted or completed.
ALTER TABLE test_activities
  ADD COLUMN completed_how  varchar(24) CHECK (completed_how IN ('Manual', 'ManualRunbookUnused', 'ManualAfterFailedRun', 'Runbook')),
  ADD COLUMN completed_mode varchar(12) CHECK (completed_mode IN ('Manual', 'Assisted', 'Automated')),
  ADD COLUMN completed_note text;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
    GRANT SELECT, INSERT, UPDATE ON execution_mode_changes TO app_user;
  END IF;
END $$;

COMMIT;
