"""Deterministic seed dataset for the Ledgerline billing platform.

The data is designed around four scenarios:

A. DEC-014 (integer IDs) — accepted, with supporting evidence and downstream work.
B. DEC-022 (UUIDv7) — a *proposal* to supersede DEC-014. It is under review,
   not accepted. Its SUPERSEDES edge carries state 'proposed'.
C. DEC-009 (async cache invalidation) — accepted, later contradicted by an
   incident. It is surfaced for review but its status is not changed.
D. DEC-031 (OpenTelemetry) — unrelated. Impact queries must never return it.

DEC-003 is a historical decision that *was* superseded (by DEC-009) through an
approved transition, so the product shows a real supersession next to a
merely proposed one. ISS-398 is open work that still depends on DEC-003, the
kind of stale dependency the reassessment view exists to catch.

Evidence excerpts are exact substrings of the Markdown files in ``sources/``.
The seeder locates each excerpt to compute its line anchor, and fails if an
excerpt cannot be found, so anchors can never drift from the source text.
"""

PROJECT = {
    "id": "ledgerline-billing",
    "name": "Ledgerline Billing",
    "description": "Billing platform: ledger store, event pipeline, balance cache and shared observability.",
}

SOURCES = [
    {"id": "SRC-ADR-014", "kind": "adr", "title": "ADR-014: Use 64-bit integer identifiers", "author": "Maya Chen",
     "published_at": "2026-03-16T10:00:00Z", "path": "adr-014-integer-identifiers.md"},
    {"id": "SRC-BENCH-0310", "kind": "benchmark", "title": "Ledger identifier benchmark", "author": "Ravi Patel",
     "published_at": "2026-03-10T16:20:00Z", "path": "bench-ledger-identifiers.md"},
    {"id": "SRC-PRIV-0407", "kind": "review", "title": "Privacy review: billing identifiers", "author": "Lin Okafor",
     "published_at": "2026-04-07T13:00:00Z", "path": "privacy-review-identifiers.md"},
    {"id": "SRC-RFC-022", "kind": "rfc", "title": "RFC-022: Migrate billing identifiers to UUIDv7", "author": "Nora Alvarez",
     "published_at": "2026-10-06T09:30:00Z", "path": "rfc-022-uuidv7.md"},
    {"id": "SRC-ADR-009", "kind": "adr", "title": "ADR-009: Asynchronous balance cache invalidation", "author": "Maya Chen",
     "published_at": "2026-02-03T11:00:00Z", "path": "adr-009-async-cache-invalidation.md"},
    {"id": "SRC-INC-1119", "kind": "postmortem", "title": "Postmortem INC-2026-1119: stale balances after payment", "author": "Omar Haddad",
     "published_at": "2026-11-21T15:00:00Z", "path": "postmortem-inc-2026-1119.md"},
    {"id": "SRC-ADR-003", "kind": "adr", "title": "ADR-003: Balance cache with a 5-minute TTL", "author": "Ravi Patel",
     "published_at": "2025-09-02T10:00:00Z", "path": "adr-003-balance-cache-ttl.md"},
    {"id": "SRC-ADR-031", "kind": "adr", "title": "ADR-031: Adopt OpenTelemetry for tracing", "author": "Priya Nair",
     "published_at": "2026-04-22T10:00:00Z", "path": "adr-031-opentelemetry.md"},
]

COMPONENTS = [
    {"id": "CMP-LEDGER", "name": "Ledger store", "kind": "datastore", "owner": "Billing", "description": "Postgres ledger of invoices, payments and adjustments."},
    {"id": "CMP-EVENTS", "name": "Billing event pipeline", "kind": "pipeline", "owner": "Billing", "description": "billing.v3 events consumed by reporting, dunning and the warehouse."},
    {"id": "CMP-CACHE", "name": "Balance cache", "kind": "service", "owner": "Billing", "description": "Redis cache of computed account balances."},
    {"id": "CMP-OBS", "name": "Observability platform", "kind": "platform", "owner": "SRE", "description": "Tracing collector and shared instrumentation."},
]

DECISIONS = [
    {"id": "DEC-003", "title": "Cache account balances with a 5-minute TTL",
     "summary": "Cache computed balances in Redis with a fixed five-minute TTL.",
     "rationale": "Balance reads dominate invoice API traffic. A short TTL cuts ledger read load by an estimated 85% and was judged acceptable staleness for an informational balance.",
     "owner": "Ravi Patel", "components": ["CMP-CACHE"]},
    {"id": "DEC-009", "title": "Invalidate the balance cache asynchronously",
     "summary": "The ledger publishes balance.changed events; the cache evicts keys asynchronously. TTL is kept only as a safety net.",
     "rationale": "Synchronous invalidation added latency to every write. Event delivery measured well inside the one-second staleness budget, and async invalidation cut invoice API write p95 from 240 ms to 95 ms.",
     "owner": "Maya Chen", "components": ["CMP-CACHE", "CMP-EVENTS"]},
    {"id": "DEC-014", "title": "Use 64-bit integer identifiers for billing records",
     "summary": "Billing records keep int64 primary keys from the ledger sequence; billing.v3 events carry invoice_id as int64.",
     "rationale": "Keeps the billing.v3 event contract and four downstream consumers intact during the Q2 pricing launch, and gives the smallest, fastest ledger indexes for the current single-region workload. Identifiers are treated as internal-only.",
     "owner": "Maya Chen", "components": ["CMP-LEDGER", "CMP-EVENTS"]},
    {"id": "DEC-022", "title": "Migrate billing identifiers to UUIDv7",
     "summary": "Proposal: generate UUIDv7 identifiers in both regions and dual-write int64 during migration to billing.v4.",
     "rationale": "The EU launch needs invoice creation in two regions without coordination, and public invoice URLs now leak sequential IDs. UUIDv7 keeps most of the index locality that ruled out UUIDv4.",
     "owner": "Nora Alvarez", "components": ["CMP-LEDGER", "CMP-EVENTS"]},
    {"id": "DEC-031", "title": "Adopt OpenTelemetry for service tracing",
     "summary": "All services instrument with the OpenTelemetry SDK and export through the shared collector.",
     "rationale": "A vendor-neutral standard avoids re-instrumenting services when the tracing backend changes, and centralises sampling and PII scrubbing.",
     "owner": "Priya Nair", "components": ["CMP-OBS"]},
]

# (Decision)-[:SUPERSEDES]->(Decision). Only state 'approved' is a real supersession.
SUPERSESSIONS = [
    {"from": "DEC-009", "to": "DEC-003", "state": "approved", "proposed_at": "2026-01-24T09:00:00Z", "decided_at": "2026-02-03T11:00:00Z",
     "rationale": "TTL staleness generated support tickets; event-driven invalidation replaces it."},
    {"from": "DEC-022", "to": "DEC-014", "state": "proposed", "proposed_at": "2026-10-06T09:30:00Z", "decided_at": None,
     "rationale": "RFC-022 proposes replacing integer identifiers: the EU launch needs uncoordinated multi-region writes and public invoice URLs now expose sequential IDs."},
]

# The transition history of each SUPERSEDES edge, appended as ReviewEvents.
# An edge's current `state` is always the to_state of its latest transition.
SUPERSESSION_EVENTS = [
    ("DEC-009", "DEC-003", None, "proposed", "2026-01-24T09:00:00Z", "Maya Chen", "ADR-009 drafted to replace TTL-based staleness."),
    ("DEC-009", "DEC-003", "proposed", "approved", "2026-02-03T11:00:00Z", "Maya Chen", "Approved at architecture review after the January load test."),
    ("DEC-022", "DEC-014", None, "proposed", "2026-10-06T09:30:00Z", "Nora Alvarez", "RFC-022 opened for discussion."),
]

CLAIMS = [
    {"id": "CLM-003-1", "decision": "DEC-003", "text": "A five-minute stale balance is acceptable for balance display.", "subject": "balance freshness"},
    {"id": "CLM-009-1", "decision": "DEC-009", "text": "Asynchronous invalidation keeps balance reads inside the one-second staleness budget.", "subject": "balance freshness"},
    {"id": "CLM-009-2", "decision": "DEC-009", "text": "Removing synchronous invalidation materially reduces invoice API write latency.", "subject": "write latency"},
    {"id": "CLM-014-1", "decision": "DEC-014", "text": "Integer IDs keep the billing.v3 event contract and downstream consumers compatible.", "subject": "event compatibility"},
    {"id": "CLM-014-2", "decision": "DEC-014", "text": "Integer keys give the best index locality and join performance for the ledger workload.", "subject": "index performance"},
    {"id": "CLM-014-3", "decision": "DEC-014", "text": "Sequential integer IDs pose no privacy risk while they stay internal.", "subject": "privacy"},
    {"id": "CLM-022-1", "decision": "DEC-022", "text": "Billing must mint identifiers in two regions without central coordination.", "subject": "multi-region"},
    {"id": "CLM-022-2", "decision": "DEC-022", "text": "UUIDv7 keeps index performance close to integer keys.", "subject": "index performance"},
    {"id": "CLM-031-1", "decision": "DEC-031", "text": "A vendor-neutral tracing standard avoids re-instrumentation when backends change.", "subject": "portability"},
]

# Each evidence record links to one source and one or more claims with a typed,
# annotated relationship. Excerpts must appear verbatim in the source file.
#
# Two timestamps, never interchangeable:
#   observed_at - when the event or measurement happened in the world;
#   recorded_at - when the evidence became available to the team. It defaults to
#                 the source's published_at. "Known as of T" queries use this one.
# EV-12 is the clearest case: tickets observed in January, recorded in ADR-009 on
# 3 February. The INC-2026-1119 incident happened on 19 November; its postmortem
# (and so EV-09/EV-10) was published on 21 November.
EVIDENCE = [
    {"id": "EV-01", "source": "SRC-ADR-014", "observed_at": "2026-03-16T10:00:00Z", "confidence": 0.95, "review_status": "verified",
     "excerpt": "Downstream consumers (revenue reporting, the dunning service and the data warehouse loader) all key on numeric invoice_id columns.",
     "links": [{"claim": "CLM-014-1", "type": "SUPPORTS", "rationale": "Consumers depend on numeric invoice_id; changing type breaks them."}]},
    {"id": "EV-02", "source": "SRC-BENCH-0310", "observed_at": "2026-03-10T16:20:00Z", "confidence": 0.88, "review_status": "verified",
     "excerpt": "On the current single-region workload, bigint keys produced the fastest report joins and the smallest primary index.",
     "links": [{"claim": "CLM-014-2", "type": "SUPPORTS", "rationale": "Direct benchmark result for the current workload."}]},
    {"id": "EV-03", "source": "SRC-PRIV-0407", "observed_at": "2026-04-07T13:00:00Z", "confidence": 0.83, "review_status": "verified",
     "excerpt": "Enumeration risk is acceptable only while invoice identifiers stay out of public, unauthenticated URLs.",
     "links": [{"claim": "CLM-014-3", "type": "SUPPORTS", "rationale": "Privacy sign-off, conditional on identifiers staying internal."}]},
    {"id": "EV-04", "source": "SRC-RFC-022", "observed_at": "2026-10-06T09:30:00Z", "confidence": 0.86, "review_status": "needs_review",
     "excerpt": "The new hosted invoice page, launched in September, includes the raw invoice_id in its public URL, so sequential IDs now reveal invoice volume to anyone with one link.",
     "links": [{"claim": "CLM-014-3", "type": "CONTRADICTS", "rationale": "The privacy review's condition (internal-only IDs) no longer holds."}]},
    {"id": "EV-05", "source": "SRC-RFC-022", "observed_at": "2026-10-06T09:30:00Z", "confidence": 0.80, "review_status": "needs_review",
     "excerpt": "The EU region launch requires both regions to create invoices while the inter-region link is down, which a single Postgres sequence cannot do.",
     "links": [{"claim": "CLM-022-1", "type": "SUPPORTS", "rationale": "Stated launch requirement for offline multi-region writes."}]},
    {"id": "EV-06", "source": "SRC-RFC-022", "observed_at": "2026-10-06T09:30:00Z", "confidence": 0.72, "review_status": "needs_review",
     "excerpt": "Re-running the March benchmark with UUIDv7 shows insert p95 within 10% of bigint (3.4 ms vs 3.1 ms), so the index-locality argument for integers is much weaker than for UUIDv4.",
     "links": [{"claim": "CLM-022-2", "type": "SUPPORTS", "rationale": "Insert latency close to bigint."},
               {"claim": "CLM-014-2", "type": "QUALIFIES", "rationale": "Integer advantage holds but narrows sharply against UUIDv7."}]},
    {"id": "EV-07", "source": "SRC-ADR-009", "observed_at": "2026-02-03T11:00:00Z", "confidence": 0.84, "review_status": "verified",
     "excerpt": "Event bus delivery measured p99 180 ms over two weeks, comfortably inside the one-second staleness budget for balance reads.",
     "links": [{"claim": "CLM-009-1", "type": "SUPPORTS", "rationale": "Measured delivery latency inside the budget."}]},
    {"id": "EV-08", "source": "SRC-ADR-009", "observed_at": "2026-01-30T15:00:00Z", "confidence": 0.90, "review_status": "verified",
     "excerpt": "In the January load test, removing synchronous invalidation cut invoice API write p95 from 240 ms to 95 ms.",
     "links": [{"claim": "CLM-009-2", "type": "SUPPORTS", "rationale": "Load-test measurement."}]},
    {"id": "EV-09", "source": "SRC-INC-1119", "observed_at": "2026-11-19T14:49:00Z", "confidence": 0.93, "review_status": "needs_review",
     "excerpt": "Customers saw stale balances for up to 14 minutes while the cache invalidation consumer lagged during the partition rebalance.",
     "links": [{"claim": "CLM-009-1", "type": "CONTRADICTS", "rationale": "Observed staleness exceeded the one-second budget by orders of magnitude."}]},
    {"id": "EV-10", "source": "SRC-INC-1119", "observed_at": "2026-11-19T14:05:00Z", "confidence": 0.85, "review_status": "needs_review",
     "excerpt": "Stale reads occurred only while consumer lag exceeded 30 seconds; in normal operation invalidation stayed well inside budget.",
     "links": [{"claim": "CLM-009-1", "type": "QUALIFIES", "rationale": "The claim holds in normal operation but not under consumer lag."}]},
    {"id": "EV-11", "source": "SRC-ADR-003", "observed_at": "2025-09-02T10:00:00Z", "confidence": 0.75, "review_status": "verified",
     "excerpt": "A five-minute TTL is acceptable for balance display because balances are informational and the ledger stays authoritative.",
     "links": [{"claim": "CLM-003-1", "type": "SUPPORTS", "rationale": "Original ADR-003 rationale."}]},
    {"id": "EV-12", "source": "SRC-ADR-009", "observed_at": "2026-01-15T12:00:00Z", "confidence": 0.89, "review_status": "verified",
     "excerpt": "Support tickets logged between 2 and 15 January show customers seeing an unchanged balance for several minutes after a successful payment.",
     "links": [{"claim": "CLM-003-1", "type": "CONTRADICTS", "rationale": "Customers did not accept minutes of staleness after paying."}]},
    {"id": "EV-13", "source": "SRC-ADR-031", "observed_at": "2026-04-22T10:00:00Z", "confidence": 0.80, "review_status": "verified",
     "excerpt": "A vendor-neutral tracing standard lets us change backends without re-instrumenting every service.",
     "links": [{"claim": "CLM-031-1", "type": "SUPPORTS", "rationale": "ADR-031 rationale."}]},
]

ISSUES = [
    {"id": "ISS-412", "title": "Backfill bigint IDs for legacy invoice rows", "status": "open", "assignee": "Ravi Patel",
     "opened_at": "2026-03-20T09:00:00Z", "decision": "DEC-014", "component": "CMP-LEDGER"},
    {"id": "ISS-418", "title": "Emit int64 invoice_id in billing.v3 events", "status": "closed", "assignee": "Maya Chen",
     "opened_at": "2026-03-18T09:00:00Z", "decision": "DEC-014", "component": "CMP-EVENTS"},
    {"id": "ISS-420", "title": "Obfuscate invoice IDs in public invoice URLs", "status": "open", "assignee": "Lin Okafor",
     "opened_at": "2026-10-08T09:00:00Z", "decision": "DEC-014", "component": "CMP-LEDGER"},
    {"id": "ISS-447", "title": "Spike: cost of UUIDv7 migration for ledger tables", "status": "open", "assignee": "Nora Alvarez",
     "opened_at": "2026-10-07T09:00:00Z", "decision": "DEC-022", "component": "CMP-LEDGER"},
    {"id": "ISS-433", "title": "Alert on balance cache consumer lag", "status": "open", "assignee": "Omar Haddad",
     "opened_at": "2026-11-21T16:00:00Z", "decision": "DEC-009", "component": "CMP-CACHE"},
    {"id": "ISS-451", "title": "Fall back to synchronous invalidation when lag > 30s", "status": "open", "assignee": "Omar Haddad",
     "opened_at": "2026-11-21T16:10:00Z", "decision": "DEC-009", "component": "CMP-CACHE"},
    # Stale work: still tuning the TTL from DEC-003, which DEC-009 superseded in February.
    {"id": "ISS-398", "title": "Raise balance cache TTL to 10 minutes for enterprise accounts", "status": "open", "assignee": "Ravi Patel",
     "opened_at": "2026-01-12T09:00:00Z", "decision": "DEC-003", "component": "CMP-CACHE"},
    {"id": "ISS-405", "title": "Instrument invoice API with OpenTelemetry spans", "status": "closed", "assignee": "Priya Nair",
     "opened_at": "2026-04-25T09:00:00Z", "decision": "DEC-031", "component": "CMP-OBS"},
]

PULL_REQUESTS = [
    {"id": "PR-1187", "title": "Backfill bigint invoice IDs (batch 1 of 3)", "status": "open", "author": "Ravi Patel",
     "opened_at": "2026-11-02T10:00:00Z", "issue": "ISS-412"},
    {"id": "PR-1164", "title": "billing.v3: int64 invoice_id in event schema", "status": "merged", "author": "Maya Chen",
     "opened_at": "2026-03-25T10:00:00Z", "issue": "ISS-418"},
    {"id": "PR-1203", "title": "Lag-aware fallback to synchronous invalidation", "status": "draft", "author": "Omar Haddad",
     "opened_at": "2026-11-25T10:00:00Z", "issue": "ISS-451"},
    {"id": "PR-1150", "title": "OpenTelemetry spans for invoice API", "status": "merged", "author": "Priya Nair",
     "opened_at": "2026-05-02T10:00:00Z", "issue": "ISS-405"},
]

# Append-only decision state history. Decision.status is a projection of the
# latest event; historical state is reconstructed from these records.
STATE_EVENTS = [
    ("DEC-003", None, "proposed", "2025-08-20T09:00:00Z", "Ravi Patel", "Drafted ADR-003 to cut ledger read load from balance queries."),
    ("DEC-003", "proposed", "accepted", "2025-09-02T10:00:00Z", "Maya Chen", "Accepted at architecture review."),
    ("DEC-003", "accepted", "superseded", "2026-02-03T11:00:00Z", "Maya Chen", "Superseded by DEC-009 after January stale-balance tickets."),
    ("DEC-009", None, "proposed", "2026-01-24T09:00:00Z", "Maya Chen", "Drafted ADR-009 to replace TTL-based staleness."),
    ("DEC-009", "proposed", "accepted", "2026-02-03T11:00:00Z", "Maya Chen", "Accepted with Omar Haddad after load test."),
    ("DEC-014", None, "proposed", "2026-03-03T09:00:00Z", "Maya Chen", "Drafted ADR-014 ahead of billing.v3 schema freeze."),
    ("DEC-014", "proposed", "accepted", "2026-03-16T10:00:00Z", "Maya Chen", "Accepted after benchmark; privacy review to follow."),
    ("DEC-031", None, "proposed", "2026-04-10T09:00:00Z", "Priya Nair", "Proposed to unify tracing SDKs."),
    ("DEC-031", "proposed", "accepted", "2026-04-22T10:00:00Z", "Omar Haddad", "Accepted by SRE guild."),
    ("DEC-022", None, "proposed", "2026-10-06T09:30:00Z", "Nora Alvarez", "RFC-022 opened for discussion."),
    ("DEC-022", "proposed", "under_review", "2026-10-14T15:00:00Z", "Maya Chen", "Scheduled for architecture review; ISS-447 spike opened to cost the migration."),
]
