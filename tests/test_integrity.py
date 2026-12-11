"""v2.1 integrity and correctness: concurrency, rollback, assessments, rejected-proposal work,
lineage structure and approver attribution. Every test runs on a temporary store."""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.database.connection import Graph
from backend.services.explorer import topological_lineage
from backend.services.review import ReviewService
from tests.test_review_semantics import act, add_proposal

ACTOR = "Test Reviewer"


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "integrity.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


def seeded(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)):
        pass


def cypher(db_path, q: str, params: dict | None = None):
    g = Graph(db_path)
    try:
        return g.query(q, params)
    finally:
        g.close()


def race(*calls):
    """Release every call at the same instant from its own thread; return results in order."""
    barrier, out = threading.Barrier(len(calls)), [None] * len(calls)

    def run(i, fn):
        barrier.wait()
        out[i] = fn()

    threads = [threading.Thread(target=run, args=(i, fn)) for i, fn in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return out


def approved_successors(c, dec):
    return sorted(s["decision"]["id"] for s in c.get(f"/api/decisions/{dec}").json()["supersessions"]["incoming"]
                  if s["edge"]["state"] == "approved")


def state_events(c):
    return [e["id"] for e in c.get("/api/history").json()["events"]]


# ---------------------------------------------------------------- F1: competing acceptance
def test_concurrent_acceptance_of_competing_proposals_admits_one(db_path):
    seeded(db_path)
    add_proposal(db_path, "DEC-060", "DEC-014", "Competing replacement")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        before = state_events(c)
        status_before = {d: c.get(f"/api/decisions/{d}").json()["decision"]["status"] for d in ("DEC-022", "DEC-060")}
        codes = race(lambda: act(c, "DEC-022", "accept_proposal").status_code,
                     lambda: act(c, "DEC-060", "accept_proposal").status_code)
        assert sorted(codes) == [200, 409]
        winners = approved_successors(c, "DEC-014")
        assert len(winners) == 1
        loser = ({"DEC-022", "DEC-060"} - set(winners)).pop()
        assert c.get(f"/api/decisions/{loser}").json()["decision"]["status"] == status_before[loser]  # untouched
        assert c.get("/api/decisions/DEC-014").json()["decision"]["status"] == "superseded"
        # the winner's two state events only: its acceptance and DEC-014's supersession
        assert len(state_events(c)) == len(before) + 2


def test_double_submitted_acceptance_is_a_conflict(client):
    assert act(client, "DEC-022", "accept_proposal").status_code == 200
    r = act(client, "DEC-022", "accept_proposal")
    assert r.status_code == 409


def test_failed_acceptance_rolls_back_every_write(client, monkeypatch):
    before = client.get("/api/decisions/DEC-014").json()
    events_before = state_events(client)
    real = ReviewService._review_event

    def fail_on_supersession(self, ids, kind, *a, **k):
        if kind == "supersession":
            raise RuntimeError("injected failure after the state events were written")
        return real(self, ids, kind, *a, **k)

    monkeypatch.setattr(ReviewService, "_review_event", fail_on_supersession)
    with pytest.raises(RuntimeError):
        act(client, "DEC-022", "accept_proposal")
    monkeypatch.undo()
    after = client.get("/api/decisions/DEC-014").json()
    assert after["decision"]["status"] == before["decision"]["status"] == "accepted"
    assert after["supersessions"] == before["supersessions"]  # edge still proposed
    assert client.get("/api/decisions/DEC-022").json()["decision"]["status"] == "under_review"
    assert state_events(client) == events_before


def test_conditional_writes_refuse_a_stale_snapshot(db_path):
    """Defence in depth below the service: the statements themselves refuse to act on a stale read."""
    from backend.repositories.graph_repository import GraphRepository
    seeded(db_path)
    add_proposal(db_path, "DEC-060", "DEC-014", "Competing replacement")
    g = Graph(db_path)
    try:
        repo = GraphRepository(g)
        with pytest.raises(LookupError):  # DEC-014 is accepted, not proposed
            repo.append_event(decision_id="DEC-014", id="SE-9999", seq=9999, from_state="proposed", to_state="accepted",
                              effective_at="2026-12-01T00:00:00Z", recorded_at="2026-12-01T00:00:00Z", actor=ACTOR, actor_kind="human",
                              reason="stale", origin="review", action="accept_proposal")
        repo.set_supersession_state("DEC-022", "DEC-014", "proposed", "approved", "2026-12-01T00:00:00Z", ACTOR, "first",
                                  actor_kind="human", origin="review")
        with pytest.raises(LookupError):  # a second approved successor is refused
            repo.set_supersession_state("DEC-060", "DEC-014", "proposed", "approved", "2026-12-01T00:00:00Z", ACTOR, "second",
                                      actor_kind="human", origin="review")
    finally:
        g.close()


# ---------------------------------------------------------------- F2 / F3: duplicate writes
def test_concurrent_identical_owner_changes_write_one_event(client):
    codes = race(*[lambda: client.post("/api/decisions/DEC-031/stewardship",
                                       json={"actor": ACTOR, "owner": "Race Owner"}).status_code for _ in range(8)])
    assert sorted(codes) == [200] + [422] * 7
    changes = [e for e in client.get("/api/decisions/DEC-031").json()["review_events"] if e["kind"] == "metadata_change"]
    assert len(changes) == 1 and changes[0]["new_value"] == "Race Owner"


def test_failed_metadata_event_rolls_back_the_field(client, monkeypatch):
    monkeypatch.setattr(ReviewService, "_review_event", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("injected")))
    with pytest.raises(RuntimeError):
        client.post("/api/decisions/DEC-031/stewardship", json={"actor": ACTOR, "owner": "Someone Else"})
    monkeypatch.undo()
    assert client.get("/api/decisions/DEC-031").json()["decision"]["owner"] != "Someone Else"


def test_concurrent_evidence_supersession_is_409_not_500(db_path):
    seeded(db_path)
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True), raise_server_exceptions=False) as c:
        codes = race(*[lambda: c.post("/api/evidence/EV-02/supersede",
                                      json={"actor": ACTOR, "reason": "Replaced by a newer run."}).status_code for _ in range(8)])
        assert sorted(codes) == [200] + [409] * 7
        events = [e for e in c.get("/api/history").json()["review_events"] if e["kind"] == "evidence_supersession"]
        assert len(events) == 1


# ---------------------------------------------------------------- F7 / F14: what counts as an assessment
def test_deferral_does_not_satisfy_a_scheduled_review(client, clock):
    assert client.post("/api/decisions/DEC-031/stewardship", json={"actor": ACTOR, "next_review_at": "2026-12-20"}).status_code == 200
    clock.set("2026-12-22T10:00:00Z")
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "overdue"
    assert act(client, "DEC-031", "keep_under_review", "Need more data first.").status_code == 200
    s = client.get("/api/decisions/DEC-031").json()["stewardship"]
    assert s["schedule"] == "overdue"
    assert s["last_assessed"] is None or s["last_assessed"]["action"] != "keep_under_review"
    assert act(client, "DEC-031", "reaffirm", "Re-checked with the platform team.").status_code == 200
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "done"


def test_deferral_keeps_evidence_concerns_open(client, clock):
    d = client.get("/api/decisions/DEC-014").json()["stewardship"]
    flagged = {c["evidence_id"] for c in d["evidence_concerns"] if c["needs_review"]}
    assert flagged  # EV-02 is a stale benchmark on the seed data
    assert act(client, "DEC-014", "keep_under_review", "Will look next sprint.").status_code == 200
    after = client.get("/api/decisions/DEC-014").json()["stewardship"]
    assert {c["evidence_id"] for c in after["evidence_concerns"] if c["needs_review"]} == flagged


def test_side_effect_supersession_is_not_an_assessment(client):
    s = client.get("/api/decisions/DEC-003").json()["stewardship"]
    assert s["last_assessed"] is None or s["last_assessed"]["to_state"] != "superseded"


# ---------------------------------------------------------------- F4: work on a rejected proposal
def test_open_work_on_a_rejected_proposal_is_flagged_separately(client):
    before = client.get("/api/reassessment").json()
    assert before["rejected"] == []
    assert act(client, "DEC-022", "reject_proposal", "Cost outweighs benefit.").status_code == 200
    r = client.get("/api/reassessment").json()
    rejected = {x["issue"]["id"]: x for x in r["rejected"]}
    assert "ISS-447" in rejected and rejected["ISS-447"]["kind"] == "rejected_proposal"
    assert "DEC-014" in rejected["ISS-447"]["explanation"] and "rejected" in rejected["ISS-447"]["explanation"]
    assert "ISS-447" not in {x["issue"]["id"] for x in r["items"]}  # not presented as a supersession
    assert r["summary"]["issues"] == before["summary"]["issues"] and r["summary"]["rejected"] == len(r["rejected"])
    assert client.get("/api/decisions/DEC-022").json()["decision"]["status"] == "rejected"  # never 'superseded'
    assert client.get("/api/reassessment?decision_id=DEC-022").json()["rejected"][0]["issue"]["id"] == "ISS-447"


# ---------------------------------------------------------------- F5 / F6: lineage structure
def lineage(c, dec):
    return c.get(f"/api/decisions/{dec}").json()["lineage"]


def test_lineage_orders_by_supersession_not_creation(db_path):
    seeded(db_path)
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-022", "accept_proposal").status_code == 200
    add_proposal(db_path, "DEC-050", "DEC-022", "Long-running draft", at="2026-01-05T09:00:00Z")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-050", "accept_proposal").status_code == 200
        l = lineage(c, "DEC-014")
        assert [d["id"] for d in l["decisions"]] == ["DEC-014", "DEC-022", "DEC-050"]
        by = {d["id"]: d for d in l["decisions"]}
        assert by["DEC-050"]["replaces"] == ["DEC-022"] and by["DEC-014"]["replaced_by"] == ["DEC-022"]
        assert l["integrity"] == []


def test_merge_is_not_flattened_and_pending_is_scoped(db_path):
    seeded(db_path)
    add_proposal(db_path, "DEC-060", "DEC-031", "Merge identifiers and telemetry")
    cypher(db_path, "MATCH (a:Decision {id:'DEC-060'}),(b:Decision {id:'DEC-014'}) "
                    "CREATE (a)-[:SUPERSEDES {state:'proposed', proposed_at:'2026-11-01T09:00:00Z', rationale:'merge'}]->(b)")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-060", "accept_proposal").status_code == 200
        l = lineage(c, "DEC-031")
        by = {d["id"]: d for d in l["decisions"]}
        assert set(by) == {"DEC-014", "DEC-031", "DEC-060"}
        assert by["DEC-060"]["replaces"] == ["DEC-014", "DEC-031"]
        assert by["DEC-031"]["replaced_by"] == ["DEC-060"] and by["DEC-031"]["replaces"] == []
        assert by["DEC-014"]["replaced_by"] == ["DEC-060"]  # parallel predecessor, not DEC-031's ancestor
        assert by["DEC-014"]["on_line"] is False and by["DEC-031"]["on_line"] is True
        assert l["decisions"][-1]["id"] == "DEC-060"
        # DEC-022 -> DEC-014 is not on DEC-031's own line: not listed there
        assert all(p["to"] != "DEC-014" for p in l["pending"])


def test_branch_is_reported_as_an_integrity_problem(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (a:Decision {id:'DEC-031'}),(b:Decision {id:'DEC-003'}) "
                    "CREATE (a)-[:SUPERSEDES {state:'approved', proposed_at:'2026-04-01T00:00:00Z', decided_at:'2026-04-02T00:00:00Z'}]->(b)")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        l = lineage(c, "DEC-003")
        kinds = {p["kind"] for p in l["integrity"]}
        assert "multiple_successors" in kinds
        assert {d["id"]: d for d in l["decisions"]}["DEC-003"]["replaced_by"] == ["DEC-009", "DEC-031"]


def test_topological_lineage_detects_cycles():
    t = {("B", "A"): {"from": "B", "to": "A", "decided_at": "2026-02-01"},
         ("A", "B"): {"from": "A", "to": "B", "decided_at": "2026-03-01"},
         ("C", "B"): {"from": "C", "to": "B", "decided_at": "2026-04-01"}}
    order, problems = topological_lineage({"A", "B", "C"}, t)
    assert sorted(order) == ["A", "B", "C"] and problems[0]["kind"] == "cycle"


def test_topological_lineage_ties_break_by_approval_then_id():
    t = {("C", "A"): {"from": "C", "to": "A", "decided_at": "2026-03-01"},
         ("B", "A"): {"from": "B", "to": "A", "decided_at": "2026-02-01"}}
    assert topological_lineage({"A", "B", "C"}, t)[0] == ["A", "B", "C"]


# ---------------------------------------------------------------- F17: approver attribution
def test_approver_falls_back_to_the_state_event(client):
    t = lineage(client, "DEC-009")["transitions"][0]
    assert (t["from"], t["to"]) == ("DEC-009", "DEC-003")
    assert t["approved_by"]["name"] == "Maya Chen" and t["approved_by"]["basis"] in ("review_event", "state_event")


def test_edge_decided_by_wins_and_is_marked_as_such(client):
    assert act(client, "DEC-022", "accept_proposal").status_code == 200
    t = next(t for t in lineage(client, "DEC-014")["transitions"] if t["from"] == "DEC-022")
    assert t["approved_by"] == {"name": ACTOR, "basis": "edge", "event_id": None}


def test_migration_events_never_become_an_approver(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (e:ReviewEvent {kind:'supersession'}) SET e.actor = 'migration', e.origin = 'migration'")
    cypher(db_path, "MATCH (d:Decision {id:'DEC-003'})-[:HAS_STATE_EVENT]->(e:StateEvent {to_state:'superseded'}) "
                    "SET e.origin = 'migration'")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        t = lineage(c, "DEC-009")["transitions"][0]
        assert t["approved_by"] == {"name": None, "basis": "unknown", "event_id": None}
