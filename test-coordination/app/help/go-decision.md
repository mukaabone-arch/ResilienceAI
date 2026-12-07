---
title: Get the go decision
section: Planning a test
order: 6
roles: DRProgrammeManager, TestManager, RiskCompliance
page: /tests
keywords: go, no-go, go decision, approve, approval, approvers, record go, readiness exception, waiver, segregation of duties, decision record, sealed
summary: Once a test is Ready, an authorised approver records go or no-go; the decision is sealed.
---
## Who can decide

- A DR programme manager can record go or no-go.
- The test's owner can too, except on Critical tests.
- The test manager can't approve their own test (segregation of duties).

## Steps

1. Open the test and go to **Readiness and go**.
2. The test manager can choose **Ask approvers to decide** to notify them.
3. The approver checks **Open blockers** and the readiness list, then chooses **Record go** or **Record no-go** with comments.
4. The decision is sealed as a decision record (see the **Decisions** tab). The test manager can now choose **Start live coordination**.

## Readiness exceptions

If a condition can't be met but the risk is acceptable, a DR programme manager or risk and compliance can choose **Grant exception** with a justification. The exception is recorded in the decision record.
