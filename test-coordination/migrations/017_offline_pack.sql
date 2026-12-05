-- ResilienceAI — Test Coordination, migration 017: contact numbers for offline packs
-- During an outage email and chat may be down with the site, so a test's offline pack lists phone numbers.
-- People add their own number; administrators can set it when provisioning (scripts.entra add-user --phone).
BEGIN;

ALTER TABLE users ADD COLUMN phone varchar(40);

COMMIT;
