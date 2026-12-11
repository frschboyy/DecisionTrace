# ADR-009: Invalidate the balance cache asynchronously via the billing event bus

- Status: Accepted
- Date: 2026-02-03
- Deciders: Maya Chen, Omar Haddad
- Supersedes: ADR-003 (balance cache with a 5-minute TTL)

## Context

ADR-003 cached account balances with a fixed five-minute TTL.
Support tickets logged between 2 and 15 January show customers seeing an unchanged balance for several minutes after a successful payment.
Invalidating synchronously inside the payment transaction was prototyped but added latency to every invoice API write.

## Decision

The ledger publishes a balance.changed event after each committed write.
The balance cache subscribes to the event bus and evicts the affected account key.
The TTL is raised to one hour as a safety net only.

## Rationale

Event bus delivery measured p99 180 ms over two weeks, comfortably inside the one-second staleness budget for balance reads.
In the January load test, removing synchronous invalidation cut invoice API write p95 from 240 ms to 95 ms.

## Consequences

- Cache correctness now depends on the event consumer keeping up.
- Consumer lag must be monitored.
