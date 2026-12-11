# ADR-003: Cache account balances with a 5-minute TTL

- Status: Superseded by ADR-009
- Date: 2025-09-02
- Deciders: Ravi Patel, Maya Chen

## Context

Balance reads account for 70% of invoice API traffic and each one aggregates the ledger.

## Decision

Cache computed balances in Redis with a fixed five-minute TTL.

## Rationale

A five-minute TTL is acceptable for balance display because balances are informational and the ledger stays authoritative.
Read load on the ledger drops by an estimated 85%.

## Consequences

- Customers may see a balance up to five minutes old.
