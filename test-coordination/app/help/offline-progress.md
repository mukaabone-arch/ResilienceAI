---
title: Import progress recorded offline
section: When things go wrong
order: 2
roles: TestManager, DRProgrammeManager
page: /tests
keywords: import offline progress, offline progress, recorded offline, upload offline pack, done at, done by, back online, system was down, outage, standby, read-only, sync, update primary, reconcile, enter later
summary: After an outage, import the filled-in Excel offline pack so each step is recorded at the time the team wrote down.
---
While ResilienceAI was unavailable, or read-only at the standby site, the team logged progress on the Excel offline pack's **Sequence** sheet: **Done at**, **Done by** and **Notes**. Importing it records each step at the time written in the pack, not the time you upload it, so recovery-time measurements stay correct.

## Steps

1. Open the test. On the **Overview** tab, in **Offline pack**, choose **Import offline progress**.
2. Choose the filled-in Excel pack and **Check the file**. Nothing changes yet.
3. Review each row: **Complete**, **Note** (a note without a time, added to the timeline), **Skip** (already done online) or **Problem**, with the reason.
4. If a row has a problem, fix it in the workbook and check it again. Nothing is imported until every row is correct.
5. Choose **Import**.

## What it records

- Each step is completed at its **Done at** time and marked **Offline**, with **Done by** as written and you as the person who entered it.
- The workbook is attached to each step as evidence.
- Steps with a reviewer go to the reviewer to accept.
- The closure report says how many steps were done offline.

## What it checks

- The workbook is an offline pack downloaded from this test.
- Every step has **Done by**, and no time is in the future.
- No step finishes before a mandatory step it waits for.
