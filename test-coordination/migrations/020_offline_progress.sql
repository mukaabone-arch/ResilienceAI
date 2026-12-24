-- ResilienceAI — Test Coordination, migration 020: progress recorded offline
--   When ResilienceAI was unreachable (or read-only at the standby site), teams log progress in the offline pack's
--   Excel workbook (Done at / Done by / Notes). Importing that workbook completes the activities at the times written
--   in it. These columns say an activity was recorded that way, who did it as written in the pack, and who entered it.
BEGIN;

ALTER TABLE test_activities
  ADD COLUMN recorded_offline     boolean NOT NULL DEFAULT false,
  ADD COLUMN offline_done_by      varchar(200),
  ADD COLUMN offline_entered_by   uuid REFERENCES users(id),
  ADD COLUMN offline_entered_at   timestamptz;

COMMIT;
