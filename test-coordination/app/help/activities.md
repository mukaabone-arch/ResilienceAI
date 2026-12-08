---
title: Add activities and dependencies
section: Planning a test
order: 3
roles: TestManager, DRProgrammeManager
page: /tests
keywords: bulk activities, import activities, activity, activities, task, step, sequence, dependency, dependencies, depends on, waits for, order, predecessor, owner, due, evidence required, runbook link
summary: Break the test into activities with owners and due times, and set which must finish first.
---
## Add an activity

1. Open the test and go to the **Activities** tab.
2. Choose **Add activity**.
3. Fill in a **Code** (for example DB-01), **What needs doing**, the **Owner** and **Due (your local time)**.
4. Set **Evidence required** to Yes if the owner must upload proof before it can close.
5. Choose **Add activity**. The owner is notified.

For a long runbook, list the steps in the **Activities** sheet of the programme workbook instead, with owners, due times and **Depends on**. Put the test's code in **Test ref** to add them to a test that is already registered. See [Import a programme from Excel](/help/import-programme).

## Dependencies

A dependency says which activity must finish first, for example NW-01 (network routing) before DB-02 (database recovery).

- When adding an activity, tick the activities it waits for under **Depends on**.
- For an existing activity, choose **Change** beside "Waits for", or **Set what it waits for**, and tick or untick activities. Choose **Save**.

A loop (two activities waiting for each other, directly or through others) is refused. The **Dependencies** map on the **Activities** tab shows the order, and activities still waiting show as held upstream. The offline pack lists activities in this order.

## Link a runbook

In Assisted or Automated mode, choose **Link runbook** on an activity to connect it to a job template in the bank's Ansible Automation Platform. See [Run a runbook](/help/runbooks).
