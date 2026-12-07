---
title: Run a runbook, or complete a step by hand
section: Running a test
order: 3
roles: TechnicalStakeholder, TeamLead, TestManager
page: /tests
keywords: runbook, ansible, aap, automation, job template, run in ansible, approve and run, decline, cancel run, failed job, complete by hand, manual fallback
summary: Run a linked runbook in Ansible on your approval, or complete the step by hand with a note and evidence.
---
In **Assisted** or **Automated** mode, an activity can be linked to a job template in the bank's Ansible Automation Platform (AAP). ResilienceAI never runs commands itself.

## Run it

1. Open the activity. The runbook panel shows the job template and the variables it will send.
2. Choose **Run in Ansible**. Check the job template and variables, then confirm with **Approve and run**.
3. ResilienceAI follows the job:
    - running: the activity is **In Progress**;
    - successful: the job output is stored as evidence and the activity is submitted or completed;
    - failed: the activity is **Blocked**, with the failed task and a link to the job. The owner, the test manager and everyone downstream are told.
4. **Cancel run** stops a job that is still running.

If an AI agent asks to run a runbook, the request shows on the activity: choose **Approve and run**, or **Decline** with what should happen instead.

In **Automated** mode, a runbook linked to run on its own starts by itself once its prerequisites are done, if the autonomy policy allows it. It is recorded as started under that policy.

## Complete by hand

If Ansible is unavailable, or the test runs in **Manual** mode, choose **Complete by hand**. Describe **What did you do instead of the runbook?** and add evidence. The closure report shows how each step was done.
