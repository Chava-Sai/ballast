# Engineering Practices

These practices apply to all code that ships to Nimbus production.

## Code Review

Every pull request requires at least 1 approving review from a code owner. Changes to authentication, billing, or data deletion code require 2 approvals, including one from the Security team. Reviewers should respond within 1 business day.

## Testing

Pull requests must keep unit test coverage at or above 80% for the files they change. End-to-end tests run on every merge to the main branch.

## Deployments

Production deploys happen through the Launchpad pipeline with progressive rollout: 5% of traffic, then 25%, then 100%, with automatic rollback if the error rate increases by more than 1 percentage point.

There is a deploy freeze on Fridays after 14:00 Pacific time and during company holidays. Emergency fixes during a freeze require approval from the on-call Incident Commander.

## Feature Flags

New user-facing features must ship behind a feature flag in FlagHouse. Flags must be removed within 60 days after a feature reaches 100% rollout.

## Dependencies

New third-party dependencies require a license check and a security review. Dependencies must be pinned to exact versions with lockfiles.
