"""v2.1 second fix pass: regression tests for N1-N8 and the partially fixed F-items.
Every test runs on a temporary store; none touches data/."""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.config import ConfigError, load_freshness_policy
from backend.services.review import is_assessment
from tests.test_integrity import ACTOR, cypher, seeded
from tests.test_review_semantics import act, add_proposal


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "fixpass.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


def queue(c):
    return c.get("/api/reviews").json()


def schedule(c, did, day):
    return c.post(f"/api/decisions/{did}/stewardship", json={"actor": ACTOR, "next_review_at": day})


def add_decision(db_path, did, status="accepted", next_review_at=None):
    cypher(db_path, "CREATE (:Decision {id: $id, title: $id, summary: 's', rationale: 'r', status: $status, "
                    "created_at: '2026-01-01T00:00:00Z', status_changed_at: '2026-01-01T00:00:00Z', next_review_at: $nr})",
           {"id": did, "status": status, "nr": next_review_at})


# ---------------------------------------------------------------- N8: deferral of an accepted decision
def test_deferring_an_accepted_decision_keeps_it_an_existing_decision(client, clock):
    before = client.get("/api/decisions/DEC-014").json()["stewardship"]["last_assessed"]
    assert act(client, "DEC-014", "keep_under_review", "Need the RFC numbers first.").status_code == 200
    d = client.get("/api/decisions/DEC-014").json()
    assert d["decision"]["status"] == "under_review" and d["review_role"] == "existing"  # in force, not a proposal
    assert d["stewardship"]["last_assessed"] == before  # F7: a deferral is not an assessment
    assert client.get("/api/decisions/DEC-022").json()["review_role"] == "proposal"


# ---------------------------------------------------------------- N1: malformed records never 500
TRIGGERS = {
    "edge_without_proposed_at": ["MATCH ()-[s:SUPERSEDES]->(:Decision {id:'DEC-014'}) REMOVE s.proposed_at"],
    "state_event_without_effective_at": ["MATCH (e:StateEvent {id:'SE-0007'}) REMOVE e.effective_at"],
    "contradiction_without_recorded_at": ["MATCH (e:Evidence {id:'EV-04'})-[:FROM_SOURCE]->(s:Source) "
                                          "REMOVE e.recorded_at, s.published_at"],
    "decision_without_timestamps": ["MATCH (d:Decision {id:'DEC-031'}) REMOVE d.created_at, d.status_changed_at"],
    "source_without_kind": ["MATCH (s:Source {id:'SRC-BENCH-0310'}) REMOVE s.kind"],
    "integer_observed_at": ["MATCH (e:Evidence {id:'EV-02'}) SET e.observed_at = 20260101"],
}
DEGRADING = {"edge_without_proposed_at", "state_event_without_effective_at", "contradiction_without_recorded_at",
             "decision_without_timestamps"}


@pytest.mark.parametrize("trigger", sorted(TRIGGERS))
def test_one_malformed_record_does_not_break_the_main_screens(db_path, clock, trigger):
    seeded(db_path)
    for q in TRIGGERS[trigger]:
        cypher(db_path, q)
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True), raise_server_exceptions=False) as c:
        urls = ["/api/overview", "/api/reviews", "/api/decisions", "/api/history", "/api/sources/SRC-BENCH-0310",
                "/api/sources/SRC-RFC-022", "/api/reassessment"]
        urls += [f"/api/decisions/{d}{tail}" for d in ("DEC-003", "DEC-009", "DEC-014", "DEC-022", "DEC-031")
                 for tail in ("", "/graph", "/impact")]
        bad = {u: r.status_code for u in urls if (r := c.get(u)).status_code != 200}
        assert not bad, bad
        health = c.get("/api/health").json()["integrity"]
        if trigger in DEGRADING:
            assert health["ok"] is False and health["errors"] >= 1
        else:
            assert health["warnings"] >= 1  # visible, though the page answer is still honest ("age unknown", "no policy")


def test_integer_observed_at_is_shown_as_unknown_age(db_path, clock):
    seeded(db_path)
    cypher(db_path, TRIGGERS["integer_observed_at"][0])
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        ev = next(e for cl in c.get("/api/decisions/DEC-014").json()["claims"] for e in cl["evidence"] if e["id"] == "EV-02")
        assert ev["freshness"]["state"] == "unknown" and ev["observed_at"] == "20260101"


# ---------------------------------------------------------------- F19: queue urgency order
def test_queue_order_follows_urgency_then_earliest_date(db_path, clock):
    seeded(db_path)
    add_decision(db_path, "DEC-070", next_review_at="2026-12-01T00:00:00Z")  # overdue
    add_decision(db_path, "DEC-065", next_review_at="2026-12-11T00:00:00Z")  # due today
    add_decision(db_path, "DEC-063", next_review_at="2026-12-12T00:00:00Z")  # due soon
    add_decision(db_path, "DEC-064", next_review_at="2026-12-20T00:00:00Z")  # due soon, later
    add_decision(db_path, "DEC-071", status="under_review")
    add_decision(db_path, "DEC-073", status="proposed")
    cypher(db_path, "MATCH (a:Decision {id:'DEC-073'}), (b:Decision {id:'DEC-003'}) "
                    "CREATE (a)-[:SUPERSEDES {state:'proposed', proposed_at:'2026-11-01T00:00:00Z'}]->(b)")  # orphaned
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        q = queue(c)
        lead = [(i["decision"]["id"], i["lead_reason"]) for i in q]
        assert lead[0] == ("DEC-070", "review_overdue")
        assert [d for d, _ in lead[1:3]] and {r for _, r in lead[1:3]} == {"contradicting_evidence"}
        assert lead[3:] == [("DEC-065", "review_due_today"), ("DEC-063", "review_due_soon"), ("DEC-064", "review_due_soon"),
                            ("DEC-073", "orphaned_proposal"), ("DEC-071", "status_under_review")]
        assert [i["priority"] for i in q] == sorted(i["priority"] for i in q)
        assert queue(c) == q  # deterministic
        dec014 = next(i for i in q if i["decision"]["id"] == "DEC-014")
        assert {"competing_proposal", "contradicting_evidence", "evidence_freshness"} <= set(dec014["reasons"])


# ---------------------------------------------------------------- N3: invalid successors
def test_invalid_successors_are_integrity_errors_and_never_in_force(db_path, clock):
    seeded(db_path)
    add_decision(db_path, "DEC-061", status="rejected")
    add_decision(db_path, "DEC-062", status="proposed")
    cypher(db_path, "MATCH (a:Decision {id:'DEC-061'}), (b:Decision {id:'DEC-031'}) SET b.status = 'superseded' "
                    "CREATE (a)-[:SUPERSEDES {state:'approved', proposed_at:'2026-11-01T00:00:00Z', decided_at:'2026-11-02T00:00:00Z'}]->(b)")
    cypher(db_path, "MATCH (a:Decision {id:'DEC-062'}), (b:Decision {id:'DEC-009'}) SET b.status = 'superseded' "
                    "CREATE (a)-[:SUPERSEDES {state:'approved', proposed_at:'2026-11-01T00:00:00Z', decided_at:'2026-11-02T00:00:00Z'}]->(b)")
    cypher(db_path, "MATCH (a:Decision {id:'DEC-022'}) CREATE (a)-[:SUPERSEDES {state:'bogus', proposed_at:'2026-11-01T00:00:00Z'}]->(a)")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        report = c.get("/api/integrity").json()
        found = {(p["kind"], tuple(p["entities"])) for p in report["problems"] if p["severity"] == "error"}
        assert ("approved_successor_not_in_force", ("DEC-061", "DEC-031")) in found
        assert ("approved_successor_not_in_force", ("DEC-062", "DEC-009")) in found
        assert ("invalid_edge_state", ("DEC-022", "DEC-022")) in found and ("self_supersession", ("DEC-022",)) in found
        assert report["ok"] is False
        for did in ("DEC-003", "DEC-009", "DEC-031"):
            assert c.get(f"/api/decisions/{did}").json()["supersessions"]["in_force"] is None
        r = c.get("/api/reassessment").json()
        assert not any(x["successor"]["id"] in ("DEC-061", "DEC-062") for x in r["items"])


def test_clean_seed_has_no_integrity_problems(client):
    report = client.get("/api/integrity").json()
    assert report["ok"] and report["errors"] == 0 and report["warnings"] == 0, report["problems"]


# ---------------------------------------------------------------- N2: a proposal's own schedule and contradictions
def test_overdue_proposal_review_surfaces_on_the_target_item(client, clock):
    assert schedule(client, "DEC-022", "2026-12-12").status_code == 200
    clock.set("2026-12-20T09:00:00Z")
    assert client.get("/api/decisions/DEC-022").json()["stewardship"]["schedule"] == "overdue"
    q = queue(client)
    item = next(i for i in q if i["decision"]["id"] == "DEC-014")
    assert "proposal_review_overdue" in item["reasons"] and item["lead_reason"] in ("review_overdue", "proposal_review_overdue")
    assert "DEC-022" in item["explanation"] and "scheduled review" in item["explanation"]
    p = next(p for p in item["proposals"] if p["decision"]["id"] == "DEC-022")
    assert p["stewardship"]["schedule"] == "overdue"
    assert not any(i["decision"]["id"] == "DEC-022" for i in q)  # no duplicate item
    assert client.get("/api/decisions/DEC-022").json()["decision"]["status"] == "under_review"  # still a proposal


def test_proposal_contradiction_surfaces_on_the_target_item(db_path, clock):
    seeded(db_path)
    cypher(db_path, "MATCH (e:Evidence {id:'EV-04'}), (c:Claim)-[:INFORMS]->(:Decision {id:'DEC-022'}) "
                    "WITH e, c LIMIT 1 CREATE (e)-[:CONTRADICTS {rationale:'t'}]->(c) SET e.recorded_at = '2026-12-01T00:00:00Z'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        item = next(i for i in queue(c) if i["decision"]["id"] == "DEC-014")
        assert "proposal_contradiction" in item["reasons"]
        assert next(p for p in item["proposals"] if p["decision"]["id"] == "DEC-022")["open_contradictions"] == ["EV-04"]


# ---------------------------------------------------------------- F17: approver without decided_at
def test_approver_is_unknown_when_the_edge_has_no_decided_at(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (:Decision {id:'DEC-009'})-[s:SUPERSEDES]->(:Decision {id:'DEC-003'}) REMOVE s.decided_at")
    cypher(db_path, "MATCH (e:ReviewEvent {kind:'supersession'}) SET e.origin = 'migration'")
    cypher(db_path, "MATCH (:Decision {id:'DEC-003'})-[:HAS_STATE_EVENT]->(e:StateEvent {to_state:'superseded'}) "
                    "SET e.actor = 'Someone Unrelated', e.effective_at = '2025-01-01T00:00:00Z'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        t = c.get("/api/decisions/DEC-009").json()["lineage"]["transitions"][0]
        assert t["approved_by"] == {"name": None, "basis": "unknown", "event_id": None}


# ---------------------------------------------------------------- F11: same-day assessment before scheduling
def test_assessment_before_scheduling_does_not_complete_the_review(client, clock):
    clock.set("2026-12-11T08:00:00Z")
    assert act(client, "DEC-031", "reaffirm", "Checked this morning.").status_code == 200
    clock.set("2026-12-11T09:00:00Z")
    assert schedule(client, "DEC-031", "2026-12-11").status_code == 200
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "due_today"
    clock.set("2026-12-11T10:00:00Z")
    assert act(client, "DEC-031", "reaffirm", "Reviewed as scheduled.").status_code == 200
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "done"


# ---------------------------------------------------------------- N4: composite reads are consistent
def test_concurrent_detail_reads_never_mix_before_and_after(client):
    stop, bad, seen = threading.Event(), [], [0]

    def reader():
        while not stop.is_set():
            d = client.get("/api/decisions/DEC-014").json()
            approved = any(s["edge"]["state"] == "approved" for s in d["supersessions"]["incoming"])
            if approved != (d["decision"]["status"] == "superseded"):
                bad.append(d["decision"]["status"])
            seen[0] += 1

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
        for _ in range(5):
            client.get("/api/decisions/DEC-014")
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert seen[0] > 0 and bad == []


# ---------------------------------------------------------------- N5: migration never resurrects or crashes
def test_deleted_demo_issue_is_not_resurrected(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (i:Issue {id:'ISS-398'}) DETACH DELETE i")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert c.get("/api/nodes/ISS-398").status_code == 404


def test_store_without_the_issue_decision_starts_and_reports_it(db_path):
    seeded(db_path)
    # a store from before the marker existed, which also lost DEC-003 (and so ISS-398)
    cypher(db_path, "MATCH (m:Migration) DELETE m")
    cypher(db_path, "MATCH (i:Issue {id:'ISS-398'}) DETACH DELETE i")
    cypher(db_path, "MATCH (d:Decision {id:'DEC-003'}) DETACH DELETE d")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        kinds = {(p["kind"], tuple(p["entities"])) for p in c.get("/api/integrity").json()["problems"]}
        assert ("seed_issue_skipped", ("ISS-398",)) in kinds
        assert c.get("/api/nodes/ISS-398").status_code == 404


def test_pre_marker_store_gets_missing_demo_issues_once(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (m:Migration) DELETE m")
    cypher(db_path, "MATCH (i:Issue {id:'ISS-398'}) DETACH DELETE i")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert c.get("/api/nodes/ISS-398").status_code == 200
        assert "Migration" not in c.get("/api/health").json()["counts"]


# ---------------------------------------------------------------- P3-3 / P3-4 / P3-5 / P3-6 / P3-7
def test_superseded_and_stale_evidence_keeps_both_labels(client, clock):
    assert client.post("/api/evidence/EV-02/supersede", json={"actor": ACTOR, "reason": "Re-run planned."}).status_code == 200
    c = [c for c in client.get("/api/decisions/DEC-014").json()["stewardship"]["evidence_concerns"] if c["evidence_id"] == "EV-02"]
    assert [x["kind"] for x in c] == ["superseded"] and c[0]["also_stale"] is True


def test_lineage_lists_rejected_and_orphaned_proposals(db_path, clock):
    seeded(db_path)
    add_proposal(db_path, "DEC-060", "DEC-014", "Competing replacement")
    add_proposal(db_path, "DEC-081", "DEC-014", "Another replacement")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-081", "reject_proposal", "Not this one.").status_code == 200
        assert act(c, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
        l = c.get("/api/decisions/DEC-014").json()["lineage"]
        assert [(r["from"], r["to"]) for r in l["rejected"]] == [("DEC-081", "DEC-014")]
        pending = {(p["from"], p["to"]): p for p in l["pending"]}
        assert pending[("DEC-060", "DEC-014")]["orphaned"] is True
        assert [d["id"] for d in l["decisions"]] == ["DEC-014", "DEC-022"]  # approved ordering unchanged


@pytest.mark.parametrize("raw, words", [
    ('{"benchmark": {"review_after_days": "90"}}', "valid integer"),
    ('{"benchmark": {"review_after_days": true}}', "valid integer"),
    ('{"benchmark": {"warn_days": "5"}}', "valid integer"),
    ('{"Benchmark": {"review_after_days": 90}, "benchmark": {"review_after_days": 60}}', "twice"),
])
def test_freshness_config_is_strict(raw, words):
    with pytest.raises(ConfigError, match=words):
        load_freshness_policy(raw)


def test_migration_state_events_are_not_assessments():
    e = {"from_state": "proposed", "to_state": "accepted", "effective_at": "2026-01-01T00:00:00Z"}
    assert is_assessment(e) and not is_assessment({**e, "origin": "migration"}) and not is_assessment({**e, "effective_at": None})


def test_long_lineage_says_it_was_truncated(db_path):
    seeded(db_path)
    ids = [f"DEC-{100 + n}" for n in range(14)]
    for n, did in enumerate(ids):
        add_decision(db_path, did, status="accepted" if n == len(ids) - 1 else "superseded")
    for newer, older in zip(ids[1:], ids):
        cypher(db_path, "MATCH (a:Decision {id:$a}), (b:Decision {id:$b}) CREATE (a)-[:SUPERSEDES {state:'approved', "
                        "proposed_at:'2026-01-01T00:00:00Z', decided_at:'2026-01-02T00:00:00Z'}]->(b)", {"a": newer, "b": older})
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        long = c.get(f"/api/decisions/{ids[0]}").json()["lineage"]
        assert any(p["kind"] == "truncated" for p in long["integrity"]) and len(long["decisions"]) == 12
        short = c.get("/api/decisions/DEC-009").json()["lineage"]
        assert not any(p["kind"] == "truncated" for p in short["integrity"])


@pytest.mark.parametrize("status", ["under_review", "contested"])
def test_successor_never_accepted_is_not_in_force_whatever_its_status(db_path, clock, status):
    """N3 follow-up: a corrupted approved edge from a decision that was never accepted (still
    under_review, or contested) must not make it the decision in force."""
    seeded(db_path)
    cypher(db_path, "MATCH (p:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(t:Decision {id:'DEC-014'}) "
                    "SET s.state = 'approved', s.decided_at = '2026-12-01T00:00:00Z', t.status = 'superseded', p.status = $st",
           {"st": status})
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        found = {(p["kind"], tuple(p["entities"])) for p in c.get("/api/integrity").json()["problems"]}
        assert ("approved_successor_not_in_force", ("DEC-022", "DEC-014")) in found
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"] is None
        assert not any(x["successor"]["id"] == "DEC-022" for x in c.get("/api/reassessment").json()["items"])


def test_deferred_accepted_successor_is_still_in_force(client, clock):
    """The stricter rule must not hide a real successor that was accepted and later deferred."""
    assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
    assert act(client, "DEC-022", "keep_under_review", "Revisit the rollout plan.").status_code == 200
    assert client.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-022"
    assert client.get("/api/integrity").json()["ok"]
