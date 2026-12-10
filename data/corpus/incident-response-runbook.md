# Production Incident Response Runbook

This runbook defines how Acme engineering responds to production incidents affecting Nimbus customers.

## Severity Levels

- SEV1: Complete outage or data loss affecting many customers. Response within 5 minutes, status page update within 15 minutes, executive notification immediately.
- SEV2: Major feature degraded for many customers, or complete outage for a single enterprise customer. Response within 15 minutes, status page update within 30 minutes.
- SEV3: Minor degradation with a workaround available. Response within 4 business hours.

## Roles

Every SEV1 and SEV2 incident has an Incident Commander (IC), a Communications Lead, and an Operations Lead. The IC is the on-call engineering manager unless they hand off explicitly.

## On-Call

Engineers participate in a weekly on-call rotation that starts every Monday at 10:00 Pacific time. On-call engineers receive a stipend of $400 per week. Pages must be acknowledged within 5 minutes; unacknowledged pages escalate to the secondary on-call after 10 minutes.

## Communication

Incident communication happens in a dedicated Slack channel named #inc-<date>-<short-name>. Customer-facing updates are posted on status.nimbus.example at least every 30 minutes during SEV1 and SEV2 incidents.

## Postmortems

A blameless postmortem is required for every SEV1 and SEV2 incident. The draft is due within 5 business days of resolution, and action items must have owners and due dates.
