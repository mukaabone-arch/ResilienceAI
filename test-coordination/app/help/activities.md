---
title: Add activities and dependencies
section: Planning a test
order: 3
roles: TestManager, DRProgrammeManager
page: /tests
keywords: activity, activities, task, step, sequence, dependency, dependencies, order, predecessor, owner, due, evidence required, runbook link
summary: Break the test into activities with owners and due times, and set which must finish first.
---
## Add an activity

1. Open the test and go to the **Activities** tab.
2. Choose **Add activity**.
3. Fill in a **Code** (for example DB-01), **What needs doing**, the **Owner** and **Due (your local time)**.
4. Set **Evidence required** to Yes if the owner must upload proof before it can close.
5. Choose **Add activity**. The owner is notified.

## Dependencies

A dependency says which activity must finish first, for example NW-01 (network routing) before DB-02 (database recovery). The **Dependencies** map on the **Activities** tab shows them, and activities waiting on another show as waiting. The offline pack lists activities in this order.

Dependencies are currently added through the ResilienceAI API (for example by an integration or your administrator), not from this screen.

## Link a runbook

In Assisted or Automated mode, choose **Link runbook** on an activity to connect it to a job template in the bank's Ansible Automation Platform. See [Run a runbook](/help/runbooks).
