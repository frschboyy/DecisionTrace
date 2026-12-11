"""Idempotent, additive upgrades for stores created by an earlier version.

Nothing is deleted or overwritten; each step only fills in what is missing, so
running it on an up-to-date store is a no-op. Reseeding gives the full current
demo data; this exists so an existing store keeps working without a reset.
"""
from __future__ import annotations

from datetime import datetime, timezone

from backend.database.connection import Graph
from backend.seed import data
from backend.seed.seed import SEED_ISSUES_MARKER, create_node, create_rel

# Evidence predating the observed/recorded split: the team had it when its source was published.
_EVIDENCE_RECORDED_AT = """
MATCH (e:Evidence)-[:FROM_SOURCE]->(s:Source)
WHERE e.recorded_at IS NULL
SET e.recorded_at = s.published_at
RETURN count(e) AS n
"""

# SUPERSEDES edges with no transition history get their history from the edge itself.
_UNTRACKED_SUPERSESSIONS = """
MATCH (p:Decision)-[s:SUPERSEDES]->(t:Decision)
WHERE NOT EXISTS {
  MATCH (p)-[:HAS_REVIEW_EVENT]->(e:ReviewEvent) WHERE e.kind = 'supersession' AND e.edge_to = t.id
}
RETURN p.id AS from_id, t.id AS to_id, properties(s) AS edge
"""

_CREATE_EVENT = """
MATCH (p:Decision {id: $from_id}), (t:Decision {id: $to_id})
CREATE (e:ReviewEvent {id: $id, seq: $seq, kind: 'supersession', to_state: $to_state, effective_at: $at, recorded_at: $at,
  actor: 'migration', actor_kind: 'system', reason: $reason, origin: 'migration', action: $action, edge_from: $from_id, edge_to: $to_id})
SET e += $extra
CREATE (p)-[:HAS_REVIEW_EVENT]->(e), (t)-[:HAS_REVIEW_EVENT]->(e)
"""


def upgrade(graph: Graph, demo_project: bool = True) -> dict[str, int]:
    def write(g: Graph) -> dict[str, int]:
        evidence = g.one(_EVIDENCE_RECORDED_AT)["n"]
        seq = g.one("MATCH (e:ReviewEvent) RETURN coalesce(max(e.seq), 0) AS seq")["seq"]
        created = 0
        for row in g.query(_UNTRACKED_SUPERSESSIONS):
            edge = row["edge"]
            # A step whose timestamp is missing is skipped, never invented; the integrity check reports it.
            steps = [(None, "proposed", edge["proposed_at"], "propose")] if edge.get("proposed_at") else []
            if edge.get("state") in ("approved", "rejected") and edge.get("decided_at"):
                steps.append(("proposed", edge["state"], edge["decided_at"], "accept_proposal" if edge["state"] == "approved" else "reject_proposal"))
            for frm, to, at, action in steps:
                seq += 1
                g.query(_CREATE_EVENT, {"from_id": row["from_id"], "to_id": row["to_id"], "id": f"RE-{seq:04d}", "seq": seq,
                                        "to_state": to, "at": at, "action": action, "extra": {"from_state": frm},
                                        "reason": "Reconstructed from the SUPERSEDES edge when upgrading the store."})
                created += 1
        # Seed issues added after a store was created (e.g. ISS-398). Runs at most once per store (the
        # Migration marker records it), so an issue deleted later is never resurrected; an issue whose
        # decision or component is missing is skipped and reported by /api/integrity, never forced.
        added: list[str] = []
        # Only the demo project gets demo issues: a non-Ledgerline store never receives Ledgerline data.
        if demo_project and not g.query("MATCH (m:Migration {id: $id}) RETURN m.id AS id", {"id": SEED_ISSUES_MARKER}):
            skipped: list[str] = []
            demo = any(g.query("MATCH (n:Issue {id: $id}) RETURN n.id AS id", {"id": i["id"]}) for i in data.ISSUES)
            for i in data.ISSUES:
                if g.query("MATCH (n:Issue {id: $id}) RETURN n.id AS id", {"id": i["id"]}):
                    continue
                if not (g.query("MATCH (d:Decision {id: $id}) RETURN d.id AS id", {"id": i["decision"]})
                        and g.query("MATCH (c:Component {id: $id}) RETURN c.id AS id", {"id": i["component"]})):
                    skipped += [i["id"]] if demo else []  # not the demo store: its issues are not ours to add
                    continue
                create_node(g, "Issue", {k: v for k, v in i.items() if k not in ("decision", "component")})
                create_rel(g, "Issue", i["id"], "DEPENDS_ON", "Decision", i["decision"])
                create_rel(g, "Issue", i["id"], "IN_COMPONENT", "Component", i["component"])
                added.append(i["id"])
            g.query("CREATE (:Migration {id: $id, applied_at: $at, added: $added, skipped: $skipped})",
                    {"id": SEED_ISSUES_MARKER, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "added": added, "skipped": skipped})
        return {"evidence_recorded_at": evidence, "supersession_events": created, "issues": len(added)}

    return graph.transaction(write)
