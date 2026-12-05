-- ResilienceAI — Test Coordination, migration 016: coverage policy, checklist import and owning teams
--   coverage_policies     how often a business service of each criticality must pass a test (set by the bank)
--   test_readiness_items  gain an owning team, a category, the bank's own reference and where they came from
BEGIN;

CREATE TABLE coverage_policies (
  tenant_id         uuid NOT NULL REFERENCES tenants(id),
  criticality       varchar(20) NOT NULL CHECK (criticality IN ('Critical', 'High', 'Medium', 'Low')),
  frequency_months  integer NOT NULL CHECK (frequency_months BETWEEN 1 AND 60),
  due_soon_days     integer NOT NULL DEFAULT 60 CHECK (due_soon_days BETWEEN 7 AND 180),
  updated_by        uuid NOT NULL REFERENCES users(id),
  updated_at        timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, criticality)
);

ALTER TABLE coverage_policies ENABLE ROW LEVEL SECURITY;
ALTER TABLE coverage_policies FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON coverage_policies USING (tenant_id = current_tenant_id())
  WITH CHECK (tenant_id = current_tenant_id());

ALTER TABLE test_readiness_items
  ADD COLUMN owning_team_id uuid REFERENCES teams(id),
  ADD COLUMN category       varchar(100),
  ADD COLUMN reference      varchar(60),                -- the bank's own checklist number, e.g. "DR-CHK-07"
  ADD COLUMN source         varchar(20) NOT NULL DEFAULT 'Manual'
                            CHECK (source IN ('Manual', 'Template', 'Import', 'Lesson'));
CREATE INDEX ix_readiness_team ON test_readiness_items (owning_team_id);

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON coverage_policies TO app_user;
  END IF;
END $$;

COMMIT;
