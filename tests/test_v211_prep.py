"""v2.1.1: snapshot reads, the automated-write trust boundary, separate project stores and the N3
acceptance rule, including the corrective pass for review findings F1-F9.
Every test runs on a temporary store, and the tests that resolve default paths point data/ at a
temporary folder first; none opens anything under the real data/."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import config
from backend.api import app as app_module
from backend.api.app import create_app
from backend.config import ConfigError, load_project_id, resolve_store
from backend.database.connection import Graph
from backend.services.explorer import ExplorerService
from backend.services.review import created_by, is_acceptance, is_assessment, is_human, last_assessed
from tests.test_integrity import cypher, seeded
from tests.test_review_semantics import ack, act

DEMO = "ledgerline-billing"
ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def db_path(tmp_path):
    return tmp_path / "prep.rl"


@pytest.fixture()
def client(db_path):
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        yield c


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """Point the store layout (data/, data/projects/, the demo store) at a temporary folder."""
    data = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", data)
    monkeypatch.setattr(config, "PROJECTS_DIR", data / "projects")
    monkeypatch.setattr(config, "DEMO_DB_PATH", data / "decisiontrace.rl")
    return data


# ================================================================ F8: every query of a GET runs inside one read unit
class ReadProbe:
    """Instruments Graph: read() marks the unit while it runs on the worker thread, and every query
    records whether it ran inside such a unit on that thread."""

    def __init__(self, monkeypatch, broken_read: bool = False):
        self.queries: list[tuple[str, bool]] = []
        probe, real_read, real_query = self, Graph.read, Graph.query

        def read(self, fn):
            if broken_read:  # mutation: what an unwrapped endpoint does, runs its queries on the caller
                return fn()

            def unit():
                self._probe_depth = getattr(self, "_probe_depth", 0) + 1
                try:
                    return fn()
                finally:
                    self._probe_depth -= 1
            return real_read(self, unit)

        def query(self, cypher_text, params=None):
            inside = getattr(self, "_probe_depth", 0) > 0 and threading.get_ident() == self._thread_id
            probe.queries.append((" ".join(cypher_text.split())[:60], inside))
            return real_query(self, cypher_text, params)

        monkeypatch.setattr(Graph, "read", read)
        monkeypatch.setattr(Graph, "query", query)

    def outside(self) -> list[str]:
        return [q for q, inside in self.queries if not inside]


GET_ENDPOINTS = [
    # the eight from the original finding
    "/api/integrity", "/api/sources", "/api/sources/SRC-RFC-022", "/api/evidence/EV-001", "/api/nodes/DEC-014",
    "/api/search?q=uuid", "/api/decisions/DEC-014/state?as_of=2026-06-01", "/api/evidence/EV-001/replacement-candidates",
    # every other GET, wrapped before or during this pass
    "/api/health", "/api/overview", "/api/decisions", "/api/decisions/DEC-014", "/api/decisions/DEC-014/impact",
    "/api/reassessment", "/api/decisions/DEC-014/graph", "/api/reviews", "/api/history",
    # 404 paths: the lookup itself must be guarded too
    "/api/nodes/NOPE", "/api/decisions/NOPE/state?as_of=2026-06-01",
]


@pytest.mark.parametrize("path", GET_ENDPOINTS)
def test_every_query_of_a_get_runs_inside_the_read_unit(db_path, monkeypatch, path):
    probe = ReadProbe(monkeypatch)
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        probe.queries.clear()
        assert c.get(path).status_code in (200, 404)
    assert probe.queries, f"{path} ran no query"
    assert probe.outside() == [], f"{path} ran queries outside graph.read(): {probe.outside()}"


@pytest.mark.parametrize("path", ["/api/integrity", "/api/sources", "/api/decisions/DEC-014"])
def test_probe_detects_a_query_moved_outside_the_read_unit(db_path, monkeypatch, path):
    """Mutation check: with read() no longer running its unit on the worker thread, the probe must fail."""
    probe = ReadProbe(monkeypatch, broken_read=True)
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        probe.queries.clear()
        c.get(path)
    assert probe.outside(), "the probe did not notice queries running outside a read unit"


def test_nested_reads_run_inline_on_the_worker_without_deadlock(db_path, monkeypatch):
    probe = ReadProbe(monkeypatch)
    g = Graph(db_path)
    result: list = []
    try:
        t = threading.Thread(target=lambda: result.append(g.read(lambda: g.read(lambda: g.query("RETURN 1 AS x")))))
        t.start()
        t.join(timeout=10)
        assert not t.is_alive(), "nested read deadlocked"
    finally:
        g.close()
    assert result == [[{"x": 1}]] and probe.queries and probe.outside() == []


def test_a_write_waits_for_a_read_unit_in_progress(db_path):
    """Deterministic: a write submitted while a read unit is running does not land until it ends,
    so the unit's queries see one state. (This is what the single worker thread guarantees, in one process.)"""
    g = Graph(db_path)
    started, release, seen = threading.Event(), threading.Event(), []
    count = "MATCH (d:Decision) RETURN count(d) AS n"

    def unit():
        seen.append(g.one(count)["n"])
        started.set()
        release.wait(10)
        seen.append(g.one(count)["n"])

    try:
        reader = threading.Thread(target=lambda: g.read(unit))
        reader.start()
        assert started.wait(10)
        writer = threading.Thread(target=lambda: g.transaction(lambda gg: gg.query("CREATE (:Decision {id: 'DEC-X'})")))
        writer.start()
        writer.join(timeout=0.5)
        assert writer.is_alive(), "the write landed while a read unit was running"
        release.set()
        reader.join(10)
        writer.join(10)
        assert seen == [0, 0] and g.one(count)["n"] == 1
    finally:
        release.set()
        g.close()


def test_integrity_stays_clean_while_writes_land(client):
    stop, bad, seen = threading.Event(), [], [0]

    def reader():
        while not stop.is_set():
            r = client.get("/api/integrity").json()
            if not r["ok"]:
                bad.append(r["summary"])
            seen[0] += 1

    threads = [threading.Thread(target=reader) for _ in range(4)]
    for t in threads:
        t.start()
    try:
        assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
        for day in ("2027-01-10", "2027-02-10", "2027-03-10"):
            client.post("/api/decisions/DEC-031/stewardship", json={"actor": "Test Reviewer", "next_review_at": day})
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert seen[0] > 0 and bad == []


# ================================================================ F3: human attribution fails safe
EVENT = {"from_state": "proposed", "to_state": "accepted", "effective_at": "2026-01-01T00:00:00Z", "actor": "someone",
         "action": "accept_proposal"}


@pytest.mark.parametrize("marker, human", [
    ({}, True),                                                    # legacy, no actor_kind and no origin (old edges)
    ({"origin": "seed"}, True),                                    # legacy seed record
    ({"origin": "review"}, True),                                  # legacy review record
    ({"actor_kind": None, "origin": "review"}, True),              # null from a query = missing
    ({"actor_kind": "human", "origin": "review"}, True),
    ({"actor_kind": "Human", "origin": "Review"}, True),
    ({"actor_kind": " human ", "origin": " review "}, True),
    ({"actor_kind": "system", "origin": "review"}, False),
    ({"actor_kind": "System", "origin": "review"}, False),
    ({"actor_kind": "bot", "origin": "review"}, False),
    ({"actor_kind": "automation", "origin": "review"}, False),
    ({"actor_kind": "robot-9", "origin": "review"}, False),         # unknown kind
    ({"actor_kind": "", "origin": "review"}, False),
    ({"actor_kind": "human"}, False),                               # explicit kind needs a human origin
    ({"actor_kind": "human", "origin": "github"}, False),
    ({"actor_kind": "human", "origin": "GitHub"}, False),
    ({"origin": "github"}, False),
    ({"origin": "GITHUB"}, False),
    ({"origin": "github-app"}, False),
    ({"origin": "ci"}, False),
    ({"origin": "migration"}, False),
    ({"origin": "Migration "}, False),
])
def test_is_human_fails_safe(marker, human):
    e = {**EVENT, **marker}
    assert is_human(e) is human
    assert is_assessment(e) is human and is_acceptance(e) is human
    assert (last_assessed([e]) is not None) is human
    assert (created_by([{**e, "from_state": None}]) == "someone") is human


# ================================================================ F7: acceptance needs a readable timestamp
@pytest.mark.parametrize("effective_at, valid", [
    ("2026-01-01T00:00:00Z", True), ("2026-01-01T03:00:00+03:00", True), ("2026-01-01T00:00:00", True),
    ("2026-01-01", True),  # legacy date-only, read as UTC
    ("not-a-date", False), ("   ", False), ("", False), (None, False), (20260101, False), ("2026-13-45", False),
])
def test_acceptance_needs_a_readable_timestamp(effective_at, valid):
    assert is_acceptance({**EVENT, "origin": "review", "actor_kind": "human", "effective_at": effective_at}) is valid
    assert is_acceptance({k: v for k, v in EVENT.items() if k != "effective_at"}) is False  # missing


# ================================================================ N3 + F3 + F4 + F7 through the API
def _approve_022_over_014(db_path, status="accepted", event: dict | None = None):
    """Corrupt DEC-022 (a proposal) into the approved successor of DEC-014 with the given status, with
    or without an acceptance event."""
    seeded(db_path)
    cypher(db_path, "MATCH (p:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(t:Decision {id:'DEC-014'}) "
                    "SET s.state = 'approved', s.decided_at = '2026-12-01T00:00:00Z', t.status = 'superseded', p.status = $st",
           {"st": status})
    if event is not None:
        cypher(db_path, "MATCH (d:Decision {id:'DEC-022'}) CREATE (d)-[:HAS_STATE_EVENT]->(e:StateEvent {id:'SE-9001', seq: 9001, "
                        "from_state:'proposed', to_state:'accepted', effective_at:'2026-12-01T00:00:00Z', "
                        "recorded_at:'2026-12-01T00:00:00Z', actor:'sync-bot', reason:'r', origin: 'review'}) SET e += $extra",
               {"extra": event})


def _state(db_path):
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        report = c.get("/api/integrity").json()
        problems = {(p["kind"], tuple(p["entities"])) for p in report["problems"]}
        head = c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]
        listed = any(x["successor"]["id"] == "DEC-022" for x in c.get("/api/reassessment").json()["items"])
        d = c.get("/api/decisions/DEC-022").json()
    return {"head": head and head["head"]["id"], "flagged": ("approved_successor_not_in_force", ("DEC-022", "DEC-014")) in problems,
            "status_error": ("status_without_acceptance", ("DEC-022",)) in problems, "listed": listed,
            "role": d["review_role"], "actions": set(d["available_actions"]), "problems": problems}


NOT_ACCEPTANCES = [None, {"origin": "github"}, {"actor_kind": "system"}, {"actor_kind": "System"}, {"actor_kind": "bot"},
                   {"origin": "migration"}, {"origin": "github-app"}, {"effective_at": None}, {"effective_at": "not-a-date"},
                   {"effective_at": " "}]


@pytest.mark.parametrize("event", NOT_ACCEPTANCES)
def test_successor_without_a_valid_acceptance_is_never_in_force(db_path, event):
    _approve_022_over_014(db_path, "accepted", event)
    s = _state(db_path)
    assert s["head"] is None and s["flagged"] and s["status_error"] and not s["listed"]
    assert s["role"] == "proposal" and not s["actions"] & {"mark_contested", "reaffirm"}


@pytest.mark.parametrize("event", [{"effective_at": "not-a-date"}, {"effective_at": " "}])
def test_unreadable_acceptance_timestamp_is_reported(db_path, event):
    _approve_022_over_014(db_path, "accepted", event)
    assert ("missing_timestamp", ("DEC-022", "SE-9001")) in _state(db_path)["problems"]


@pytest.mark.parametrize("event", [{}, {"origin": "seed"}, {"actor_kind": "human"}, {"actor_kind": "Human", "origin": "Review"},
                                   {"effective_at": "2026-12-01T03:00:00+03:00"}, {"effective_at": "2026-12-01"}])
def test_successor_with_a_valid_acceptance_is_in_force(db_path, event):
    _approve_022_over_014(db_path, "accepted", event)
    s = _state(db_path)
    assert s["head"] == "DEC-022" and not s["flagged"] and not s["status_error"] and s["listed"]
    assert s["role"] == "existing" and {"mark_contested", "reaffirm"} <= s["actions"]


# ================================================================ F4: role agrees with acceptance, in force and integrity
@pytest.mark.parametrize("status", ["proposed", "under_review", "accepted", "contested"])
def test_never_accepted_successor_is_a_proposal_whatever_its_status(db_path, status):
    _approve_022_over_014(db_path, status, None)
    s = _state(db_path)
    assert s["role"] == "proposal" and s["head"] is None and s["flagged"] and not s["listed"]
    assert s["status_error"] is (status in ("accepted", "contested"))
    assert not s["actions"] & {"mark_contested", "reaffirm"}
    assert ("accept_proposal" in s["actions"]) is (status in ("proposed", "under_review"))


def test_never_accepted_decision_without_edges_is_a_proposal(db_path):
    seeded(db_path)
    cypher(db_path, "CREATE (:Decision {id:'DEC-077', title:'t', summary:'s', rationale:'r', status:'contested', "
                    "created_at:'2026-01-01T00:00:00Z', status_changed_at:'2026-01-01T00:00:00Z'})")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        d = c.get("/api/decisions/DEC-077").json()
        problems = {(p["kind"], tuple(p["entities"])) for p in c.get("/api/integrity").json()["problems"]}
    assert d["review_role"] == "proposal" and not set(d["available_actions"]) & {"mark_contested", "reaffirm"}
    assert ("status_without_acceptance", ("DEC-077",)) in problems


def test_genuinely_accepted_decision_is_existing_and_stays_so_after_later_transitions(client):
    def role_and_actions():
        d = client.get("/api/decisions/DEC-022").json()
        return d["review_role"], set(d["available_actions"])

    assert role_and_actions()[0] == "proposal"
    assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
    for action in ("mark_contested", "keep_under_review", "reaffirm"):
        role, actions = role_and_actions()
        assert role == "existing" and not actions & {"accept_proposal", "reject_proposal"}
        assert client.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-022"
        assert client.get("/api/integrity").json()["ok"]
        assert any(x["successor"]["id"] == "DEC-022" for x in client.get("/api/reassessment").json()["items"])
        assert act(client, "DEC-022", action, "Later review.").status_code == 200


# ================================================================ F5 + F6: edge attribution and the lineage shape
LINEAGE_KEYS = {"from", "to", "state", "rationale", "proposed_at", "decided_at", "decided_by", "decision_reason"}


def test_lineage_entries_keep_their_v21_shape(client):
    assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
    lineage = client.get("/api/decisions/DEC-014").json()["lineage"]
    assert lineage["transitions"]
    for t in lineage["transitions"]:
        assert set(t) == LINEAGE_KEYS | {"approved_by"}
    for p in lineage["pending"]:
        assert set(p) == LINEAGE_KEYS | {"orphaned"}
    for r in lineage["rejected"]:
        assert set(r) == LINEAGE_KEYS


def test_review_writes_stamp_human_attribution_on_events_and_edges(db_path):
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert act(c, "DEC-009", "mark_contested", "Numbers changed.").status_code == 200
        assert act(c, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
        approver = next(t for t in c.get("/api/decisions/DEC-014").json()["lineage"]["transitions"] if t["from"] == "DEC-022")
    assert approver["approved_by"] == {"name": "Test Reviewer", "basis": "edge", "event_id": None}
    kinds = cypher(db_path, "MATCH (e) WHERE (e:StateEvent OR e:ReviewEvent) AND e.origin = 'review' RETURN e.actor_kind AS k")
    assert kinds and {r["k"] for r in kinds} == {"human"}
    edge = cypher(db_path, "MATCH (:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(:Decision {id:'DEC-014'}) "
                           "RETURN s.actor_kind AS k, s.origin AS o")
    assert edge == [{"k": "human", "o": "review"}]


def test_repository_refuses_an_unattributed_edge_write(db_path):
    from backend.repositories.graph_repository import GraphRepository
    seeded(db_path)
    g = Graph(db_path)
    try:
        with pytest.raises(TypeError):  # actor_kind and origin are required keywords
            GraphRepository(g).set_supersession_state("DEC-022", "DEC-014", "proposed", "approved", "2026-12-01T00:00:00Z",
                                                      "sync-bot", "r")
    finally:
        g.close()


@pytest.mark.parametrize("attribution, name", [
    ({"actor_kind": "system", "origin": "sync"}, None),
    ({"actor_kind": "system", "origin": "github"}, None),
    ({"origin": "github"}, None),
    ({"actor_kind": "bot", "origin": "review"}, None),
    ({"actor_kind": "human", "origin": "review"}, "sync-bot"),
    ({}, "sync-bot"),  # a legacy edge keeps its v2.1 meaning: decided_by is shown as the approver
])
def test_edge_approver_respects_attribution(db_path, attribution, name):
    seeded(db_path)
    cypher(db_path, "MATCH (p:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(t:Decision {id:'DEC-014'}) "
                    "SET s.state = 'approved', s.decided_at = '2026-12-01T00:00:00Z', s.decided_by = 'sync-bot', "
                    "t.status = 'superseded' SET s += $a", {"a": attribution})
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        t = next(t for t in c.get("/api/decisions/DEC-014").json()["lineage"]["transitions"] if t["from"] == "DEC-022")
    assert t["approved_by"]["name"] == name
    assert t["approved_by"]["basis"] == ("edge" if name else "unknown")


class _Events:
    def __init__(self, review=(), state=()):
        self.review, self.state = list(review), list(state)

    def decision_review_events(self, _):
        return self.review

    def decision_events(self, _):
        return self.state


def test_system_events_never_name_an_approver():
    t = {"from": "DEC-B", "to": "DEC-A", "decided_at": "2026-05-01T00:00:00Z"}
    rev = {"id": "RE-1", "kind": "supersession", "edge_to": "DEC-A", "to_state": "approved", "actor": "sync-bot"}
    st = {"id": "SE-1", "to_state": "superseded", "actor": "sync-bot", "effective_at": t["decided_at"]}
    for marker in ({"origin": "github"}, {"actor_kind": "system"}, {"actor_kind": "System", "origin": "review"}):
        x = ExplorerService(_Events([{**rev, **marker}], [{**st, **marker}]), None)
        assert x._approver({**t, "decided_by": "sync-bot", **marker}) == {"name": None, "basis": "unknown", "event_id": None}
    legacy = ExplorerService(_Events([rev], [st]), None)
    assert legacy._approver(t)["name"] == "sync-bot"  # legacy events without actor_kind keep their v2.1 meaning


# ================================================================ F1: an explicit store path never implies the demo
def test_explicit_db_path_without_project_is_a_config_error(db_path):
    with pytest.raises(ConfigError, match="explicit project"):
        create_app(db_path)
    assert not db_path.exists()


def test_env_db_path_without_project_stops_startup(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("DECISIONTRACE_")}
    env["DECISIONTRACE_DB"] = str(tmp_path / "acme-empty.rl")
    r = subprocess.run([sys.executable, "-c", "import backend.config"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "ConfigError" in r.stderr and "DECISIONTRACE_PROJECT" in r.stderr
    assert not (tmp_path / "acme-empty.rl").exists()


def test_seed_cli_refuses_a_non_demo_project(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith("DECISIONTRACE_")}
    env.update(DECISIONTRACE_PROJECT="acme-api", DECISIONTRACE_DB=str(tmp_path / "acme.rl"))
    r = subprocess.run([sys.executable, "-m", "backend.seed.seed"], cwd=ROOT, env=env, capture_output=True, text=True)
    assert r.returncode != 0 and "Refusing to seed" in r.stderr
    assert not (tmp_path / "acme.rl").exists()


def test_empty_non_demo_store_starts_clean(db_path):
    with TestClient(create_app(db_path, project_id="acme-api")) as c:
        health = c.get("/api/health").json()
        assert health["project"] == "acme-api" and health["integrity"]["errors"] == 0
        assert not any(k in health["counts"] for k in ("Decision", "Source", "Issue", "Migration"))
        integrity = c.get("/api/integrity").json()
        assert integrity["ok"] and integrity["problems"] == []
        assert c.get("/api/overview").json()["project"]["id"] == "acme-api"
        assert c.get("/api/decisions").json() == [] and c.get("/api/reviews").status_code == 200
        assert c.get("/api/sources").json() == [] and c.get("/api/reassessment").status_code == 200


def test_non_demo_store_with_matching_ids_never_receives_demo_issues(db_path):
    cypher(db_path, "CREATE (:Decision {id: 'DEC-003', title: 't', summary: 's', rationale: 'r', status: 'proposed', "
                    "created_at: '2026-01-01T00:00:00Z', status_changed_at: '2026-01-01T00:00:00Z'}), "
                    "(:Component {id: 'CMP-CACHE', name: 'cache'})")
    for _ in range(2):  # a restart changes nothing either
        with TestClient(create_app(db_path, project_id="acme-api")) as c:
            assert c.get("/api/nodes/ISS-398").status_code == 404
            counts = c.get("/api/health").json()["counts"]
            assert counts.get("Decision") == 1 and not any(k in counts for k in ("Issue", "Migration", "Evidence", "Source"))
    assert cypher(db_path, "MATCH (m:Migration {id: 'MIG-seed-issues'}) RETURN m.id AS id") == []


def test_explicit_demo_configuration_seeds_an_empty_store(db_path):
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert c.get("/api/overview").json()["project"]["id"] == DEMO
        assert c.get("/api/nodes/ISS-398").status_code == 200 and c.get("/api/integrity").json()["ok"]


def test_existing_demo_store_restarts_unchanged(db_path):
    seeded(db_path)
    before = cypher(db_path, "MATCH (n) RETURN count(n) AS n")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert c.get("/api/integrity").json()["ok"] and c.get("/api/nodes/ISS-398").status_code == 200
    assert cypher(db_path, "MATCH (n) RETURN count(n) AS n") == before
    assert len(cypher(db_path, "MATCH (m:Migration {id: 'MIG-seed-issues'}) RETURN m.id AS id")) == 1


def test_startup_logs_the_active_project_and_store(db_path, caplog):
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        with TestClient(create_app(db_path, project_id="acme-api")) as c:
            assert c.get("/api/health").json()["store"] == str(db_path)
    assert any("acme-api" in r.getMessage() and str(db_path) in r.getMessage() for r in caplog.records)


# ================================================================ F2: project stores live apart from the demo and its backups
@pytest.mark.parametrize("pid", ["decisiontrace", "decisiontrace-backup", "decisiontrace-pre-verification-20261211",
                                 "decisiontrace-backup-2", "acme-api", "a", "x_1", "9" * 64])
def test_project_ids_resolve_inside_the_projects_folder(data_dir, pid):
    project, path = resolve_store(load_project_id(pid), None)
    assert project == pid and path == data_dir / "projects" / f"{pid}.rl"
    assert path.resolve().parent == (data_dir / "projects").resolve()
    assert path.resolve() != (data_dir / "decisiontrace.rl").resolve() and path.resolve() != (data_dir / f"{pid}.rl").resolve()


@pytest.mark.parametrize("pid", ["con", "nul", "aux", "prn", "com1", "com9", "lpt1", "lpt0"])
def test_windows_device_names_are_refused(pid):
    with pytest.raises(ConfigError, match="reserved"):
        load_project_id(pid)


@pytest.mark.parametrize("raw", ["../demo", "..", ".", "a/b", "a\\b", "a.rl", "con.rl", ".rl", "Acme", "acme api",
                                 "-acme", "x" * 65, "acme\x00", "C:\\x"])
def test_unsafe_project_ids_are_refused(raw):
    with pytest.raises(ConfigError):
        load_project_id(raw)


def test_unset_project_id_means_the_demo(data_dir):
    assert load_project_id(None) is None and load_project_id("  ") is None and load_project_id(" acme ") == "acme"
    assert resolve_store(None, None) == (DEMO, data_dir / "decisiontrace.rl")
    assert resolve_store(DEMO, None) == (DEMO, data_dir / "decisiontrace.rl")


@pytest.mark.parametrize("project, rel", [
    ("acme", "decisiontrace.rl"),                         # the demo store
    ("acme", "decisiontrace-backup.rl"),                  # a backup
    ("acme", "decisiontrace-pre-verification-20261211.rl"),
    ("acme", "projects/sub/acme.rl"),                     # nested below projects/
    ("acme", "projects/../decisiontrace.rl"),             # traversal back out
    (DEMO, "projects/x.rl"),                              # the demo inside the project folder
])
def test_explicit_paths_cannot_cross_the_store_boundary(data_dir, project, rel):
    with pytest.raises(ConfigError):
        resolve_store(project, data_dir / rel)


def test_explicit_paths_outside_data_are_allowed(data_dir, tmp_path):
    assert resolve_store("acme", tmp_path / "elsewhere" / "acme.rl") == ("acme", tmp_path / "elsewhere" / "acme.rl")
    assert resolve_store("acme", data_dir / "projects" / "acme.rl")[1] == data_dir / "projects" / "acme.rl"


# ================================================================ F9: create_app cannot bypass project isolation
def _store_of(app) -> str:
    with TestClient(app) as c:
        return c.get("/api/health").json()["store"]


def test_create_app_with_a_project_never_falls_back_to_the_env_store(data_dir, monkeypatch):
    env_store = data_dir / "env-demo.rl"
    monkeypatch.setattr(app_module, "DB_PATH", env_store)  # what the environment configured
    assert _store_of(create_app(project_id="acme")) == str(data_dir / "projects" / "acme.rl")
    assert _store_of(create_app(project_id="decisiontrace")) == str(data_dir / "projects" / "decisiontrace.rl")
    assert not env_store.exists() and not (data_dir / "decisiontrace.rl").exists()


def test_create_app_with_project_and_path_uses_the_path(tmp_path):
    assert _store_of(create_app(tmp_path / "x.rl", project_id="acme")) == str(tmp_path / "x.rl")


def test_create_app_demo_construction_uses_the_demo_store(data_dir):
    app = create_app(project_id=DEMO)
    with TestClient(app) as c:
        assert c.get("/api/health").json()["store"] == str(data_dir / "decisiontrace.rl")
        assert c.get("/api/nodes/ISS-398").status_code == 200


@pytest.mark.parametrize("pid", ["../demo", "con", "Acme", "a.rl"])
def test_create_app_refuses_invalid_project_ids(data_dir, pid):
    with pytest.raises(ConfigError):
        create_app(project_id=pid)
    assert not data_dir.exists()


# ================================================================ original Finding 8: evidence acknowledgement attribution
EV09 = ("MATCH (:Decision {id:'DEC-009'})<-[:INFORMS]-(:Claim {id:'CLM-009-1'})<-[r:CONTRADICTS]-(:Evidence {id:'EV-09'}) ")


def _ack_ev09(db_path, attribution: dict):
    """Write an acknowledgement on the DEC-009 <- EV-09 contradiction directly, as a sync might."""
    seeded(db_path)
    cypher(db_path, EV09 + "SET r.reviewed_at = '2026-12-01T00:00:00Z', r.reviewed_by = 'github-sync', "
                           "r.review_note = 'auto' SET r += $a", {"a": attribution})


def _gate(c) -> dict:
    item = next((i for i in c.get("/api/reviews").json() if i["decision"]["id"] == "DEC-009"), None)
    detail = c.get("/api/decisions/DEC-009").json()
    ev = next(e for cl in detail["claims"] for e in cl["evidence"] if e["id"] == "EV-09")
    return {"in_queue": item is not None and "contradicting_evidence" in item["reasons"],
            "ack": ev["acknowledgement"], "text": c.get("/api/reviews").text + c.get("/api/decisions/DEC-009").text}


UNTRUSTED_ACKS = [{"reviewed_kind": "system", "reviewed_origin": "github"}, {"reviewed_origin": "github"},
                  {"reviewed_kind": "System", "reviewed_origin": "review"}, {"reviewed_kind": "bot", "reviewed_origin": "review"},
                  {"reviewed_kind": "robot-9", "reviewed_origin": "review"}, {"reviewed_kind": "human", "reviewed_origin": "ci"}]


@pytest.mark.parametrize("attribution", UNTRUSTED_ACKS)
def test_automated_acknowledgement_does_not_satisfy_the_contradiction_gate(db_path, clock, attribution):
    _ack_ev09(db_path, attribution)
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        g = _gate(c)
        assert g["in_queue"] and g["ack"] is None and "github-sync" not in g["text"]
        assert act(c, "DEC-009", "reaffirm", "Still right.").status_code == 409
        # a person can still acknowledge it; the automated values are kept on the review event
        assert ack(c, "DEC-009", "EV-09").status_code == 200
        g = _gate(c)
        assert not g["in_queue"] and g["ack"]["reviewed_by"] == "Test Reviewer"
        assert act(c, "DEC-009", "reaffirm", "Still right.").status_code == 200
    rel = cypher(db_path, EV09 + "RETURN r.reviewed_by AS by, r.reviewed_kind AS k, r.reviewed_origin AS o")
    assert rel == [{"by": "Test Reviewer", "k": "human", "o": "review"}]
    ev = cypher(db_path, "MATCH (e:ReviewEvent {kind: 'acknowledgement'}) RETURN properties(e) AS e")[0]["e"]
    assert ev["replaced_reviewed_by"] == "github-sync" and ev["actor_kind"] == "human"


def test_human_acknowledgement_satisfies_the_gate_and_is_labelled(db_path, clock):
    seeded(db_path)
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert _gate(c)["in_queue"] and act(c, "DEC-009", "reaffirm", "Still right.").status_code == 409
        assert ack(c, "DEC-009", "EV-09").status_code == 200
        g = _gate(c)
        assert not g["in_queue"] and g["ack"]["reviewed_by"] == "Test Reviewer"
        assert ack(c, "DEC-009", "EV-09").status_code == 409  # already acknowledged by a person
        assert act(c, "DEC-009", "reaffirm", "Still right.").status_code == 200
    assert cypher(db_path, EV09 + "RETURN r.reviewed_kind AS k, r.reviewed_origin AS o") == [{"k": "human", "o": "review"}]


@pytest.mark.parametrize("attribution", [{}, {"reviewed_kind": "Human", "reviewed_origin": "Review"}])
def test_legacy_or_human_labelled_acknowledgement_keeps_its_meaning(db_path, clock, attribution):
    _ack_ev09(db_path, attribution)  # legacy: v2.1 wrote no attribution on acknowledgements
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        g = _gate(c)
        assert not g["in_queue"] and g["ack"]["reviewed_by"] == "github-sync"
        assert act(c, "DEC-009", "reaffirm", "Still right.").status_code == 200


# ================================================================ C1: a supersession approved by a system replaces nothing
def _system_edge(db_path, attribution: dict):
    """DEC-022 genuinely accepted by a person; the approved edge over DEC-014 labelled as given."""
    _approve_022_over_014(db_path, "accepted", {"actor_kind": "human"})
    cypher(db_path, "MATCH (:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(:Decision {id:'DEC-014'}) "
                    "SET s.decided_by = 'github-sync' SET s += $a", {"a": attribution})


@pytest.mark.parametrize("attribution", [{"actor_kind": "system", "origin": "github"}, {"origin": "github"},
                                         {"actor_kind": "System", "origin": "review"}, {"actor_kind": "robot-9", "origin": "review"}])
def test_system_approved_supersession_does_not_change_what_is_in_force(db_path, attribution):
    _system_edge(db_path, attribution)
    s = _state(db_path)
    assert s["head"] is None and not s["listed"]
    assert ("untrusted_supersession_approval", ("DEC-022", "DEC-014")) in s["problems"]
    assert s["role"] == "existing"  # the successor itself was accepted by a person; only the edge is untrusted


@pytest.mark.parametrize("attribution", [{"actor_kind": "human", "origin": "review"}, {}])  # human, legacy
def test_human_or_legacy_supersession_still_takes_effect(db_path, attribution):
    _system_edge(db_path, attribution)
    s = _state(db_path)
    assert s["head"] == "DEC-022" and s["listed"] and not any(k == "untrusted_supersession_approval" for k, _ in s["problems"])


def test_review_approved_supersession_is_trusted_end_to_end(client):
    assert act(client, "DEC-022", "accept_proposal", "Adopt UUIDv7.").status_code == 200
    assert client.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-022"
    assert client.get("/api/integrity").json()["ok"]


# ================================================================ C2 + C3: canonical path checks
@pytest.fixture()
def stores(data_dir):
    """A disposable data/ with a demo store, a backup and an empty projects/ folder."""
    (data_dir / "projects").mkdir(parents=True)
    for name in ("decisiontrace.rl", "decisiontrace-backup.rl"):
        (data_dir / name).write_bytes(b"store")
    return data_dir


def _xlen(p: Path) -> str:
    return "\\\\?\\" + str(p)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
@pytest.mark.parametrize("make", [
    lambda d: _xlen(d / "decisiontrace.rl"),                                   # extended-length demo store
    lambda d: _xlen(d / "decisiontrace-backup.rl"),                            # extended-length backup
    lambda d: str(d / "DECISIONTRACE.RL"),                                     # case variation
    lambda d: str(d).upper() + "\\decisiontrace.rl",
    lambda d: _xlen(d / "projects" / ".." / "decisiontrace.rl"),               # traversal under the prefix
    lambda d: str(d / "projects" / ".." / "decisiontrace-backup.rl"),
    lambda d: "\\\\.\\" + str(d / "decisiontrace.rl"),                         # device path
])
def test_windows_path_forms_cannot_open_the_demo_or_a_backup_as_a_project(stores, make):
    with pytest.raises(ConfigError):
        resolve_store("acme", make(stores))


def test_hard_link_to_the_demo_store_outside_data_is_refused(stores, tmp_path):
    link = tmp_path / "elsewhere.rl"
    os.link(stores / "decisiontrace.rl", link)
    with pytest.raises(ConfigError, match="demo store or a backup"):
        resolve_store("acme", link)


def test_symlink_to_the_demo_store_is_refused(stores, tmp_path):
    link = tmp_path / "alias.rl"
    try:
        os.symlink(stores / "decisiontrace.rl", link)
    except OSError as err:  # Windows needs Developer Mode or admin rights for symlinks
        pytest.skip(f"cannot create a symlink here: {err}")
    with pytest.raises(ConfigError):
        resolve_store("acme", link)


@pytest.mark.skipif(sys.platform != "win32", reason="NTFS junctions")
def test_projects_folder_as_a_junction_to_data_is_refused(data_dir):
    import _winapi
    data_dir.mkdir(parents=True)
    (data_dir / "decisiontrace.rl").write_bytes(b"store")
    _winapi.CreateJunction(str(data_dir), str(data_dir / "projects"))
    assert (data_dir / "projects" / "decisiontrace.rl").exists()  # the bypass the check must stop
    for pid in ("decisiontrace", "acme"):
        with pytest.raises(ConfigError, match="junction"):
            resolve_store(pid, None)


def test_projects_folder_as_a_symlink_to_data_is_refused(data_dir):
    data_dir.mkdir(parents=True)
    (data_dir / "decisiontrace.rl").write_bytes(b"store")
    try:
        os.symlink(data_dir, data_dir / "projects", target_is_directory=True)
    except OSError as err:
        pytest.skip(f"cannot create a directory symlink here: {err}")
    with pytest.raises(ConfigError):
        resolve_store("decisiontrace", None)


def test_valid_project_paths_are_accepted(stores, tmp_path):
    assert resolve_store("acme", None)[1] == stores / "projects" / "acme.rl"
    assert resolve_store("acme", stores / "projects" / "acme.rl")[1] == stores / "projects" / "acme.rl"
    if sys.platform == "win32":
        assert resolve_store("acme", _xlen(stores / "projects" / "acme.rl"))[0] == "acme"
        assert resolve_store("acme", str(stores / "PROJECTS" / "Acme.rl"))[0] == "acme"
    (tmp_path / "own").mkdir()
    assert resolve_store("acme", tmp_path / "own" / "acme.rl")[1] == tmp_path / "own" / "acme.rl"


def test_demo_identity_inside_data_is_only_the_canonical_store(stores):
    assert resolve_store(DEMO, None)[1] == stores / "decisiontrace.rl"
    if sys.platform == "win32":
        assert config.is_canonical_demo(_xlen(stores / "decisiontrace.rl"))
    for bad in (stores / "decisiontrace-backup.rl", stores / "projects" / "x.rl"):
        with pytest.raises(ConfigError):
            resolve_store(DEMO, bad)


# ================================================================ C4: the demo name does not authorise demo seeding
def test_foreign_empty_store_under_the_demo_name_is_not_seeded(db_path, caplog):
    with caplog.at_level(logging.WARNING, logger="uvicorn.error"):
        with TestClient(create_app(db_path, DEMO)) as c:
            assert c.get("/api/health").json()["counts"].get("Decision") is None
            assert c.get("/api/nodes/ISS-398").status_code == 404
    assert cypher(db_path, "MATCH (n) RETURN count(n) AS n") == [{"n": 0}]
    assert any("not seeded" in r.getMessage() for r in caplog.records)


def test_foreign_store_with_matching_ids_under_the_demo_name_gets_no_demo_issues(db_path):
    cypher(db_path, "CREATE (:Decision {id: 'DEC-003', title: 't', summary: 's', rationale: 'r', status: 'proposed', "
                    "created_at: '2026-01-01T00:00:00Z', status_changed_at: '2026-01-01T00:00:00Z'}), "
                    "(:Component {id: 'CMP-CACHE', name: 'cache'})")
    with TestClient(create_app(db_path, DEMO)) as c:
        assert c.get("/api/nodes/ISS-398").status_code == 404
    assert cypher(db_path, "MATCH (n) WHERE n:Issue OR n:Migration RETURN count(n) AS n") == [{"n": 0}]


def test_environment_demo_name_with_a_foreign_path_is_not_seeded(db_path, monkeypatch):
    monkeypatch.setattr(app_module, "PROJECT_ID", DEMO)
    monkeypatch.setattr(app_module, "DB_PATH", db_path)  # as resolved from DECISIONTRACE_PROJECT + DECISIONTRACE_DB
    with TestClient(create_app()) as c:
        assert c.get("/api/health").json()["store"] == str(db_path)
    assert cypher(db_path, "MATCH (n) RETURN count(n) AS n") == [{"n": 0}]


def test_existing_demo_copy_opens_without_demo_upgrades(db_path):
    seeded(db_path)
    cypher(db_path, "MATCH (m:Migration) DELETE m")
    cypher(db_path, "MATCH (i:Issue {id:'ISS-398'}) DETACH DELETE i")
    with TestClient(create_app(db_path, DEMO)) as c:
        assert c.get("/api/decisions/DEC-014").status_code == 200 and c.get("/api/nodes/ISS-398").status_code == 404
    assert cypher(db_path, "MATCH (m:Migration) RETURN count(m) AS n") == [{"n": 0}]


def test_seed_demo_needs_the_demo_project(db_path):
    with pytest.raises(ValueError):
        create_app(db_path, "acme", seed_demo=True)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
@pytest.mark.parametrize("name", ["new-backup.rl", "decisiontrace-copy.rl"])
def test_extended_length_path_to_a_new_file_in_data_is_refused(stores, name):
    """A file that does not exist yet has no identity to compare, so only canonicalisation can tell
    that the \\\\?\\ form lands in data/ outside projects/."""
    assert not (stores / name).exists()
    with pytest.raises(ConfigError, match="directly in"):
        resolve_store("acme", _xlen(stores / name))
    with pytest.raises(ConfigError):
        resolve_store(DEMO, _xlen(stores / name))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path forms")
def test_extended_length_prefixes_are_canonicalised():
    assert config._canonical("\\\\?\\C:\\x\\y.rl") == config._canonical("C:\\x\\y.rl")
    assert config._canonical("\\\\?\\UNC\\srv\\share\\y.rl") == config._canonical("\\\\srv\\share\\y.rl")
    assert config._canonical("//?/C:/x/y.rl") == config._canonical("C:/x/y.rl")


# ---------------------------------------------------------------- C1 follow-up: a person confirms or revokes a system approval
def _resolve(c, resolution, frm="DEC-022", to="DEC-014", reason="Checked with the team."):
    return c.post(f"/api/supersessions/{frm}/{to}/resolve", json={"resolution": resolution, "actor": "Test Reviewer", "reason": reason})


def test_person_can_revoke_a_system_approval_and_then_replace_the_decision(db_path):
    """The sequence from the review: a system approval occupies DEC-014's successor slot and its
    superseded status blocks a person's replacement; revoking it frees both, keeping the history."""
    from tests.test_review_semantics import add_proposal
    _system_edge(db_path, {"actor_kind": "system", "origin": "github"})
    add_proposal(db_path, "DEC-090", "DEC-014", "Human replacement for DEC-014")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        blocked = act(c, "DEC-090", "accept_proposal", "Replace it properly.")
        assert blocked.status_code == 409 and "/resolve" in blocked.json()["detail"]  # says how to proceed
        r = _resolve(c, "revoke")
        assert r.status_code == 200 and r.json()["edge"]["state"] == "rejected"
        assert c.get("/api/decisions/DEC-014").json()["decision"]["status"] == "accepted"  # its last status set by a person
        assert c.get("/api/integrity").json()["ok"]
        assert act(c, "DEC-090", "accept_proposal", "Replace it properly.").status_code == 200
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-090"
        assert any(x["successor"]["id"] == "DEC-090" for x in c.get("/api/reassessment").json()["items"])
        assert c.get("/api/integrity").json()["ok"]
    edge = cypher(db_path, "MATCH (:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(:Decision {id:'DEC-014'}) RETURN properties(s) AS e")[0]["e"]
    assert edge["state"] == "rejected" and edge["actor_kind"] == "human" and edge["decided_by"] == "Test Reviewer"
    ev = cypher(db_path, "MATCH (e:ReviewEvent {action: 'revoke_supersession'}) RETURN properties(e) AS e")[0]["e"]
    assert (ev["replaced_decided_by"], ev["replaced_actor_kind"], ev["replaced_origin"]) == ("github-sync", "system", "github")
    st = cypher(db_path, "MATCH (:Decision {id:'DEC-014'})-[:HAS_STATE_EVENT]->(e:StateEvent {action: 'revoke_supersession'}) "
                         "RETURN e.from_state AS f, e.to_state AS t, e.actor_kind AS k")
    assert st == [{"f": "superseded", "t": "accepted", "k": "human"}]


def test_person_can_confirm_a_system_approval_as_their_own(db_path):
    _system_edge(db_path, {"actor_kind": "system", "origin": "github"})
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"] is None
        assert _resolve(c, "confirm").status_code == 200
        d = c.get("/api/decisions/DEC-014").json()
        assert d["supersessions"]["in_force"]["head"]["id"] == "DEC-022"
        t = next(t for t in d["lineage"]["transitions"] if t["from"] == "DEC-022")
        assert t["approved_by"] == {"name": "Test Reviewer", "basis": "edge", "event_id": None}
        assert any(x["successor"]["id"] == "DEC-022" for x in c.get("/api/reassessment").json()["items"])
        assert c.get("/api/integrity").json()["ok"]
        assert _resolve(c, "revoke").status_code == 409  # now a person's approval: not resolvable here
    ev = cypher(db_path, "MATCH (e:ReviewEvent {action: 'confirm_supersession'}) RETURN properties(e) AS e")[0]["e"]
    assert ev["replaced_decided_by"] == "github-sync" and ev["actor_kind"] == "human"


def test_confirm_marks_the_replaced_decision_superseded_when_the_system_did_not(db_path):
    _system_edge(db_path, {"actor_kind": "system"})
    cypher(db_path, "MATCH (t:Decision {id:'DEC-014'}) SET t.status = 'accepted'")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        r = _resolve(c, "confirm")
        assert r.status_code == 200 and [(e["from_state"], e["to_state"]) for e in r.json()["events"]] == [("accepted", "superseded")]
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"]["head"]["id"] == "DEC-022"
        assert c.get("/api/integrity").json()["ok"]


def test_confirm_refuses_a_successor_never_accepted_by_a_person(db_path):
    _approve_022_over_014(db_path, "accepted", {"origin": "github"})  # its only acceptance is automated
    cypher(db_path, "MATCH (:Decision {id:'DEC-022'})-[s:SUPERSEDES]->(:Decision {id:'DEC-014'}) SET s.actor_kind = 'system'")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        r = _resolve(c, "confirm")
        assert r.status_code == 409 and "never accepted" in r.json()["detail"]
        assert c.get("/api/decisions/DEC-014").json()["supersessions"]["in_force"] is None
        assert _resolve(c, "revoke").status_code == 200


def test_revoke_without_any_status_set_by_a_person_falls_back_to_under_review(db_path):
    seeded(db_path)
    cypher(db_path, "CREATE (:Decision {id:'DEC-080', title:'t', summary:'s', rationale:'r', status:'superseded', "
                    "created_at:'2026-01-01T00:00:00Z', status_changed_at:'2026-01-01T00:00:00Z'})")
    cypher(db_path, "MATCH (p:Decision {id:'DEC-009'}), (t:Decision {id:'DEC-080'}) CREATE (p)-[:SUPERSEDES {state:'approved', "
                    "proposed_at:'2026-11-01T00:00:00Z', decided_at:'2026-11-02T00:00:00Z', decided_by:'github-sync', "
                    "actor_kind:'system', origin:'github'}]->(t)")
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        assert _resolve(c, "revoke", "DEC-009", "DEC-080").status_code == 200
        assert c.get("/api/decisions/DEC-080").json()["decision"]["status"] == "under_review"


@pytest.mark.parametrize("setup, status", [("human", 409), ("legacy", 409), ("proposed", 409), ("missing", 404)])
def test_only_system_approvals_can_be_resolved(db_path, setup, status):
    if setup == "human":
        _system_edge(db_path, {"actor_kind": "human", "origin": "review"})
    elif setup == "legacy":
        _system_edge(db_path, {})
    else:
        seeded(db_path)  # DEC-022 -> DEC-014 is a pending proposal in the seed
    with TestClient(create_app(db_path, DEMO, seed_demo=True)) as c:
        frm = "DEC-009" if setup == "missing" else "DEC-022"
        assert _resolve(c, "revoke", frm).status_code == status
        assert _resolve(c, "confirm", frm).status_code == status


def test_resolution_must_be_confirm_or_revoke(client):
    assert _resolve(client, "approve").status_code == 422
