---
title: Name who is accountable for each application
section: Setting up
order: 4
roles: EnterpriseProgrammeAdministrator, DRProgrammeManager, TestManager
page: /applications
keywords: application, applications, business service, application owner, test owner, owner of application, test manager for application, business owner, technical lead, accountable, who owns, default test manager
summary: Give each application a test manager, business owner and technical lead, so new tests pick them up automatically.
---
Each application can name three people. ResilienceAI uses them every time a test is registered for that application.

- **Test manager**: becomes the test manager of new tests for the application, unless someone else is chosen. Must be a test manager or DR programme manager.
- **Business owner**: invited to new tests as business owner, for sign-off at closure.
- **Technical lead**: invited to new tests as technical lead. Can be an external vendor.

DR programme managers and administrators maintain the list. Test managers, risk and audit can view it.

## Steps

1. Open **Applications** in the menu.
2. Choose **Edit** on an application, or **Add application** for a new one.
3. Pick the **Test manager**, **Business owner** and **Technical lead**, then choose **Save**.

To name people for many applications at once, add **Test manager**, **Business owner** and **Technical lead** columns to the Applications sheet and use [Import a programme from Excel](/help/import-programme). For an application already registered, only those people change.

## How new tests use them

- When a test covers several applications, the test manager comes from the most critical application that names one.
- Choosing a test manager on **New test** or in the Tests sheet always wins.
- Business owners and technical leads of every application in scope are invited and accept in **My work**.

The filters **No test manager**, **No business owner** and **Someone has left** show the gaps. **Coverage** also shows each application's test manager.
