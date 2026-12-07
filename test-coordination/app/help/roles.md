---
title: Who can do what
section: Reference
order: 1
roles: all
page: /help
keywords: roles, permissions, who can, allowed, not allowed, forbidden, cannot, access denied, segregation of duties, approver, rights
summary: What each role can do, and the rules that keep decisions separate.
---
- **Programme administrator**: sets up the organisation, execution mode, testing frequency and access; sees everything.
- **DR programme manager**: approves plans, records go/no-go, resume and closure approvals, grants readiness exceptions, cancels tests, sees all tests.
- **Test manager**: creates and runs tests, adds people and activities, moves tests through stages, closes tests. Can't approve their own test.
- **Team lead**: owns readiness conditions for their team and can reassign them.
- **Technical stakeholder**: owns and updates activities, runs runbooks, uploads evidence.
- **Business owner**: gives business sign-off at closure.
- **Risk and compliance**: risk review at closure, readiness exceptions, sees all tests.
- **Senior management** and **Auditor**: read-only views of the whole programme, reports and audit packs.
- **External vendor**: only the tests and activities they've been added to.
- **Model-risk committee**: proposes more automation and the autonomy policy.
- **CISO**: approves or rejects more automation; can reduce automation at once.

## Rules that always apply

- A test manager can't approve their own test's go, resume or closure.
- On Critical tests, only a DR programme manager can record go/no-go and closure approval.
- AI agents and integrations can't make decisions. Only people can.
