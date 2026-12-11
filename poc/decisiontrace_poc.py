"""DecisionTrace + Relate executable proof of concept.

Requires: pip install relate-db
Run:       python decisiontrace_poc.py

The script uses a persistent directory store by default. It seeds a small
engineering decision/evidence graph, runs four Cypher workflows, closes and
reopens the store, and verifies persistence.
"""
from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "decisiontrace.rl"

SOURCES = [
    {"id": "src-design-2025", "type": "design_doc", "title": "Identifier design", "date": "2025-03-12", "author": "Maya", "content_hash": "hash-design"},
    {"id": "src-benchmark-2025", "type": "benchmark", "title": "Identifier benchmark", "date": "2025-03-10", "author": "Ravi", "content_hash": "hash-benchmark"},
    {"id": "src-migration-2025", "type": "discussion", "title": "UUID migration discussion", "date": "2025-06-04", "author": "Nora", "content_hash": "hash-migration"},
    {"id": "src-cache-2025", "type": "adr", "title": "Cache invalidation ADR", "date": "2025-02-01", "author": "Maya", "content_hash": "hash-cache"},
    {"id": "src-cache-2025-06", "type": "issue", "title": "Cache correctness incident", "date": "2025-06-20", "author": "Omar", "content_hash": "hash-cache-incident"},
    {"id": "src-privacy-2025", "type": "review", "title": "Privacy review", "date": "2025-04-05", "author": "Lin", "content_hash": "hash-privacy"},
]

EVIDENCE = [
    {"id": "ev-int-1", "text": "Integer IDs preserve compatibility with the existing event schema.", "observed_at": "2025-03-12", "confidence": 0.94, "review_status": "verified", "source_id": "src-design-2025", "claim_id": "cl-int-1", "relation": "SUPPORTS"},
    {"id": "ev-int-2", "text": "The benchmark shows integer joins are faster for the current workload.", "observed_at": "2025-03-10", "confidence": 0.88, "review_status": "verified", "source_id": "src-benchmark-2025", "claim_id": "cl-int-1", "relation": "SUPPORTS"},
    {"id": "ev-uuid-1", "text": "UUIDs would simplify cross-region identifier generation.", "observed_at": "2025-06-04", "confidence": 0.76, "review_status": "review_needed", "source_id": "src-migration-2025", "claim_id": "cl-int-1", "relation": "CONTRADICTS"},
    {"id": "ev-cache-1", "text": "The cache invalidation approach is correct when writes are serialized.", "observed_at": "2025-02-01", "confidence": 0.82, "review_status": "verified", "source_id": "src-cache-2025", "claim_id": "cl-cache-1", "relation": "SUPPORTS"},
    {"id": "ev-cache-2", "text": "The incident reproduced stale reads after an asynchronous write.", "observed_at": "2025-06-20", "confidence": 0.91, "review_status": "review_needed", "source_id": "src-cache-2025-06", "claim_id": "cl-cache-1", "relation": "CONTRADICTS"},
    {"id": "ev-privacy-1", "text": "The current identifier choice does not expose customer data by itself.", "observed_at": "2025-04-05", "confidence": 0.83, "review_status": "verified", "source_id": "src-privacy-2025", "claim_id": "cl-int-1", "relation": "SUPPORTS"},
]

CLAIMS = [
    {"id": "cl-int-1", "text": "Integer identifiers are the best current choice for the billing subsystem.", "subject": "billing-db", "valid_from": "2025-03-12", "valid_to": None},
    {"id": "cl-cache-1", "text": "The cache invalidation design is safe for the billing subsystem.", "subject": "billing-cache", "valid_from": "2025-02-01", "valid_to": None},
]

DECISIONS = [
    {"id": "dec-int", "title": "Use integer identifiers", "description": "Keep integer IDs in billing for the current release.", "status": "accepted", "created_at": "2025-03-12", "accepted_at": "2025-03-12", "review_at": "2025-09-01", "rationale": "Compatibility and current benchmark results.", "component_id": "comp-billing-db"},
    {"id": "dec-uuid", "title": "Migrate billing IDs to UUIDs", "description": "Proposal for cross-region ID generation.", "status": "proposed", "created_at": "2025-06-04", "accepted_at": None, "review_at": "2025-07-01", "rationale": "Migration discussion only; no approval yet.", "component_id": "comp-billing-db"},
    {"id": "dec-cache", "title": "Use asynchronous cache invalidation", "description": "Accept async invalidation for billing cache.", "status": "accepted", "created_at": "2025-02-01", "accepted_at": "2025-02-01", "review_at": "2025-08-01", "rationale": "Expected throughput improvement.", "component_id": "comp-billing-cache"},
]

COMPONENTS = [
    {"id": "comp-billing-db", "name": "Billing database", "kind": "subsystem"},
    {"id": "comp-billing-cache", "name": "Billing cache", "kind": "service"},
    {"id": "comp-events", "name": "Billing event pipeline", "kind": "service"},
]

ISSUES = [
    {"id": "issue-101", "title": "Backfill billing identifiers", "status": "open", "decision_id": "dec-int", "component_id": "comp-billing-db"},
    {"id": "issue-102", "title": "Document cache consistency contract", "status": "open", "decision_id": "dec-cache", "component_id": "comp-billing-cache"},
    {"id": "issue-103", "title": "Evaluate UUID migration cost", "status": "open", "decision_id": "dec-uuid", "component_id": "comp-billing-db"},
]

PULL_REQUESTS = [
    {"id": "pr-201", "title": "Add billing ID backfill", "status": "open", "issue_id": "issue-101", "decision_id": "dec-int", "source_id": "src-design-2025"},
    {"id": "pr-202", "title": "Add cache write-through guard", "status": "open", "issue_id": "issue-102", "decision_id": "dec-cache", "source_id": "src-cache-2025-06"},
]

# Actual Cypher used by the application.
QUERIES = {
    "lineage": """
        MATCH (d:Decision {id: $decision_id})
        OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:SUPPORTS|CONTRADICTS]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
        OPTIONAL MATCH (replacement:Decision)-[sup:SUPERSEDES]->(d)
        RETURN d.id AS decision_id, d.title AS title, d.status AS status,
               d.rationale AS rationale, c.id AS claim_id, c.text AS claim,
               e.id AS evidence_id, e.text AS evidence, e.observed_at AS evidence_date,
               e.review_status AS evidence_status, s.id AS source_id, s.title AS source_title,
               sup.state AS supersession_state, replacement.id AS replacement_id
        ORDER BY evidence_date
    """,
    "impact": """
        MATCH (d:Decision {id: $decision_id})
        OPTIONAL MATCH (d)-[:AFFECTS]->(component:Component)
        OPTIONAL MATCH (issue:Issue)-[:DEPENDS_ON]->(d)
        OPTIONAL MATCH (pr:PullRequest)-[:IMPLEMENTS]->(issue)
        OPTIONAL MATCH (pr)-[:IMPLEMENTS]->(d)
        OPTIONAL MATCH (d)<-[:INFORMS]-(claim:Claim)<-[:SUPPORTS|CONTRADICTS]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
        WHERE issue.status = 'open' OR issue IS NULL
        RETURN DISTINCT d.id AS decision_id, component.id AS component_id,
               component.name AS component, issue.id AS issue_id, issue.title AS issue,
               pr.id AS pull_request_id, pr.title AS pull_request,
               e.id AS evidence_id, s.title AS source_title
    """,
    "conflicts": """
        MATCH (d:Decision)
        OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:CONTRADICTS]-(e:Evidence)
        OPTIONAL MATCH (replacement:Decision)-[sup:SUPERSEDES]->(d)
        WHERE e.id IS NOT NULL OR (sup.state = 'proposed' AND d.status <> 'superseded')
        RETURN DISTINCT d.id AS decision_id, d.title AS title, d.status AS status,
               e.id AS contradicting_evidence, e.observed_at AS evidence_date,
               replacement.id AS proposed_replacement, sup.state AS supersession_state
        ORDER BY decision_id
    """,
    "historical": """
        MATCH (d:Decision)
        WHERE d.created_at <= $as_of
        OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:SUPPORTS|CONTRADICTS]-(e:Evidence)
        WHERE e.observed_at <= $as_of
        RETURN d.id AS decision_id, d.title AS title, d.status AS status,
               e.id AS evidence_id, e.observed_at AS evidence_date
        ORDER BY decision_id, evidence_date
    """,
}


def run_rows(db: relate.Connection, query: str, params: dict) -> list[dict]:
    return [dict(row) for row in db.execute(query, params)]


def create_node(db, label: str, props: dict) -> None:
    keys = ", ".join(f"{key}: ${key}" for key in props)
    db.execute(f"CREATE (n:{label} {{{keys}}})", props)


def create_rel(db, left_label: str, left_id: str, rel: str, right_label: str, right_id: str, props: dict | None = None) -> None:
    props = props or {}
    prop_text = "" if not props else " {" + ", ".join(f"{key}: ${key}" for key in props) + "}"
    params = {"left_id": left_id, "right_id": right_id, **props}
    db.execute(
        f"MATCH (a:{left_label} {{id: $left_id}}), (b:{right_label} {{id: $right_id}}) "
        f"CREATE (a)-[:{rel}{prop_text}]->(b)",
        params,
    )


def seed(db) -> None:
    # One explicit transaction keeps the fixture import atomic.
    db.autocommit = False
    try:
        for item in SOURCES:
            create_node(db, "Source", item)
        for item in EVIDENCE:
            create_node(db, "Evidence", {k: v for k, v in item.items() if k not in {"source_id", "claim_id", "relation"}})
        for item in CLAIMS:
            create_node(db, "Claim", item)
        for item in DECISIONS:
            create_node(db, "Decision", item)
        for item in COMPONENTS:
            create_node(db, "Component", item)
        for item in ISSUES:
            create_node(db, "Issue", {k: v for k, v in item.items() if k not in {"decision_id", "component_id"}})
        for item in PULL_REQUESTS:
            create_node(db, "PullRequest", {k: v for k, v in item.items() if k not in {"issue_id", "decision_id", "source_id"}})

        for item in EVIDENCE:
            create_rel(db, "Evidence", item["id"], "FROM_SOURCE", "Source", item["source_id"])
            create_rel(db, "Evidence", item["id"], item["relation"], "Claim", item["claim_id"])
        for decision in DECISIONS:
            create_rel(db, "Claim", "cl-int-1" if decision["id"] != "dec-cache" else "cl-cache-1", "INFORMS", "Decision", decision["id"])
            create_rel(db, "Decision", decision["id"], "AFFECTS", "Component", decision["component_id"])
        create_rel(db, "Decision", "dec-uuid", "SUPERSEDES", "Decision", "dec-int", {"state": "proposed", "proposed_at": "2025-06-04", "approved_at": None})
        for issue in ISSUES:
            create_rel(db, "Issue", issue["id"], "DEPENDS_ON", "Decision", issue["decision_id"])
            create_rel(db, "Issue", issue["id"], "RELATES_TO", "Component", issue["component_id"])
        for pr in PULL_REQUESTS:
            create_rel(db, "PullRequest", pr["id"], "IMPLEMENTS", "Issue", pr["issue_id"])
            create_rel(db, "PullRequest", pr["id"], "IMPLEMENTS", "Decision", pr["decision_id"])
            create_rel(db, "PullRequest", pr["id"], "FROM_SOURCE", "Source", pr["source_id"])
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.autocommit = True


def print_section(title: str, rows: list[dict]) -> None:
    print(f"\n=== {title} ({len(rows)} rows) ===")
    for row in rows:
        print(json.dumps(row, default=str, sort_keys=True))


def run_poc(reset: bool = True) -> None:
    if reset and STORE.exists():
        if STORE.is_dir():
            shutil.rmtree(STORE)
        else:
            STORE.unlink()

    db = relate.connect(str(STORE))
    seed(db)
    print("Relate version:", relate.__version__)
    print("Store:", STORE)
    print("Counts:", run_rows(db, "MATCH (n) RETURN labels(n) AS labels, count(n) AS count ORDER BY labels", {}))

    timings = {}
    for name, query in QUERIES.items():
        start = time.perf_counter()
        rows = run_rows(db, query, {"decision_id": "dec-int", "as_of": "2025-04-01"} if name != "conflicts" else {})
        timings[name] = round((time.perf_counter() - start) * 1000, 3)
        print_section(name, rows)

    print("\nQuery timings (ms):", timings)
    db.close()

    reopened = relate.connect(str(STORE))
    persisted = run_rows(reopened, "MATCH (d:Decision) RETURN d.id AS id, d.status AS status ORDER BY id", {})
    print_section("after close and reopen", persisted)
    assert len(persisted) == 3, persisted
    assert any(row["id"] == "dec-int" for row in persisted)
    reopened.close()
    print("\nPERSISTENCE TEST: PASS")


if __name__ == "__main__":
    run_poc(reset="--keep" not in sys.argv)
