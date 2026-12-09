-- ResilienceAI — Test Coordination, migration 019: who is accountable for each application, and leavers
--   business_services  test manager, business owner and technical lead per application. New tests for the
--                      application take its test manager (unless one is chosen) and invite the other two.
--   users              left_at / left_reason / left_by: someone marked as having left the organisation. They can't
--                      sign in or be assigned; what they held is handed over to others, and their history stays.
BEGIN;

ALTER TABLE business_services
  ADD COLUMN test_manager_user_id   uuid REFERENCES users(id),
  ADD COLUMN business_owner_user_id uuid REFERENCES users(id),
  ADD COLUMN technical_lead_user_id uuid REFERENCES users(id);

ALTER TABLE users
  ADD COLUMN left_at     timestamptz,
  ADD COLUMN left_reason text,
  ADD COLUMN left_by     uuid REFERENCES users(id);

COMMIT;
