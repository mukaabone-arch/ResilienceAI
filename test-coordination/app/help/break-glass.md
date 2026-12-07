---
title: Emergency access if Microsoft sign-in is down
section: When things go wrong
order: 3
roles: EnterpriseProgrammeAdministrator, RiskCompliance
page: /break-glass
keywords: break-glass, break glass, emergency access, sign-in down, entra outage, microsoft down, cannot log in, passphrase, authenticator, second holder
summary: Named break-glass holders can get in with a second holder's approval when Microsoft Entra is unavailable.
---
If Microsoft Entra ID is down, named **break-glass holders** can still open ResilienceAI.

1. On the sign-in page, choose **Emergency access**.
2. Enter the organisation code, your email, your passphrase, a current authenticator code and the reason (for example the Entra incident number). Choose **Request access**.
3. You get a request code such as 7K3Q-M9PD. Phone a **second holder**.
4. The second holder chooses **Approve a request** on their own device, with their own passphrase and code. Nobody can approve their own request. Requests expire after 15 minutes.
5. A red banner shows who you are and when the session ends. Choose **End session** when done.

Everything done is attributed to the break-glass identity and audited. Afterwards, operations rotate both holders' credentials. Break-glass is off on the standby site.
