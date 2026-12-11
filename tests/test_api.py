"""Acceptance tests against a fresh, persistent Relate store per test."""
from __future__ import annotations

import hashlib

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.config import SOURCES_DIR
from backend.database.connection import Graph
from backend.seed import data


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "test.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


def ids(items):
    return sorted(i["id"] for i in items)


# --------------------------------------------------------------- seed model
def test_seed_counts_and_canonical_relationships(client, db_path):
    counts = client.get("/api/health").json()["counts"]
    assert counts == {"Claim": 9, "Component": 4, "Decision": 5, "Evidence": 13, "Issue": 8,
                      "PullRequest": 4, "Source": 8, "StateEvent": 11, "ReviewEvent": 3}


def test_each_decision_has_its_own_claims(client):
    """Fix A: the integer-ID decision and UUID proposal no longer share a claim."""
    int_claims = {c["id"] for c in client.get("/api/decisions/DEC-014").json()["claims"]}
    uuid_claims = {c["id"] for c in client.get("/api/decisions/DEC-022").json()["claims"]}
    assert int_claims == {"CLM-014-1", "CLM-014-2", "CLM-014-3"}
    assert uuid_claims == {"CLM-022-1", "CLM-022-2"}
    assert not int_claims & uuid_claims


# ---------------------------------------------------- 1. existing decision
def test_integer_decision_detail(client):
    d = client.get("/api/decisions/DEC-014").json()
    assert d["decision"]["status"] == "accepted"
    assert "billing.v3" in d["decision"]["rationale"]
    assert ids(d["components"]) == ["CMP-EVENTS", "CMP-LEDGER"]
    relations = {(e["id"], e["relation"]) for c in d["claims"] for e in c["evidence"]}
    assert {("EV-01", "SUPPORTS"), ("EV-02", "SUPPORTS"), ("EV-03", "SUPPORTS"),
            ("EV-04", "CONTRADICTS"), ("EV-06", "QUALIFIES")} == relations
    for claim in d["claims"]:
        for ev in claim["evidence"]:
            assert ev["source"]["id"].startswith("SRC-") and ev["anchor"].startswith("§")
    assert [e["to_state"] for e in d["history"]] == ["proposed", "accepted"]


# ---------------------------------------------------- 2. proposal is not a replacement
def test_uuid_proposal_does_not_supersede(client):
    uuid = client.get("/api/decisions/DEC-022").json()
    assert uuid["decision"]["status"] == "under_review"
    out = uuid["supersessions"]["outgoing"]
    assert len(out) == 1 and out[0]["decision"]["id"] == "DEC-014" and out[0]["edge"]["state"] == "proposed"
    assert client.get("/api/decisions/DEC-014").json()["decision"]["status"] == "accepted"
    assert set(uuid["available_actions"]) == {"accept_proposal", "reject_proposal", "keep_under_review"}


# ---------------------------------------------------- 3. evidence challenge
def test_cache_incident_challenges_without_invalidating(client):
    d = client.get("/api/decisions/DEC-009").json()
    assert d["decision"]["status"] == "accepted"
    review = d["review"]
    assert review is not None and "contradicting_evidence" in review["reasons"]
    by_id = {c["evidence"]["id"]: c for c in review["challenges"]}
    assert by_id["EV-09"]["relation"] == "CONTRADICTS" and by_id["EV-09"]["unreviewed"]
    assert by_id["EV-10"]["relation"] == "QUALIFIES"
    assert by_id["EV-09"]["source"]["id"] == "SRC-INC-1119"


def test_review_queue_contents(client):
    items = {i["decision"]["id"]: i for i in client.get("/api/reviews").json()}
    assert set(items) == {"DEC-014", "DEC-009"}
    assert [p["decision"]["id"] for p in items["DEC-014"]["proposals"]] == ["DEC-022"]
    subjects = {d["subject"] for d in items["DEC-014"]["proposals"][0]["differences"] if d["existing_claim"]}
    assert subjects == {"index performance"}


# ---------------------------------------------------- 4. impact analysis
def test_impact_integer_decision(client):
    """Fix B: no row multiplication; unrelated decisions excluded."""
    imp = client.get("/api/decisions/DEC-014/impact").json()
    assert ids(imp["components"]) == ["CMP-EVENTS", "CMP-LEDGER"]
    assert ids(imp["issues"]) == ["ISS-412", "ISS-418", "ISS-420"]
    assert ids(imp["pull_requests"]) == ["PR-1164", "PR-1187"]
    assert imp["summary"] == {"components": 2, "issues_open": 2, "issues_closed": 1,
                              "pull_requests_open": 1, "pull_requests_done": 1}
    assert [(a["id"], a["via_decision"]["id"]) for a in imp["adjacent"]] == [("ISS-447", "DEC-022")]
    everything = str(imp)
    for unrelated in ("DEC-031", "CMP-OBS", "ISS-405", "PR-1150", "DEC-009", "CMP-CACHE"):
        assert unrelated not in everything


def test_impact_unrelated_decision_is_selective(client):
    imp = client.get("/api/decisions/DEC-031/impact").json()
    assert ids(imp["components"]) == ["CMP-OBS"]
    assert ids(imp["issues"]) == ["ISS-405"] and ids(imp["pull_requests"]) == ["PR-1150"]
    assert imp["adjacent"] == []


# ---------------------------------------------------- 5. graph = real edges
def test_graph_edges_match_relate_records(client, db_path):
    g = client.get("/api/decisions/DEC-014/graph").json()
    node_ids = {n["id"] for n in g["nodes"]}
    assert "DEC-031" not in node_ids and "CMP-OBS" not in node_ids and "ISS-447" not in node_ids
    assert {"DEC-014", "DEC-022", "CLM-014-1", "EV-04", "SRC-RFC-022", "ISS-412", "PR-1187"} <= node_ids
    edges = {(e["source"], e["type"], e["target"]) for e in g["edges"]}
    assert ("EV-04", "CONTRADICTS", "CLM-014-3") in edges
    assert ("DEC-022", "SUPERSEDES", "DEC-014") in edges
    assert ("PR-1187", "IMPLEMENTS", "ISS-412") in edges
    # Verify every edge exists in the store when queried directly.
    client.__exit__(None, None, None)
    graph = Graph(db_path)
    try:
        for src, rel, dst in edges:
            n = graph.one(f"MATCH (a {{id: $a}})-[r:{rel}]->(b {{id: $b}}) RETURN count(r) AS n", {"a": src, "b": dst})["n"]
            assert n == 1, (src, rel, dst)
    finally:
        graph.close()


def test_node_expansion(client):
    n = client.get("/api/nodes/EV-06").json()
    rels = {(r["type"], r["direction"], r["other"]["id"]) for r in n["relationships"]}
    assert rels == {("FROM_SOURCE", "out", "SRC-RFC-022"), ("SUPPORTS", "out", "CLM-022-2"),
                    ("QUALIFIES", "out", "CLM-014-2")}


# ---------------------------------------------------- 6. provenance
def test_evidence_provenance_to_source(client):
    ev = client.get("/api/evidence/EV-09").json()
    assert ev["source"]["id"] == "SRC-INC-1119"
    src = client.get("/api/sources/SRC-INC-1119").json()
    assert src["integrity"] == "verified"
    rec = next(e for e in src["evidence"] if e["id"] == "EV-09")
    line = src["lines"][rec["line_start"] - 1]
    assert rec["excerpt"] in line
    for s in data.SOURCES:
        text = (SOURCES_DIR / s["path"]).read_text(encoding="utf-8")
        assert client.get(f"/api/sources/{s['id']}").json()["source"]["content_hash"] == hashlib.sha256(text.encode()).hexdigest()


# ---------------------------------------------------- 7. review actions
def test_accept_proposal_appends_history(client):
    before = client.get("/api/decisions/DEC-014").json()["history"]
    r = client.post("/api/decisions/DEC-022/review", json={"action": "accept_proposal", "actor": "Test Reviewer",
                                                            "reason": "EU launch requires multi-region IDs."})
    assert r.status_code == 200, r.text
    assert [(e["from_state"], e["to_state"]) for e in r.json()["events"]] == [("under_review", "accepted"), ("accepted", "superseded")]
    int_dec = client.get("/api/decisions/DEC-014").json()
    assert int_dec["decision"]["status"] == "superseded"
    assert int_dec["history"][: len(before)] == before  # earlier history untouched
    assert int_dec["supersessions"]["incoming"][0]["edge"]["state"] == "approved"
    assert "DEC-014" not in {i["decision"]["id"] for i in client.get("/api/reviews").json()}
    # Terminal decisions refuse further transitions.
    r = client.post("/api/decisions/DEC-014/review", json={"action": "reaffirm", "actor": "x y", "reason": "should fail"})
    assert r.status_code == 409


def test_reject_and_contest(client):
    r = client.post("/api/decisions/DEC-022/review", json={"action": "reject_proposal", "actor": "Reviewer",
                                                            "reason": "Obfuscation fixes URL exposure."})
    assert r.status_code == 200
    assert client.get("/api/decisions/DEC-014").json()["decision"]["status"] == "accepted"
    r = client.post("/api/decisions/DEC-009/review", json={"action": "mark_contested", "actor": "Reviewer",
                                                            "reason": "Incident contradicts staleness claim."})
    assert r.json()["decision"]["status"] == "contested"
    item = next(i for i in client.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009")
    assert "status_contested" in item["reasons"]
    body = {"action": "reaffirm", "actor": "Reviewer", "reason": "Fallback in PR-1203 bounds staleness."}
    r = client.post("/api/decisions/DEC-009/review", json=body)
    assert r.status_code == 409 and "EV-09" in r.json()["detail"]  # contradicting evidence must be acknowledged
    r = client.post("/api/decisions/DEC-009/review", json={**body, "acknowledge_evidence": ["EV-09"]})
    assert r.json()["decision"]["status"] == "accepted"
    assert [e["evidence_id"] for e in r.json()["review_events"]] == ["EV-09"]
    assert "DEC-009" not in {i["decision"]["id"] for i in client.get("/api/reviews").json()}
    hist = client.get("/api/decisions/DEC-009").json()["history"]
    assert [e["to_state"] for e in hist] == ["proposed", "accepted", "contested", "accepted"]


def test_invalid_review_requests(client):
    assert client.post("/api/decisions/DEC-031/review", json={"action": "accept_proposal", "actor": "ab", "reason": "nope nope"}).status_code == 409
    assert client.post("/api/decisions/DEC-999/review", json={"action": "reaffirm", "actor": "ab", "reason": "nope nope"}).status_code == 404
    assert client.post("/api/decisions/DEC-009/review", json={"action": "delete", "actor": "ab", "reason": "nope nope"}).status_code == 422
    assert client.post("/api/decisions/DEC-009/review", json={"action": "reaffirm", "actor": "ab", "reason": ""}).status_code == 422


# ---------------------------------------------------- 8. historical reconstruction
def test_historical_state(client):
    """Fix C: state is reconstructed from events, not read from current status."""
    def state(dec, at):
        return client.get(f"/api/decisions/{dec}/state", params={"as_of": at}).json()["state"]
    assert state("DEC-003", "2025-08-01") is None
    assert state("DEC-003", "2025-08-25") == "proposed"
    assert state("DEC-003", "2025-12-01") == "accepted"
    assert state("DEC-003", "2026-03-01") == "superseded"
    assert state("DEC-022", "2026-10-10") == "proposed"
    assert state("DEC-022", "2026-10-15") == "under_review"
    client.post("/api/decisions/DEC-022/review", json={"action": "accept_proposal", "actor": "Reviewer", "reason": "Approved at review."})
    assert state("DEC-014", "2026-11-30") == "accepted"   # before the transition
    assert state("DEC-014", "2099-01-01") == "superseded"  # after it
    tl = client.get("/api/history", params={"as_of": "2026-02-10"}).json()
    by = {d["decision_id"]: d for d in tl["decisions"]}
    assert by["DEC-003"]["state"] == "superseded" and by["DEC-009"]["state"] == "accepted"
    assert by["DEC-014"]["state"] is None and by["DEC-014"]["current_status"] == "superseded"
    assert client.get("/api/history", params={"as_of": "not-a-date"}).status_code == 422


# ---------------------------------------------------- 9. persistence
def test_persistence_across_restart(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        c.post("/api/decisions/DEC-009/review", json={"action": "mark_contested", "actor": "Reviewer", "reason": "Persist me please."})
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        d = c.get("/api/decisions/DEC-009").json()
        assert d["decision"]["status"] == "contested"
        assert d["history"][-1]["reason"] == "Persist me please."
        assert c.get("/api/health").json()["counts"]["Decision"] == 5  # not reseeded


# ---------------------------------------------------- 10. empty / error states
def test_missing_entities(client):
    for path in ("/api/decisions/NOPE", "/api/decisions/NOPE/impact", "/api/decisions/NOPE/graph",
                 "/api/nodes/NOPE", "/api/sources/NOPE", "/api/evidence/NOPE"):
        r = client.get(path)
        assert r.status_code == 404 and "not found" in r.json()["detail"]
    assert client.get("/api/search", params={"q": "zzzz-no-match"}).json() == []
    assert client.get("/api/decisions", params={"q": "zzzz"}).json() == []
    assert ids(client.get("/api/decisions", params={"needs_review": True}).json()) == ["DEC-009", "DEC-014", "DEC-022"]
    assert ids(client.get("/api/decisions", params={"component": "CMP-OBS"}).json()) == ["DEC-031"]


def test_overview_metrics_are_derived(client):
    o = client.get("/api/overview").json()
    assert o["metrics"]["accepted"] == 3 and o["metrics"]["awaiting_review"] == 1
    assert o["metrics"]["open_reviews"] == 2 and o["metrics"]["contested"] == 0
    client.post("/api/decisions/DEC-009/review", json={"action": "mark_contested", "actor": "Reviewer", "reason": "Contest it now."})
    o = client.get("/api/overview").json()
    assert o["metrics"]["contested"] == 1 and o["metrics"]["accepted"] == 2
    assert o["activity"][0]["kind"] == "state_event" and o["activity"][0]["decision"]["id"] == "DEC-009"


def test_serves_built_frontend_on_same_port(db_path, tmp_path, monkeypatch):
    """One-port mode: static files, SPA fallback, API 404s stay JSON, no path escape."""
    import backend.api.app as app_module
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<div id=root>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("nope")
    monkeypatch.setattr(app_module, "FRONTEND_DIST", dist)
    with TestClient(app_module.create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert c.get("/assets/app.js").text == "console.log(1)"
        assert c.get("/decisions/DEC-014").text == "<div id=root>"
        assert c.get("/..%2Fsecret.txt").text == "<div id=root>"
        missing = c.get("/api/nope")
        assert missing.status_code == 404 and missing.json() == {"detail": "Not found"}
        assert c.get("/api/health").json()["ok"] is True
