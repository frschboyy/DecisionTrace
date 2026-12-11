"""Evidence freshness, evidence supersession, ownership, review scheduling and lineage.

Each test runs on its own temporary .rl store; the demo store is never touched.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.database.connection import Graph
from backend.database.migrate import upgrade
from backend.services.freshness import evidence_freshness
from tests.test_review_semantics import act, add_proposal

ACTOR = "Test Reviewer"


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "test.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


def evidence(detail, ev_id):
    return next(e for c in detail["claims"] for e in c["evidence"] if e["id"] == ev_id)


def steward(c, dec, **body):
    return c.post(f"/api/decisions/{dec}/stewardship", json={"actor": ACTOR, **body})


def queue(c):
    return {i["decision"]["id"]: i for i in c.get("/api/reviews").json()}


# ------------------------------------------------------------------ freshness
@pytest.mark.parametrize("days,state", [(100, "current"), (160, "due_soon"), (180, "stale"), (400, "stale")])
def test_freshness_thresholds_follow_policy(days, state):
    from datetime import datetime, timedelta
    now = (datetime(2026, 1, 1) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    f = evidence_freshness({"observed_at": "2026-01-01T00:00:00Z"}, "benchmark", now)
    assert f["state"] == state and f["age_days"] == days and "180-day" in f["explanation"]


def test_kinds_without_policy_are_never_flagged_for_age():
    for kind in ("adr", "postmortem", "rfc", None, "something-new"):
        f = evidence_freshness({"observed_at": "2020-01-01T00:00:00Z"}, kind, "2026-12-11T00:00:00Z")
        assert f["state"] == "no_policy" and f["due_at"] is None


def test_policy_is_configurable(monkeypatch):
    from backend import config
    monkeypatch.setattr(config, "FRESHNESS_POLICY", {"adr": {"review_after_days": 10, "warn_days": 2, "why": "test"}})
    assert evidence_freshness({"observed_at": "2026-01-01T00:00:00Z"}, "adr", "2026-02-01T00:00:00Z")["state"] == "stale"
    assert evidence_freshness({"observed_at": "2026-01-01T00:00:00Z"}, "benchmark", "2030-01-01T00:00:00Z")["state"] == "no_policy"


def test_stale_supporting_evidence_flags_but_never_invalidates(client, clock):
    d = client.get("/api/decisions/DEC-014").json()
    assert evidence(d, "EV-02")["freshness"]["state"] == "stale"  # March 2026 benchmark, 180-day policy
    assert evidence(d, "EV-01")["freshness"]["state"] == "no_policy"  # ADR text has no expiry
    concerns = d["stewardship"]["evidence_concerns"]
    stale = [c for c in concerns if c["kind"] == "stale"]
    assert [c["evidence_id"] for c in stale] == ["EV-02"] and stale[0]["needs_review"]
    assert d["decision"]["status"] == "accepted"
    assert "evidence_freshness" in queue(client)["DEC-014"]["reasons"]
    assert "EV-02" in queue(client)["DEC-014"]["explanation"]
    # an ADR-only decision is not flagged however old it is
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["evidence_concerns"] == []
    assert "DEC-031" not in queue(client)


def test_reaffirming_counts_as_assessment_but_keeps_the_flag_visible(client, clock):
    r = act(client, "DEC-014", "reaffirm", reason="Re-ran the benchmark mentally; still holds.", acknowledge_evidence=["EV-04"])
    assert r.status_code == 200, r.text
    d = client.get("/api/decisions/DEC-014").json()
    stale = [c for c in d["stewardship"]["evidence_concerns"] if c["kind"] == "stale"]
    assert stale and not stale[0]["needs_review"]
    assert "evidence_freshness" not in queue(client).get("DEC-014", {}).get("reasons", [])


# ------------------------------------------------------- evidence supersession
def test_supersede_evidence_is_explicit_audited_and_preserves_links(client):
    r = client.post("/api/evidence/EV-02/supersede", json={"actor": ACTOR, "reason": "RFC-022 re-ran the benchmark."})
    assert r.status_code == 200, r.text
    assert r.json()["evidence"].get("replacement_evidence_id") is None
    ev = r.json()["review_events"][0]
    assert ev["kind"] == "evidence_supersession" and ev["evidence_id"] == "EV-02" and ev["actor"] == ACTOR
    d = client.get("/api/decisions/DEC-014").json()
    ev02 = evidence(d, "EV-02")
    assert ev02["relation"] == "SUPPORTS" and ev02["supersession"]["reason"] == "RFC-022 re-ran the benchmark."  # link kept
    assert ev02["freshness"]["state"] == "stale"  # age is still reported separately
    assert [c["kind"] for c in d["stewardship"]["evidence_concerns"] if c["evidence_id"] == "EV-02"] == ["superseded"]
    assert d["decision"]["status"] == "accepted"
    assert any(e["id"] == ev["id"] for e in d["review_events"])
    node = client.get("/api/nodes/EV-02").json()["node"]
    assert node["supersession"]["superseded_by"] == ACTOR and node["freshness"]["state"] == "stale"


def test_supersede_evidence_validation(client):
    body = {"actor": ACTOR, "reason": "Replaced by newer data."}
    assert client.post("/api/evidence/EV-99/supersede", json=body).status_code == 404
    assert client.post("/api/evidence/EV-02/supersede", json={**body, "replacement_id": "EV-99"}).status_code == 404
    assert client.post("/api/evidence/EV-02/supersede", json={**body, "replacement_id": "EV-02"}).status_code == 422
    assert client.post("/api/evidence/EV-02/supersede", json={**body, "reason": "   "}).status_code == 422
    assert client.post("/api/evidence/EV-02/supersede", json=body).status_code == 200  # replacement is optional
    assert client.post("/api/evidence/EV-02/supersede", json=body).status_code == 409


# ------------------------------------------------- ownership and scheduling
def test_ownership_and_authorship_are_distinct(client):
    s = client.get("/api/decisions/DEC-022").json()["stewardship"]
    assert s["owner"] == "Nora Alvarez" and s["created_by"] == "Nora Alvarez"
    assert s["last_assessed"] is None  # moved to under_review only: a deferral concludes nothing (F7)
    r = steward(client, "DEC-022", owner="Architecture Lead", reason="Handover after re-org.")
    assert r.status_code == 200, r.text
    ev = r.json()["review_events"][0]
    assert (ev["kind"], ev["field"], ev["previous_value"], ev["new_value"], ev["actor"]) == \
        ("metadata_change", "owner", "Nora Alvarez", "Architecture Lead", ACTOR)
    s = client.get("/api/decisions/DEC-022").json()["stewardship"]
    assert s["owner"] == "Architecture Lead" and s["created_by"] == "Nora Alvarez"  # author unchanged


def test_review_schedule_due_soon_today_overdue_and_cleared_without_status_change(client, clock):
    before = client.get("/api/history").json()["events"]
    r = steward(client, "DEC-031", next_review_at="2026-12-20")
    assert r.status_code == 200 and r.json()["review_events"][0]["reason"] == ""  # reason optional
    assert queue(client)["DEC-031"]["reasons"] == ["review_due_soon"]
    clock.set("2026-12-20T23:30:00Z")  # due through the whole UTC day
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "due_today"
    assert queue(client)["DEC-031"]["reasons"] == ["review_due_today"]
    clock.set("2026-12-21T00:00:01Z")
    d = client.get("/api/decisions/DEC-031").json()
    assert d["stewardship"]["schedule"] == "overdue" and d["decision"]["status"] == "accepted"
    assert queue(client)["DEC-031"]["reasons"] == ["review_overdue"]
    assert client.get("/api/history").json()["events"] == before  # no status event was appended

    ev = steward(client, "DEC-031", next_review_at="2026-12-26", reason="Moved to next guild meeting.").json()["review_events"][0]
    assert ev["previous_value"] == "2026-12-20T00:00:00Z" and ev["new_value"] == "2026-12-26T00:00:00Z"
    assert queue(client)["DEC-031"]["reasons"] == ["review_due_soon"]
    steward(client, "DEC-031", next_review_at="2027-06-01")
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "scheduled"
    assert "DEC-031" not in queue(client)
    steward(client, "DEC-031", next_review_at=None)
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] is None


def test_past_review_dates_are_rejected_and_today_is_allowed(client, clock):
    r = steward(client, "DEC-031", next_review_at="2026-12-10")
    assert r.status_code == 422 and "past" in r.json()["detail"]
    assert steward(client, "DEC-031", next_review_at="2001-01-01").status_code == 422
    assert steward(client, "DEC-031", next_review_at="2026-12-11").status_code == 200
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "due_today"


def test_overdue_review_is_satisfied_by_an_assessment(client, clock):
    steward(client, "DEC-031", next_review_at="2026-12-20")
    clock.set("2026-12-22T10:00:00Z")
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "overdue"
    assert act(client, "DEC-031", "reaffirm", reason="Still the right standard.").status_code == 200
    assert client.get("/api/decisions/DEC-031").json()["stewardship"]["schedule"] == "done"
    assert "DEC-031" not in queue(client)


def test_stewardship_validation(client):
    assert steward(client, "DEC-031").status_code == 422  # nothing to change
    assert steward(client, "DEC-031", owner=None).status_code == 422
    assert steward(client, "DEC-031", owner="Priya Nair").status_code == 422  # same value
    assert steward(client, "DEC-031", next_review_at="not-a-date").status_code == 422
    assert steward(client, "DEC-003", next_review_at="2027-01-01").status_code == 409  # superseded
    assert steward(client, "DEC-003", owner="Billing team").status_code == 200  # ownership is still editable
    assert steward(client, "DEC-404", owner="Someone").status_code == 404


def test_decision_without_owner_or_reliable_author_still_works(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)):
        pass
    g = Graph(db_path)
    try:
        g.query("CREATE (:Decision {id: 'DEC-090', title: 'Legacy', summary: 'Legacy', rationale: 'Legacy', status: 'accepted', "
                "status_changed_at: '2025-01-01T00:00:00Z', created_at: '2025-01-01T00:00:00Z'})")
    finally:
        g.close()
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        d = c.get("/api/decisions/DEC-090")
        assert d.status_code == 200, d.text
        s = d.json()["stewardship"]
        assert s["owner"] is None and s["created_by"] is None and s["last_assessed"] is None
        assert c.get("/api/decisions").status_code == 200 and c.get("/api/reviews").status_code == 200
        assert steward(c, "DEC-090", owner="Platform team").status_code == 200


# ------------------------------------------------------------------ lineage
def test_lineage_of_a_superseded_decision(client):
    lin = client.get("/api/decisions/DEC-003").json()["lineage"]
    assert [d["id"] for d in lin["decisions"]] == ["DEC-003", "DEC-009"]
    t = lin["transitions"][0]
    assert (t["from"], t["to"], t["state"]) == ("DEC-009", "DEC-003", "approved") and "support tickets" in t["rationale"]
    dec003 = lin["decisions"][0]
    assert {"id": "EV-12", "relation": "CONTRADICTS"} in dec003["evidence"] and dec003["open_issues"] == ["ISS-398"]
    assert client.get("/api/decisions/DEC-009").json()["lineage"]["decisions"] == lin["decisions"]


def test_lineage_shows_proposals_as_pending_until_accepted(client):
    lin = client.get("/api/decisions/DEC-014").json()["lineage"]
    assert [d["id"] for d in lin["decisions"]] == ["DEC-014"] and lin["transitions"] == []
    assert [(p["from"], p["to"]) for p in lin["pending"]] == [("DEC-022", "DEC-014")]


def test_multi_hop_lineage(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-022", "accept_proposal").status_code == 200
    add_proposal(db_path, "DEC-050", "DEC-022", "Third-generation IDs")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert act(c, "DEC-050", "accept_proposal").status_code == 200
        lin = c.get("/api/decisions/DEC-014").json()["lineage"]
        assert [d["id"] for d in lin["decisions"]] == ["DEC-014", "DEC-022", "DEC-050"]
        assert [(t["from"], t["to"]) for t in lin["transitions"]] == [("DEC-022", "DEC-014"), ("DEC-050", "DEC-022")]
        assert all(t["decided_by"] == "Test Reviewer" for t in lin["transitions"])
        # superseded-decision impact still follows the chain to the decision now in force
        items = c.get("/api/reassessment").json()["items"]
        iss412 = next(i for i in items if i["issue"]["id"] == "ISS-412")
        assert iss412["successor"]["id"] == "DEC-050" and iss412["depth"] == 2


# ---------------------------------------------------------------- migration
def test_upgrade_is_idempotent_on_current_store(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        before = c.get("/api/health").json()["counts"]
    g = Graph(db_path)
    try:
        assert upgrade(g) == {"evidence_recorded_at": 0, "supersession_events": 0, "issues": 0}
        assert upgrade(g) == {"evidence_recorded_at": 0, "supersession_events": 0, "issues": 0}
    finally:
        g.close()
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        assert c.get("/api/health").json()["counts"] == before
