"""Thin data-access layer: runs the statements in ``queries`` and shapes rows."""
from __future__ import annotations

from backend.database.connection import Graph
from backend.repositories import queries as Q


class GraphRepository:
    def __init__(self, graph: Graph):
        self.g = graph

    # decisions
    def list_decisions(self) -> list[dict]:
        return self.g.query(Q.LIST_DECISIONS)

    def get_decision(self, decision_id: str) -> dict | None:
        return self.g.one(Q.GET_DECISION, {"id": decision_id})

    def lineage(self, decision_id: str) -> list[dict]:
        return self.g.query(Q.DECISION_LINEAGE, {"id": decision_id})

    def supersessions(self, decision_id: str) -> dict:
        row = self.g.one(Q.DECISION_SUPERSESSIONS, {"id": decision_id}) or {}
        return {"outgoing": row.get("outgoing", []), "incoming": row.get("incoming", [])}

    # impact
    def impact(self, decision_id: str) -> dict:
        p = {"id": decision_id}
        return {
            "components": [r["component"] for r in self.g.query(Q.IMPACT_COMPONENTS, p)],
            "issues": self.g.query(Q.IMPACT_ISSUES, p),
            "pull_requests": self.g.query(Q.IMPACT_PULL_REQUESTS, p),
            "adjacent": self.g.query(Q.IMPACT_ADJACENT, p),
        }

    def superseded_dependencies(self, decision_id: str | None = None) -> list[dict]:
        return self.g.query(Q.SUPERSEDED_DEPENDENCIES, {"decision_id": decision_id})

    def rejected_dependencies(self, decision_id: str | None = None) -> list[dict]:
        return self.g.query(Q.REJECTED_DEPENDENCIES, {"decision_id": decision_id})

    def in_force(self, decision_id: str) -> dict | None:
        return self.g.one(Q.DECISION_IN_FORCE, {"id": decision_id})

    # history
    def all_events(self) -> list[dict]:
        return self.g.query(Q.ALL_STATE_EVENTS)

    def decision_events(self, decision_id: str) -> list[dict]:
        return [r["event"] for r in self.g.query(Q.DECISION_STATE_EVENTS, {"id": decision_id})]

    def next_event_seq(self) -> int:
        return self.g.one(Q.MAX_EVENT_SEQ)["seq"] + 1

    def append_event(self, **params) -> dict:
        row = self.g.one(Q.APPEND_STATE_EVENT, params)
        if row is None:
            raise LookupError(f"decision {params['decision_id']} is no longer {params['from_state']}")
        return row["event"]

    def set_supersession_state(self, from_id: str, to_id: str, expected_state: str, state: str, decided_at: str,
                               decided_by: str, decision_reason: str, *, actor_kind: str, origin: str) -> dict:
        """actor_kind and origin are required: every writer says who decided (see review.is_human)."""
        row = self.g.one(Q.SET_SUPERSESSION_STATE, {"from_id": from_id, "to_id": to_id, "expected_state": expected_state,
                                                    "state": state, "decided_at": decided_at, "decided_by": decided_by,
                                                    "decision_reason": decision_reason, "actor_kind": actor_kind,
                                                    "origin": origin})
        if row is None:
            raise LookupError(f"no {expected_state} SUPERSEDES edge {from_id} -> {to_id}, or {to_id} already has an approved successor")
        return row["edge"]

    def next_review_seq(self) -> int:
        return self.g.one(Q.MAX_REVIEW_SEQ)["seq"] + 1

    def append_review_event(self, decision_ids: list[str], extra: dict, **params) -> dict:
        row = self.g.one(Q.APPEND_REVIEW_EVENT, {"decision_ids": decision_ids, "extra": extra, **params})
        if row is None or row["linked"] != len(set(decision_ids)):
            raise LookupError(f"could not link review event to {decision_ids}")
        return row["event"]

    def decision_review_events(self, decision_id: str) -> list[dict]:
        return [r["event"] for r in self.g.query(Q.DECISION_REVIEW_EVENTS, {"id": decision_id})]

    def all_review_events(self) -> list[dict]:
        return self.g.query(Q.ALL_REVIEW_EVENTS)

    def acknowledge_evidence(self, decision_id: str, evidence_id: str, at: str, actor: str, reason: str, *,
                             actor_kind: str, origin: str, replaceable: list[str]) -> list[dict]:
        """actor_kind and origin are required (see review.is_human). replaceable: "claim_id|RELATION" keys of
        links whose existing acknowledgement is not a person's; only those may be overwritten."""
        return self.g.query(Q.ACKNOWLEDGE_EVIDENCE, {"decision_id": decision_id, "evidence_id": evidence_id,
                                                     "at": at, "actor": actor, "reason": reason, "actor_kind": actor_kind,
                                                     "origin": origin, "replaceable": replaceable})

    def set_decision_fields(self, decision_id: str, fields: dict) -> dict:
        row = self.g.one(Q.SET_DECISION_FIELDS, {"id": decision_id, "fields": fields})
        if row is None:
            raise LookupError(f"decision {decision_id} not found")
        return row["decision"]

    def mark_evidence_superseded(self, evidence_id: str, at: str, actor: str, reason: str, replacement_id: str | None) -> dict:
        row = self.g.one(Q.MARK_EVIDENCE_SUPERSEDED, {"id": evidence_id, "at": at, "actor": actor, "reason": reason,
                                                      "replacement_id": replacement_id})
        if row is None:
            raise LookupError(f"evidence {evidence_id} not found or already superseded")
        return row["evidence"]

    def retract_evidence_supersession(self, evidence_id: str) -> dict:
        row = self.g.one(Q.RETRACT_EVIDENCE_SUPERSESSION, {"id": evidence_id})
        if row is None:
            raise LookupError(f"evidence {evidence_id} not found or not superseded")
        return row["evidence"]

    def replacement_candidates(self, evidence_id: str) -> list[dict]:
        return self.g.query(Q.REPLACEMENT_CANDIDATES, {"id": evidence_id})

    # review inputs
    def proposed_supersessions(self) -> list[dict]:
        return self.g.query(Q.PROPOSED_SUPERSESSIONS)

    def challenges(self) -> list[dict]:
        return self.g.query(Q.CONTRADICTIONS)

    # evidence & sources
    def get_evidence(self, evidence_id: str) -> dict | None:
        return self.g.one(Q.GET_EVIDENCE, {"id": evidence_id})

    def list_sources(self) -> list[dict]:
        return self.g.query(Q.LIST_SOURCES)

    def get_source(self, source_id: str) -> dict | None:
        row = self.g.one(Q.GET_SOURCE, {"id": source_id})
        return row["source"] if row else None

    def source_evidence(self, source_id: str) -> list[dict]:
        return self.g.query(Q.SOURCE_EVIDENCE, {"id": source_id})

    # graph
    def node(self, node_id: str) -> dict | None:
        return self.g.one(Q.NODE, {"id": node_id})

    def node_relationships(self, node_id: str) -> tuple[list[dict], list[dict]]:
        p = {"id": node_id}
        return self.g.query(Q.NODE_OUTGOING, p), self.g.query(Q.NODE_INCOMING, p)

    def neighbourhood_edges(self, decision_id: str) -> list[dict]:
        rows: list[dict] = []
        for stmt in Q.NEIGHBOURHOOD:
            rows.extend(self.g.query(stmt, {"id": decision_id}))
        return rows

    def search(self, text: str) -> list[dict]:
        return self.g.query(Q.SEARCH, {"q": text.lower()})

    def integrity_inputs(self) -> dict:
        return {"supersessions": self.g.query(Q.INTEGRITY_SUPERSESSIONS), "decisions": self.g.query(Q.INTEGRITY_DECISIONS),
                "evidence": self.g.query(Q.INTEGRITY_EVIDENCE), "state_events": self.g.query(Q.INTEGRITY_STATE_EVENTS),
                "sources": self.g.query(Q.INTEGRITY_SOURCES), "migrations": self.g.query(Q.INTEGRITY_MIGRATIONS)}

    def counts(self) -> dict[str, int]:
        return {r["label"]: r["n"] for r in self.g.query(Q.COUNT_BY_LABEL)}
