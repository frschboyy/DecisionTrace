"""F16: the read-only graph integrity check, and where its findings surface."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from tests.test_integrity import cypher, seeded
from tests.test_review_semantics import act, add_proposal


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "graph-integrity.rl"


def kinds(report):
    return {p["kind"] for p in report["problems"]}


def test_seed_store_is_clean(db_path):
    seeded(db_path)
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        report = c.get("/api/integrity").json()
        assert report["ok"] is True and report["errors"] == 0, report["problems"]
        health = c.get("/api/health").json()
        assert health["integrity"]["ok"] is True
        assert c.get("/api/reassessment").json()["integrity"] == []


def test_cycle_is_reported_not_silently_dropped(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (a:Decision {id:'DEC-003'}),(b:Decision {id:'DEC-009'}) CREATE (a)-[:SUPERSEDES "
                    "{state:'approved', proposed_at:'2026-03-01T00:00:00Z', decided_at:'2026-03-02T00:00:00Z'}]->(b)")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        report = c.get("/api/integrity").json()
        cycle = next(p for p in report["problems"] if p["kind"] == "supersession_cycle")
        assert cycle["entities"] == ["DEC-003", "DEC-009"] and cycle["severity"] == "error"
        assert c.get("/api/health").json()["integrity"]["ok"] is False
        r = c.get("/api/reassessment").json()
        assert r["items"] == [] and any(p["kind"] == "supersession_cycle" for p in r["integrity"])  # the loss is explained
        assert any(p["kind"] == "cycle" for p in c.get("/api/decisions/DEC-009").json()["lineage"]["integrity"])


def test_double_supersession_and_status_mismatches(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (a:Decision {id:'DEC-031'}),(b:Decision {id:'DEC-003'}) CREATE (a)-[:SUPERSEDES "
                    "{state:'approved', proposed_at:'2026-04-01T00:00:00Z', decided_at:'2026-04-02T00:00:00Z'}]->(b)")
    cypher(db_path, "MATCH (d:Decision {id:'DEC-014'}) SET d.status = 'superseded'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        report = c.get("/api/integrity").json()
        assert {"multiple_successors", "superseded_without_successor"} <= kinds(report)
        double = next(p for p in report["problems"] if p["kind"] == "multiple_successors")
        assert double["entities"] == ["DEC-003", "DEC-009", "DEC-031"]


def test_successor_without_superseded_status(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (d:Decision {id:'DEC-003'}) SET d.status = 'accepted'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert "successor_but_not_superseded" in kinds(c.get("/api/integrity").json())


def test_orphaned_proposals_and_timestamp_problems_are_warnings(db_path):
    seeded(db_path)
    add_proposal(db_path, "DEC-060", "DEC-014", "Competing replacement")
    cypher(db_path, "MATCH (e:Evidence {id:'EV-13'}) REMOVE e.observed_at")
    cypher(db_path, "MATCH (e:Evidence {id:'EV-03'}) SET e.observed_at = '2099-01-01T00:00:00Z'")
    cypher(db_path, "MATCH (:Decision {id:'DEC-009'})-[s:SUPERSEDES]->(:Decision {id:'DEC-003'}) SET s.decided_at = '2026-01-01T00:00:00Z'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-022", "accept_proposal").status_code == 200
        report = c.get("/api/integrity").json()
        assert report["ok"] is True  # warnings only
        assert {"orphaned_proposal", "missing_timestamp", "timestamp_order"} <= kinds(report)
        entities = {tuple(p["entities"]) for p in report["problems"]}
        assert ("DEC-060", "DEC-014") in entities and ("EV-13",) in entities and ("EV-03",) in entities
        assert ("DEC-009", "DEC-003") in entities  # decided before it was proposed


def test_integrity_check_is_read_only(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (a:Decision {id:'DEC-003'}),(b:Decision {id:'DEC-009'}) CREATE (a)-[:SUPERSEDES {state:'approved'}]->(b)")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        before = (c.get("/api/health").json()["counts"], c.get("/api/history").json())
        for _ in range(3):
            c.get("/api/integrity")
        assert (c.get("/api/health").json()["counts"], c.get("/api/history").json()) == before
        assert c.get("/api/integrity").json()["problems"]  # still reported, never repaired
