---
title: Import a programme from Excel
section: Planning a test
order: 2
roles: DRProgrammeManager, TestManager
page: /tests/import
keywords: import, excel, xlsx, workbook, bulk, upload, spreadsheet, many applications, 100 applications, annual programme, load tests, migrate, template, runbook, activities sheet
summary: Load many applications, the year's tests and each test's activities from one Excel workbook.
---
Use this when you have many applications to test, or your programme already lives in Excel. DR programme managers and test managers can import; only a DR programme manager or an administrator can add new applications.

## Steps

1. Open **Tests** and choose **Import from Excel**.
2. Choose **Download the template**. It has a Read me sheet and three sheets to fill in: **Applications**, **Tests** and **Activities**. You can leave out any sheet you don't need.
3. Fill in the workbook and delete the example rows.
   - **Applications**: Code, Name and Criticality, one row per application. Optional **Test manager**, **Business owner** and **Technical lead** columns name the people new tests use; for an application already registered, only those people change.
   - **Tests**: one row per test. **Test ref** is your own short key, for example T-001. Give a Start and either an End or a Duration (hours). List the applications in scope by code, separated by commas.
   - **Activities**: one row per step. **Test ref** ties the step to its test. **Due (hours after start)** sets the due time from the test's start. **Depends on** lists activity codes of the same test that must finish first.
4. Choose the **Programme**, pick your file and choose **Check the file**. Nothing is saved yet.
5. Review what the file would do. Each sheet shows how many rows would be added, how many are already there, and any problems, with the reason on each row.
6. If any row has a problem, fix it in the file and choose **Check the file** again. Nothing is imported until every row is correct, so a programme is never half loaded.
7. Choose **Import**. Activity owners are invited to their tests and accept in **My work**.

## Good to know

- Owners and test managers are matched by email, or by full name when it is unique.
- A test with no **Test manager** takes the test manager of its most critical application.
- Times without a time zone are in the test's **Time zone** column, for example Asia/Kolkata.
- Uploading the same file again is safe: applications with the same code, tests with the same title and start, and activities with the same code are skipped.
- To add steps to a test that is already registered, put its code (for example BANK-DR-2027-004) in the Test ref column of the Activities sheet.
- A test that falls in a blackout period isn't imported. Move it, or register it from **New test** with an approved override.
- Imported tests start in Draft and follow the normal workflow: plan approval, readiness, the go decision, live run and closure.
- Limits per file: 10 MB, 1,000 tests and 20,000 activities.
