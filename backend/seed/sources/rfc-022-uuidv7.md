# RFC-022: Migrate billing identifiers to UUIDv7

- Author: Nora Alvarez (Platform)
- Opened: 2026-10-06
- Status: Open for discussion
- Related: ADR-014, ISS-447

## Summary

This RFC proposes replacing int64 billing identifiers with UUIDv7 before the EU region launch.
It is a proposal for discussion. It does not change ADR-014 until the architecture review accepts it.

## Motivation

The EU region launch requires both regions to create invoices while the inter-region link is down, which a single Postgres sequence cannot do.
The new hosted invoice page, launched in September, includes the raw invoice_id in its public URL, so sequential IDs now reveal invoice volume to anyone with one link.

## Proposal

Generate UUIDv7 identifiers in the application tier in both regions.
Dual-write the existing int64 column during migration so billing.v3 consumers keep working until they move to billing.v4.

## Performance

Re-running the March benchmark with UUIDv7 shows insert p95 within 10% of bigint (3.4 ms vs 3.1 ms), so the index-locality argument for integers is much weaker than for UUIDv4.
Report joins remain about 12% slower and the primary index is larger.

## Open questions

- Who owns the billing.v4 event schema migration for the four downstream consumers?
- Can the backfill (ISS-412) be repurposed rather than discarded?
- Is an obfuscated public identifier a cheaper fix for the URL exposure?
