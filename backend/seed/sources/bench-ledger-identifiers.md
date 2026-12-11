# Ledger identifier benchmark

- Author: Ravi Patel
- Run date: 2026-03-10
- Environment: staging ledger replica, Postgres 16, 48M invoice rows

## Method

We replayed one week of production ledger writes and the nightly revenue reporting joins against three key strategies.
Each strategy ran three times; we report the median.

## Results

| Strategy | Insert p95 | Report join | Primary index size |
| --- | --- | --- | --- |
| bigint sequence | 3.1 ms | 41 s | 1.0 GB |
| UUIDv4 | 5.8 ms | 63 s | 2.3 GB |
| UUIDv7 | 3.4 ms | 46 s | 1.9 GB |

## Findings

On the current single-region workload, bigint keys produced the fastest report joins and the smallest primary index.
UUIDv4 was clearly worse on every measure because random inserts fragment the index.
UUIDv7 was close to bigint on insert latency but its index was nearly twice the size.

## Caveats

The test did not model multi-region writes.
All numbers come from one staging replica and should be treated as directional.
