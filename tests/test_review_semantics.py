"""Regression tests for review semantics, supersession impact and knowledge time.

Each test runs on its own temporary .rl store; the demo store is never touched.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.database.connection import Graph
from backend.seed.seed import create_node, create_rel


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "test.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


def act(c, dec, action, reason="Reviewed with the team.", **extra):
    return c.post(f"/api/decisions/{dec}/review", json={"action": action, "actor": "Test Reviewer", "reason": reason, **extra})


def ack(c, dec, ev, reason="Read the postmortem."):
    return c.post(f"/api/decisions/{dec}/evidence/{ev}/acknowledge", json={"actor": "Test Reviewer", "reason": reason})


def add_proposal(db_path, dec_id: str, target: str, title: str, at: str = "2026-11-01T09:00:00Z") -> None:
    """Add a proposed decision that would supersede ``target`` (app must be stopped)."""
    g = Graph(db_path)
    try:
        def write(g):
            create_node(g, "Decision", {"id": dec_id, "title": title, "summary": title, "rationale": title, "owner": "Test",
                                        "status": "proposed", "status_changed_at": at, "created_at": at})
            seq = g.one("MATCH (e:StateEvent) RETURN max(e.seq) AS s")["s"] + 1
            create_node(g, "StateEvent", {"id": f"SE-{seq:04d}", "seq": seq, "to_state": "proposed", "effective_at": at,
                                          "recorded_at": at, "actor": "Test", "reason": "Drafted.", "origin": "seed"})
            create_rel(g, "Decision", dec_id, "HAS_STATE_EVENT", "StateEvent", f"SE-{seq:04d}")
            create_rel(g, "Decision", dec_id, "SUPERSEDES", "Decision", target,
                       {"state": "proposed", "proposed_at": at, "rationale": f"{dec_id} replaces {target}."})
        g.transaction(write)
    finally:
        g.close()


# ------------------------------------------------- A. existing decision under review
def test_a_existing_decision_under_review_is_not_a_proposal(client):
    d = client.get("/api/decisions/DEC-009").json()
    assert d["decision"]["status"] == "accepted" and d["review_role"] == "existing"

    r = act(client, "DEC-009", "keep_under_review", "Incident needs a closer look.")
    assert r.status_code == 200 and r.json()["decision"]["status"] == "under_review"

    d = client.get("/api/decisions/DEC-009").json()
    assert d["review_role"] == "existing"
    assert set(d["available_actions"]) == {"keep_under_review", "mark_contested", "reaffirm"}
    assert "not a proposal" in d["unavailable_actions"]["accept_proposal"]
    for action in ("accept_proposal", "reject_proposal"):
        r = act(client, "DEC-009", action)
        assert r.status_code == 409 and "not a proposal" in r.json()["detail"]

    item = next(i for i in client.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009")
    assert item["kind"] == "reconsideration" and item["proposals"] == []
    assert {"contradicting_evidence", "status_under_review"} <= set(item["reasons"])
    ev09 = next(c for c in item["challenges"] if c["evidence"]["id"] == "EV-09")
    assert ev09["unreviewed"] and ev09["acknowledgement"]["state"] == "unreviewed"
    assert "DEC-009" in {d["id"] for d in client.get("/api/decisions", params={"needs_review": True}).json()}


def test_tension_between_contradicting_and_qualifying_evidence_is_explained(client):
    item = next(i for i in client.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009")
    assert "EV-09 contradicts it" in item["explanation"] and "EV-10 only qualifies it" in item["explanation"]


# ------------------------------------------------- B. proposal review
def test_b_proposal_acceptance_preserves_transition_history(client):
    p = client.get("/api/decisions/DEC-022").json()
    assert p["review_role"] == "proposal"
    assert set(p["available_actions"]) == {"accept_proposal", "reject_proposal", "keep_under_review"}
    edge = p["supersessions"]["outgoing"][0]["edge"]
    original_rationale = edge["rationale"]
    assert edge["state"] == "proposed" and "not approved" not in original_rationale.lower()

    r = act(client, "DEC-022", "accept_proposal", "EU launch needs multi-region IDs.")
    assert r.status_code == 200
    [transition] = r.json()["review_events"]
    assert (transition["kind"], transition["from_state"], transition["to_state"]) == ("supersession", "proposed", "approved")
    assert (transition["edge_from"], transition["edge_to"], transition["actor"]) == ("DEC-022", "DEC-014", "Test Reviewer")

    p = client.get("/api/decisions/DEC-022").json()
    edge = p["supersessions"]["outgoing"][0]["edge"]
    assert edge["state"] == "approved" and edge["rationale"] == original_rationale
    assert edge["decided_by"] == "Test Reviewer" and edge["decision_reason"] == "EU launch needs multi-region IDs."
    assert p["review_role"] == "existing"  # an approved supersession no longer makes it a proposal
    assert "accept_proposal" not in p["available_actions"]
    # The edge's current state equals the latest transition in its event history.
    history = [e for e in client.get("/api/decisions/DEC-014").json()["review_events"] if e["kind"] == "supersession"]
    assert [(e.get("from_state"), e["to_state"]) for e in history] == [(None, "proposed"), ("proposed", "approved")]
    assert history[-1]["to_state"] == edge["state"]


def test_proposal_rejection_records_transition(client):
    r = act(client, "DEC-022", "reject_proposal", "Obfuscation fixes URL exposure.")
    assert r.json()["review_events"][0]["to_state"] == "rejected"
    edge = client.get("/api/decisions/DEC-014").json()["supersessions"]["incoming"][0]["edge"]
    assert edge["state"] == "rejected" and edge["proposed_at"] == "2026-10-06T09:30:00Z"


# ------------------------------------------------- C / DT-19. orphaned and competing proposals
def test_c_competing_proposal_becomes_orphaned_not_lost(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)):
        pass  # seed
    add_proposal(db_path, "DEC-023", "DEC-014", "Use ULIDs for billing identifiers")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        item = next(i for i in c.get("/api/reviews").json() if i["decision"]["id"] == "DEC-014")
        assert sorted(p["decision"]["id"] for p in item["proposals"]) == ["DEC-022", "DEC-023"]
        assert "compete" in item["explanation"]

        assert act(c, "DEC-022", "accept_proposal").status_code == 200
        items = {i["decision"]["id"]: i for i in c.get("/api/reviews").json()}
        orphan = items["DEC-023"]
        assert orphan["kind"] == "orphaned_proposal" and orphan["reasons"] == ["orphaned_proposal"]
        assert "superseded by DEC-022" in orphan["explanation"]
        assert orphan["orphaned_targets"][0]["edge"]["state"] == "proposed"  # relationship kept

        d = c.get("/api/decisions/DEC-023").json()
        assert d["review_role"] == "proposal" and "accept_proposal" not in d["available_actions"]
        r = act(c, "DEC-023", "accept_proposal")
        assert r.status_code == 409 and "already superseded" in r.json()["detail"]
        assert act(c, "DEC-023", "reject_proposal", "Superseded by the UUIDv7 decision.").status_code == 200
        assert "DEC-023" not in {i["decision"]["id"] for i in c.get("/api/reviews").json()}
        assert c.get("/api/decisions/DEC-023").json()["supersessions"]["outgoing"][0]["edge"]["state"] == "rejected"


# ------------------------------------------------- D. superseded dependency impact
def test_d_work_still_depending_on_superseded_decision(client):
    seeded = client.get("/api/reassessment").json()
    assert [x["id"] for x in seeded["items"]] == ["ISS-398@DEC-003"]  # stale TTL work from the seed

    assert act(client, "DEC-022", "accept_proposal").status_code == 200
    r = client.get("/api/reassessment", params={"decision_id": "DEC-014"}).json()
    assert [x["issue"]["id"] for x in r["items"]] == ["ISS-412", "ISS-420"]
    by = {x["issue"]["id"]: x for x in r["items"]}
    assert by["ISS-412"]["successor"]["id"] == "DEC-022" and by["ISS-412"]["old_decision"]["id"] == "DEC-014"
    assert [p["id"] for p in by["ISS-412"]["pull_requests"]] == ["PR-1187"]
    assert by["ISS-412"]["component"]["id"] == "CMP-LEDGER"
    assert "ISS-412 still depends on DEC-014, which was superseded by DEC-022" in by["ISS-412"]["explanation"]
    assert [x["issue"]["id"] for x in r["historical"]] == ["ISS-418"]  # closed work is not active work
    everything = str(client.get("/api/reassessment").json())
    assert "DEC-031" not in everything and "ISS-405" not in everything


def test_d_variable_depth_chain_and_no_duplicates(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-022", "accept_proposal").status_code == 200
    add_proposal(db_path, "DEC-040", "DEC-022", "Federated identifier service")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        # Proposed edges never count: DEC-022 is still the successor.
        assert {x["successor"]["id"] for x in c.get("/api/reassessment", params={"decision_id": "DEC-014"}).json()["items"]} == {"DEC-022"}
        assert act(c, "DEC-040", "accept_proposal").status_code == 200
        r = c.get("/api/reassessment").json()
        ids = [x["id"] for x in r["items"]]
        assert len(ids) == len(set(ids))
        by = {x["id"]: x for x in r["items"]}
        deep = by["ISS-412@DEC-014"]
        assert deep["successor"]["id"] == "DEC-040" and deep["depth"] == 2
        assert [d["id"] for d in deep["chain"]] == ["DEC-014", "DEC-022", "DEC-040"]
        assert "via DEC-022" in deep["explanation"]
        assert by["ISS-447@DEC-022"]["depth"] == 1
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-040"


# ------------------------------------------------- E. evidence acknowledgement
def test_e_acknowledgement_is_explicit(client):
    act(client, "DEC-009", "keep_under_review", "Incident needs a closer look.")
    item = next(i for i in client.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009")
    assert next(c for c in item["challenges"] if c["evidence"]["id"] == "EV-09")["acknowledgement"]["state"] == "unreviewed"

    r = ack(client, "DEC-009", "EV-09")
    assert r.status_code == 200
    [event] = r.json()["review_events"]
    assert (event["kind"], event["evidence_id"], event["claim_id"]) == ("acknowledgement", "EV-09", "CLM-009-1")
    assert ack(client, "DEC-009", "EV-09").status_code == 409  # not twice
    assert ack(client, "DEC-009", "EV-01").status_code == 404  # EV-01 does not challenge DEC-009

    item = next(i for i in client.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009")
    state = next(c for c in item["challenges"] if c["evidence"]["id"] == "EV-09")["acknowledgement"]
    assert state["state"] == "unresolved" and state["reviewed_by"] == "Test Reviewer"  # still under review
    assert "contradicting_evidence" not in item["reasons"] and "status_under_review" in item["reasons"]

    assert act(client, "DEC-009", "reaffirm", "Fallback bounds staleness.").status_code == 200
    d = client.get("/api/decisions/DEC-009").json()
    link = next(e for c in d["claims"] for e in c["evidence"] if e["id"] == "EV-09")
    assert link["acknowledgement"]["reviewed_by"] == "Test Reviewer"
    assert [e["evidence_id"] for e in d["review_events"] if e["kind"] == "acknowledgement"] == ["EV-09"]  # event kept


def test_status_change_does_not_acknowledge_evidence(client):
    act(client, "DEC-009", "mark_contested", "Contest the staleness claim.")
    act(client, "DEC-009", "keep_under_review", "Still investigating.")
    d = client.get("/api/decisions/DEC-009").json()
    link = next(e for c in d["claims"] for e in c["evidence"] if e["id"] == "EV-09")
    assert link["acknowledgement"] is None
    assert "contradicting_evidence" in d["review"]["reasons"]


# ------------------------------------------------- F. historical knowledge
def test_f_known_as_of_uses_recording_time(client):
    ev = next(e for c in client.get("/api/decisions/DEC-003").json()["claims"] for e in c["evidence"] if e["id"] == "EV-12")
    assert ev["observed_at"].startswith("2026-01") and ev["recorded_at"].startswith("2026-02")

    def known(as_of):
        return [e["id"] for e in client.get("/api/decisions/DEC-003/state", params={"as_of": as_of}).json()["evidence_known"]]
    assert "EV-12" not in known("2026-01-20")  # the tickets happened, but nobody had written them up
    assert "EV-12" in known("2026-02-10")

    def challenges(as_of):
        tl = client.get("/api/history", params={"as_of": as_of}).json()
        return next(d for d in tl["decisions"] if d["decision_id"] == "DEC-003")["challenges_known"]
    assert challenges("2026-01-20") == [] and challenges("2026-02-10") == ["EV-12"]
    # Incident on 19 Nov, postmortem on 21 Nov.
    tl = client.get("/api/history", params={"as_of": "2026-11-20"}).json()
    assert next(d for d in tl["decisions"] if d["decision_id"] == "DEC-009")["contradictions_known"] == 0


# ------------------------------------------------- G. review reason validation
@pytest.mark.parametrize("reason", ["", "    ", "\n\t  \n", " ab  "])
def test_g_blank_or_short_reasons_rejected(client, reason):
    assert act(client, "DEC-009", "mark_contested", reason).status_code == 422
    assert ack(client, "DEC-009", "EV-09", reason).status_code == 422


def test_g_valid_reason_is_stripped_and_accepted(client):
    r = act(client, "DEC-009", "mark_contested", "   Incident contradicts the claim.   ")
    assert r.status_code == 200 and r.json()["events"][0]["reason"] == "Incident contradicts the claim."
    assert client.post("/api/decisions/DEC-009/review",
                       json={"action": "keep_under_review", "actor": "   ", "reason": "Valid reason."}).status_code == 422


# ------------------------------------------------- H. persistence
def test_h_events_edges_and_acknowledgements_persist(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-022", "accept_proposal").status_code == 200
        assert ack(c, "DEC-009", "EV-09").status_code == 200
        before = c.get("/api/history").json()
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert c.get("/api/decisions/DEC-014").json()["decision"]["status"] == "superseded"
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["incoming"][0]["edge"]["state"] == "approved"
        link = next(e for cl in c.get("/api/decisions/DEC-009").json()["claims"] for e in cl["evidence"] if e["id"] == "EV-09")
        assert link["acknowledgement"]["reviewed_by"] == "Test Reviewer"
        after = c.get("/api/history").json()
        assert after["events"] == before["events"] and after["review_events"] == before["review_events"]
        assert [x["issue"]["id"] for x in c.get("/api/reassessment", params={"decision_id": "DEC-014"}).json()["items"]] == ["ISS-412", "ISS-420"]


# ------------------------------------------------- upgrading an older store
def test_upgrade_keeps_an_older_store_working(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)):
        pass
    g = Graph(db_path)  # make it look like a store seeded before recorded_at / ReviewEvent existed
    try:
        g.query("MATCH (e:Evidence) REMOVE e.recorded_at")
        g.query("MATCH (e:ReviewEvent) DETACH DELETE e")
        g.query("MATCH (i:Issue {id: 'ISS-398'}) DETACH DELETE i")  # added to the seed later
        g.query("MATCH (m:Migration) DELETE m")  # older stores predate the upgrade marker
    finally:
        g.close()
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        ev = next(e for cl in c.get("/api/decisions/DEC-009").json()["claims"] for e in cl["evidence"] if e["id"] == "EV-09")
        assert ev["recorded_at"] == "2026-11-21T15:00:00Z"
        transitions = [e for e in c.get("/api/decisions/DEC-003").json()["review_events"] if e["kind"] == "supersession"]
        assert [(e.get("from_state"), e["to_state"]) for e in transitions] == [(None, "proposed"), ("proposed", "approved")]
        assert c.get("/api/health").json()["counts"]["ReviewEvent"] == 3
        rels = {(r["type"], r["other"]["id"]) for r in c.get("/api/nodes/ISS-398").json()["relationships"]}
        assert rels == {("DEPENDS_ON", "DEC-003"), ("IN_COMPONENT", "CMP-CACHE")}
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:  # idempotent
        counts = c.get("/api/health").json()["counts"]
        assert (counts["ReviewEvent"], counts["Issue"]) == (3, 8)
