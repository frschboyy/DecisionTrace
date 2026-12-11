# ADR-031: Adopt OpenTelemetry for service tracing

- Status: Accepted
- Date: 2026-04-22
- Deciders: Priya Nair (SRE), Omar Haddad

## Context

Services currently emit traces through two different vendor SDKs, and traces break at every boundary between them.

## Decision

All services instrument with the OpenTelemetry SDK and export through the shared collector.

## Rationale

A vendor-neutral tracing standard lets us change backends without re-instrumenting every service.
The collector also gives one place to apply sampling and PII scrubbing.

## Consequences

- Teams must migrate existing instrumentation by the end of Q3.
