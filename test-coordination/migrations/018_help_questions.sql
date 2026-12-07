-- ResilienceAI — Test Coordination, migration 018: Ask ResilienceAI
--   help_questions   what people asked the help, which articles answered it, and whether it helped
--                    (administrators use the unanswered and unhelpful ones to improve the articles)
BEGIN;

CREATE TABLE help_questions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant_id        uuid NOT NULL REFERENCES tenants(id),
  user_id          uuid NOT NULL REFERENCES users(id),
  question         varchar(500) NOT NULL,
  page             varchar(200),
  article_ids      text[] NOT NULL DEFAULT '{}',
  answered         boolean NOT NULL,
  provider         varchar(20) NOT NULL,
  model            varchar(100),
  prompt_version   varchar(40),
  fallback_reason  text,
  helpful          boolean,
  feedback_at      timestamptz,
  created_at       timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_help_questions_attention ON help_questions (tenant_id, created_at DESC) WHERE NOT answered OR helpful = false;

ALTER TABLE help_questions ENABLE ROW LEVEL SECURITY;
ALTER TABLE help_questions FORCE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON help_questions USING (tenant_id = current_tenant_id())
  WITH CHECK (tenant_id = current_tenant_id());

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
    GRANT SELECT, INSERT, UPDATE ON help_questions TO app_user;
  END IF;
END $$;

COMMIT;
