# Postmortem: INC-2026-1119 stale balances after payment

- Incident commander: Omar Haddad
- Incident date: 2026-11-19
- Postmortem published: 2026-11-21
- Severity: SEV-2

## Summary

For 47 minutes, a subset of customers saw outdated account balances after paying an invoice.
Support received 38 tickets. No incorrect charges were made; the ledger remained correct throughout.

## Timeline (UTC)

- 14:02 Billing event bus begins a partition rebalance during a broker upgrade.
- 14:05 Balance cache consumer lag passes 30 s; no alert fires.
- 14:31 First support ticket about an unchanged balance after payment.
- 14:49 Consumer lag peaks at 14 minutes.
- 14:49 On-call restarts the consumer group and lag drains.

## Impact

Customers saw stale balances for up to 14 minutes while the cache invalidation consumer lagged during the partition rebalance.

## Analysis

ADR-009 assumed event delivery stays inside the one-second staleness budget, but delivery has no upper bound during rebalances.
Stale reads occurred only while consumer lag exceeded 30 seconds; in normal operation invalidation stayed well inside budget.

## Follow-ups

- ISS-433 Add a consumer-lag alert for the balance cache.
- ISS-451 Fall back to synchronous invalidation when lag exceeds 30 seconds.
- Architecture review: does ADR-009 still hold?
