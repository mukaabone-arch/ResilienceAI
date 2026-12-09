---
title: Create a test
section: Planning a test
order: 1
roles: TestManager, DRProgrammeManager
page: /tests/new
keywords: new test, create, schedule, window, plan, recurring, repeat, series, quarterly, rto, rpo, recovery targets, criticality, category, business service
summary: Create a test with its window, criticality, business services and accountable people.
---
Test managers and programme managers can create tests.

> Many applications, or a programme already in Excel? Load every test at once with [Import a programme from Excel](/help/import-programme).

## Steps

1. Open **Tests** and choose **New test**.
2. Under **What is being tested**, give a **Test name** (for example Core Banking DR Simulation), optionally a template, a category, a criticality and the business services in scope.
3. Under **When**, set the start and end of the window and the time zone. To repeat it, pick **Monthly**, **Quarterly**, **Every 6 months**, **Yearly** or **Weekly**. Otherwise leave **Does not repeat**.
4. Optionally set recovery targets: RTO and RPO in minutes (for example 240 and 15).
5. Under **Who is accountable**, choose the test manager and the owner. Leave the test manager on **The application's test manager** to use the one named on the application; its business owner and technical lead are invited too. See [Name who is accountable for each application](/help/applications).
6. Check the **Schedule check** panel. It warns about clashes with other tests and blackout periods.
7. Choose **Register test**. The test starts in **Draft**.

## Next

- [Add people and teams](/help/add-people)
- [Import a programme from Excel](/help/import-programme)
- [Add activities and dependencies](/help/activities)
- [Set readiness conditions](/help/readiness)
