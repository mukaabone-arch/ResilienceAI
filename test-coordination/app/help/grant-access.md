---
title: Give people access
section: Setting up
order: 2
roles: EnterpriseProgrammeAdministrator
page: /governance
keywords: access, idam, entra, azure ad, roles, permissions, add user, new user, onboard, group, app role, provision, cannot sign in
summary: Access comes from Microsoft Entra app roles assigned by your identity team, plus a one-time provisioning step.
---
ResilienceAI uses your bank's Microsoft Entra ID for sign-in. Roles come from Entra app roles, so access is managed in your identity (IDAM) process.

## Steps

1. Ask the identity team to assign the person, or their group, to the right app role under **Enterprise applications, ResilienceAI, Users and groups**.
2. An administrator adds the person by work email, once, using the provisioning command in the deployment guide (`scripts.entra add-user`). A phone number can be added at the same time.
3. The person signs in. Their first sign-in links their account, and their Entra roles are used from then on.

Someone who signs in without being added sees a message to ask their administrator. Nothing is created automatically.

When someone leaves, remove their app role in Entra and mark them as left on **People**, after handing over what they held. See [When someone leaves or changes role](/help/handover).

## The roles

- Programme administrator
- DR programme manager
- Test manager
- Team lead
- Technical stakeholder
- Business owner
- Risk and compliance
- Senior management
- External vendor
- Auditor
- Model-risk committee
- CISO

See [Who can do what](/help/roles) for what each role can do.
