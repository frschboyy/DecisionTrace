"""v2.1 configuration, freshness edge cases, supersession safety and review-queue consistency.
Dates are fixed (the ``clock`` fixture or an explicit ``now``); every store is temporary."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.api.app import create_app
from backend.config import ConfigError, load_due_soon_days, load_freshness_policy
from backend.services.freshness import evidence_freshness
from tests.test_integrity import cypher, seeded
from tests.test_review_semantics import act

ACTOR = "Test Reviewer"
NOW = "2026-12-11T09:00:00Z"


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "consistency.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        yield c


# ---------------------------------------------------------------- F8 / F9: configuration
def test_partial_policy_override_merges_with_defaults():
    t = load_freshness_policy('{"Benchmark": {"review_after_days": 90}}')
    assert t["benchmark"]["review_after_days"] == 90 and t["benchmark"]["warn_days"] == 30
    assert t["benchmark"]["why"].startswith("Measurements")  # untouched fields kept
    assert t["review"]["review_after_days"] == 365  # other kinds kept
    assert load_freshness_policy('{"review": null}')["review"] is None  # explicit off switch
    assert load_freshness_policy('{"survey": {"review_after_days": 60, "warn_days": 7}}')["survey"]["review_after_days"] == 60
    assert load_freshness_policy(None) == config.DEFAULT_FRESHNESS_POLICY


@pytest.mark.parametrize("raw, fragment", [
    ("{bad", "not valid JSON"),
    ("[1, 2]", "must be a JSON object"),
    ("180", "must be a JSON object"),
    ('{"benchmark": 90}', "must be an object"),
    ('{"benchmark": "90"}', "must be an object"),
    ('{"benchmark": {"review_after_days": 0}}', "review_after_days"),
    ('{"benchmark": {"review_after_days": -5}}', "review_after_days"),
    ('{"benchmark": {"review_after_days": "soon"}}', "review_after_days"),
    ('{"benchmark": {"review_after_days": 20}}', "warn_days must be smaller"),
    ('{"survey": {"warn_days": 5}}', "review_after_days"),
    ('{"benchmark": {"review_after_day": 90}}', "review_after_day"),
    ('{" ": {"review_after_days": 90}}', "empty source kind"),
])
def test_invalid_policy_fails_with_a_readable_error(raw, fragment):
    with pytest.raises(ConfigError) as err:
        load_freshness_policy(raw)
    assert "DECISIONTRACE_FRESHNESS_POLICY" in str(err.value) and fragment in str(err.value)


def test_due_soon_days_is_validated():
    assert load_due_soon_days(None) == 14 and load_due_soon_days(" 7 ") == 7
    for bad in ("two", "1.5", "0", "-3"):
        with pytest.raises(ConfigError, match="DECISIONTRACE_REVIEW_DUE_SOON_DAYS"):
            load_due_soon_days(bad)


# ---------------------------------------------------------------- F10 / F15: freshness edge cases
def fresh(observed, kind="benchmark", now=NOW):
    return evidence_freshness({"observed_at": observed} if observed is not None else {}, kind, now)


def test_missing_or_unreadable_observation_date_is_unknown_not_an_error():
    for f in (fresh(None), fresh(""), fresh("last spring")):
        assert f["state"] == "unknown" and f["age_days"] is None and "cannot be judged" in f["explanation"]


def test_future_observation_is_unknown():
    f = fresh("2027-03-01T00:00:00Z")
    assert f["state"] == "unknown" and "in the future" in f["explanation"]


def test_date_only_and_naive_values_are_utc():
    # 2026-06-14 + 180 days = 2026-12-11: stale from 00:00 UTC that day, whatever the host's zone
    assert fresh("2026-06-14", now="2026-12-11T00:00:00Z")["state"] == "stale"
    assert fresh("2026-06-14T00:00:00", now="2026-12-10T23:59:59Z")["state"] == "due_soon"
    assert fresh("2026-06-14T03:00:00+03:00", now="2026-12-11T00:00:00Z")["state"] == "stale"  # = 00:00 UTC


def test_source_kind_is_case_insensitive():
    assert fresh("2026-01-01", kind="Benchmark")["state"] == "stale"
    assert fresh("2026-01-01", kind=" BENCHMARK ")["source_kind"] == "benchmark"


def test_boundary_copy_never_says_in_zero_days():
    f = fresh("2026-06-14T12:00:00Z")  # due 2026-12-11T12:00Z, three hours after NOW
    assert f["state"] == "due_soon" and "today" in f["explanation"] and "in 0 days" not in f["explanation"]
    assert "tomorrow" in fresh("2026-06-15T12:00:00Z")["explanation"]


def test_policy_is_named_in_the_explanation_and_fields():
    f = fresh("2026-01-01")
    assert "benchmark policy" in f["explanation"] and f["review_after_days"] == 180 and f["warn_days"] == 30


def test_missing_observed_at_does_not_take_down_the_app(db_path, clock):
    seeded(db_path)
    cypher(db_path, "MATCH (e:Evidence {id:'EV-13'}) REMOVE e.observed_at")
    with TestClient(create_app(db_path, "ledgerline-billing", seed_demo=True)) as c:
        for url in ("/api/overview", "/api/reviews", "/api/decisions", "/api/decisions/DEC-014", "/api/decisions/DEC-031",
                    "/api/sources", "/api/nodes/EV-13", "/api/evidence/EV-13", "/api/decisions/DEC-031/graph"):
            assert c.get(url).status_code == 200, url
        assert c.get("/api/nodes/EV-13").json()["node"]["freshness"]["state"] == "unknown"
        concerns = c.get("/api/decisions/DEC-031").json()["stewardship"]["evidence_concerns"]
        unknown = [x for x in concerns if x["evidence_id"] == "EV-13"]
        assert unknown and unknown[0]["kind"] == "unknown_age" and unknown[0]["needs_review"] is False


# ---------------------------------------------------------------- F12: supersession safety
def supersede(c, ev, replacement=None, reason="Newer evidence replaces it."):
    return c.post(f"/api/evidence/{ev}/supersede", json={"actor": ACTOR, "reason": reason, "replacement_id": replacement})


def retract(c, ev, reason="Marked by mistake; the benchmark still applies."):
    return c.post(f"/api/evidence/{ev}/retract-supersession", json={"actor": ACTOR, "reason": reason})


def test_replacement_candidates_share_a_source_or_claim(client):
    cands = {x["id"]: x for x in client.get("/api/evidence/EV-05/replacement-candidates").json()}
    assert cands["EV-06"]["same_source"] and cands["EV-06"]["shared_claims"] == []
    assert client.get("/api/evidence/EV-13/replacement-candidates").json() == []
    assert client.get("/api/evidence/EV-404/replacement-candidates").status_code == 404


def test_mutual_replacement_is_refused(client):
    assert supersede(client, "EV-05", "EV-06").status_code == 200
    r = supersede(client, "EV-06", "EV-05")
    assert r.status_code == 409 and "replace each other" in r.json()["detail"]
    assert "EV-05" not in {x["id"] for x in client.get("/api/evidence/EV-06/replacement-candidates").json()}


def test_replacement_must_bear_on_a_claim_the_same_way(client):
    """N6: EV-06 only QUALIFIES CLM-014-2, which EV-02 SUPPORTS; EV-04 CONTRADICTS it. Neither replaces EV-02."""
    assert client.get("/api/evidence/EV-02/replacement-candidates").json() == []
    assert "EV-04" not in {x["id"] for x in client.get("/api/evidence/EV-06/replacement-candidates").json()
                           if not x["same_source"]}
    r = supersede(client, "EV-02", "EV-06")
    assert r.status_code == 422 and client.get("/api/nodes/EV-02").json()["node"]["supersession"] is None


def test_unrelated_replacement_is_refused(client):
    r = supersede(client, "EV-03", "EV-13")
    assert r.status_code == 422 and "shares neither a source nor a claim" in r.json()["detail"]
    assert client.get("/api/nodes/EV-03").json()["node"]["supersession"] is None  # nothing written


def test_retraction_is_append_only_and_restores_the_flag(client, clock):
    assert supersede(client, "EV-02").status_code == 200
    assert retract(client, "EV-02", reason="no").status_code == 422  # reason required
    r = retract(client, "EV-02")
    assert r.status_code == 200 and r.json()["evidence"].get("superseded_at") is None
    ev = r.json()["review_events"][0]
    assert ev["kind"] == "evidence_supersession_retracted" and ev.get("replacement_id") is None and ev["retracted_actor"] == ACTOR
    kinds = [e["kind"] for e in client.get("/api/decisions/DEC-014").json()["review_events"] if e.get("evidence_id") == "EV-02"]
    assert kinds == ["evidence_supersession", "evidence_supersession_retracted"]  # both kept
    node = client.get("/api/nodes/EV-02").json()["node"]
    assert node["supersession"] is None and node["freshness"]["state"] == "stale"  # back to plain stale
    assert retract(client, "EV-02").status_code == 409  # nothing left to retract
    assert supersede(client, "EV-02").status_code == 200  # can be recorded again


# ---------------------------------------------------------------- F13 / F18 / F19: review queue
def queue(c):
    return c.get("/api/reviews").json()


def test_proposal_evidence_concerns_surface_on_the_target_item(client, clock):
    assert supersede(client, "EV-05", reason="The RFC benchmark section was withdrawn.").status_code == 200
    item = next(i for i in queue(client) if i["decision"]["id"] == "DEC-014")
    assert "proposal_evidence" in item["reasons"]
    p = next(p for p in item["proposals"] if p["decision"]["id"] == "DEC-022")
    assert any(c["evidence_id"] == "EV-05" and c["kind"] == "superseded" for c in p["evidence_concerns"])
    assert "proposal DEC-022" in item["explanation"] and "EV-05" in item["explanation"]


def test_in_force_target_is_flagged_on_proposal_reviews(client):
    item = next(i for i in queue(client) if i["decision"]["id"] == "DEC-014")
    assert item["kind"] == "proposal_review" and item["target_in_force"] is True
    assert item["decision"]["status"] == "accepted"


def test_queue_is_ordered_by_urgency_with_a_lead_reason(client, clock):
    assert client.post("/api/decisions/DEC-031/stewardship", json={"actor": ACTOR, "next_review_at": "2026-12-20"}).status_code == 200
    clock.set("2026-12-22T10:00:00Z")
    items = queue(client)
    assert items[0]["decision"]["id"] == "DEC-031" and items[0]["lead_reason"] == "review_overdue"
    assert [i["priority"] for i in items] == sorted(i["priority"] for i in items)
    for i in items:
        assert i["lead_reason"] in i["reasons"]
    assert queue(client) == items  # deterministic


# ---------------------------------------------------------------- F20: freshness across screens
def test_sources_list_and_graph_nodes_carry_freshness(client, clock):
    sources = {s["id"]: s for s in client.get("/api/sources").json()}
    assert sources["SRC-BENCH-0310"]["freshness"]["stale"] == 1
    assert sources["SRC-ADR-014"]["freshness"] == {"stale": 0, "due_soon": 0, "unknown": 0, "superseded": 0}
    supersede(client, "EV-02")
    assert client.get("/api/sources").json() and \
        {s["id"]: s for s in client.get("/api/sources").json()}["SRC-BENCH-0310"]["freshness"]["superseded"] == 1
    nodes = {n["id"]: n for n in client.get("/api/decisions/DEC-014/graph").json()["nodes"]}
    assert nodes["EV-02"]["freshness"]["state"] == "stale" and nodes["EV-02"]["supersession"] is not None
    assert "freshness" in client.get("/api/evidence/EV-02").json()


def test_stale_concern_names_its_policy(client, clock):
    c = next(c for c in client.get("/api/decisions/DEC-014").json()["stewardship"]["evidence_concerns"] if c["evidence_id"] == "EV-02")
    assert c["kind"] == "stale" and c["policy"] == {"source_kind": "benchmark", "review_after_days": 180, "warn_days": 30}


def test_acceptance_still_requires_an_unblocked_target(client):
    """Regression guard for the moved checks: a proposal whose target is gone is still refused."""
    assert act(client, "DEC-022", "accept_proposal").status_code == 200
    assert act(client, "DEC-022", "reject_proposal").status_code == 409
