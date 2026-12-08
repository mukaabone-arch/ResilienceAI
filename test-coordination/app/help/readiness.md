---
title: Set readiness conditions
section: Planning a test
order: 4
roles: TestManager, DRProgrammeManager, TeamLead
page: /tests
keywords: readiness, conditions, checklist, import, excel, csv, mandatory, blocks the go decision, owner, owning team, lessons, prerequisites, ready
summary: List what must be true before the go decision, import your checklist, and assign owners and teams.
---
Readiness conditions are what must be true before a test can go live, for example "Change request approved" or "Database recovery point taken".

## Add a condition

1. Open the test and go to the **Readiness and go** tab.
2. Choose **Add readiness condition**.
3. Enter the **Condition**, choose whether it **Blocks the go decision**, and whether **Evidence required**.
4. Pick an **Owning team**. The team lead becomes the owner unless you pick someone else.
5. Choose **Add condition**.

## Import your existing checklist

1. Choose **Import checklist** and pick an Excel (.xlsx) or CSV file, up to 2 MB and 500 rows.
2. Check the preview. Columns such as Condition, Mandatory, Team, Owner and Reference are recognised automatically, and duplicates are skipped.
3. Choose **Import**.

This brings readiness conditions into one test. To load many tests and their activities at once, see [Import a programme from Excel](/help/import-programme).

## Lessons from earlier tests

The **Lessons from earlier tests** panel suggests conditions based on findings from past tests. Choose **Add as readiness condition**, or **Not relevant** with a reason.

## Change an owner

The test manager or the owning team's lead can use **Change owner**. The new owner is notified.
