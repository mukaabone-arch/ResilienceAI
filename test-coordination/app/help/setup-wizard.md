---
title: Choose how tests are run (first-time setup)
section: Setting up
order: 1
roles: EnterpriseProgrammeAdministrator, CISO
page: /setup
keywords: setup, wizard, first time, initial, execution mode, manual, assisted, automated, runbook, automation, start
summary: The first-time setup asks whether tests are run by hand, assisted by runbooks, or automated.
---
The first time an administrator or the CISO signs in, a banner asks them to choose how tests are run. **Choose now** opens the setup.

## The three execution modes

- **Manual**: people do every step by hand and record it. Runbooks can't be linked or run.
- **Assisted** (the default): activities can be linked to runbooks in the bank's Ansible Automation Platform. A person approves each run.
- **Automated**: approved runbooks can be started automatically within the autonomy policy. This needs the CISO's approval.

## Steps

1. Choose **Choose now** on the banner, or go to the setup page.
2. Under **How should your tests be executed?**, pick **Manual**, **Assisted** or **Automated**. Optionally add a **Note for the record**.
3. Choose **Continue**.

If you pick **Automated**, the organisation starts in **Assisted** and a proposal goes to the CISO. It takes effect once the CISO approves it.

You can change the mode later on the **Governance** page. See [Change the execution mode](/help/execution-mode).
