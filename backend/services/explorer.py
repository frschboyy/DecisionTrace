"""Read-side services: decisions, impact, graph neighbourhood, evidence, sources, overview."""
from __future__ import annotations

import hashlib

from backend.config import SOURCES_DIR
from backend.repositories.graph_repository import GraphRepository
from backend.seed.data import PROJECT
from backend.services.freshness import evidence_freshness, supersession
from backend.services.history import now_iso
from backend.services.integrity import check as integrity_check
from backend.services.review import ReviewService, group_claims, is_acceptance, is_human

OPEN_ISSUE = {"open"}
OPEN_PR = {"open", "draft"}
NOT_IN_FORCE = {"proposed", "rejected", "superseded"}
LINEAGE_LIMIT = 12  # same bound family as the *1..6 traversals


def node_title(label: str, props: dict) -> str:
    return props.get("title") or props.get("name") or props.get("text") or props.get("excerpt") or props.get("id")


def to_node(label: str, props: dict) -> dict:
    return {"id": props["id"], "label": label, "title": node_title(label, props), "status": props.get("status"),
            "review_status": props.get("review_status"), "props": props}


def _reachable(start: str, step: dict[str, list[str]]) -> set[str]:
    out, todo = {start}, [start]
    while todo:
        for n in step.get(todo.pop(), []):
            if n not in out:
                out.add(n)
                todo.append(n)
    return out


def topological_lineage(ids: set[str], transitions: dict[tuple, dict]) -> tuple[list[str], list[dict]]:
    """Kahn's algorithm over approved edges, older before newer. Among decisions ready at the same
    point, the one that came into force first goes first (latest approval that made it a successor;
    creation-independent, since drafts can predate their predecessors), then id. Decisions left over
    sit on a cycle: they are appended in id order and reported."""
    preds = {d: {t["to"] for t in transitions.values() if t["from"] == d} for d in ids}
    approved_at = {d: max((t["decided_at"] or "" for t in transitions.values() if t["from"] == d), default="") for d in ids}
    order, done = [], set()
    while True:
        ready = sorted((d for d in ids if d not in done and preds[d] <= done), key=lambda d: (approved_at[d], d))
        if not ready:
            break
        order.append(ready[0])
        done.add(ready[0])
    stuck = sorted(ids - done)
    problems = [{"kind": "cycle", "decisions": stuck,
                 "explanation": f"Approved supersessions form a cycle among {', '.join(stuck)}; no decision on it can be "
                                f"in force. This needs correcting in the data."}] if stuck else []
    return order + stuck, problems


class ExplorerService:
    def __init__(self, repo: GraphRepository, reviews: ReviewService, project: dict = PROJECT):
        self.repo = repo
        self.project = project
        self.reviews = reviews

    # -------------------------------------------------------------- decisions
    def list_decisions(self, q: str | None = None, status: str | None = None,
                       component: str | None = None, needs_review: bool | None = None) -> list[dict]:
        review_ids = {i["decision"]["id"] for i in self.reviews.items()}
        for item in self.reviews.items():
            review_ids.update(p["decision"]["id"] for p in item["proposals"])
        out = []
        for row in self.repo.list_decisions():
            d = row["decision"]
            entry = {**d, "components": row["components"], "claim_count": row["claim_count"],
                     "evidence_link_count": row["evidence_link_count"], "issue_count": row["issue_count"],
                     "needs_review": d["id"] in review_ids}
            if status and d["status"] not in status.split(","):
                continue
            if component and component not in {c["id"] for c in row["components"]}:
                continue
            if needs_review is not None and entry["needs_review"] != needs_review:
                continue
            if q and q.lower() not in f"{d['id']} {d['title']} {d['summary']}".lower():
                continue
            out.append(entry)
        return out

    def decision_detail(self, decision_id: str) -> dict | None:
        row = self.repo.get_decision(decision_id)
        if row is None:
            return None
        decision = row["decision"]
        impact = self.impact(decision_id)
        ctx = self.reviews.context(decision)
        checks = self.reviews.action_checks(decision, ctx)
        claims = group_claims(self.repo.lineage(decision_id))
        history = self.repo.decision_events(decision_id)
        return {
            "decision": decision,
            "components": row["components"],
            "claims": claims,
            "stewardship": self.reviews.stewardship(decision, history, claims),
            "lineage": self.lineage(decision_id),
            "supersessions": {**self.repo.supersessions(decision_id), "in_force": self._in_force(decision)},
            "history": history,
            "impact": impact,
            "review": self.reviews.item_for(decision_id),
            "review_role": ctx["role"],
            "review_events": self.repo.decision_review_events(decision_id),
            "available_actions": [a for a, why in checks if why is None],
            "unavailable_actions": {a: why for a, why in checks if why is not None and decision["status"] not in ("superseded", "rejected")},
        }

    def _in_force(self, decision: dict) -> dict | None:
        """The decision now in force on a superseded decision's line, or None when the line's head was
        never accepted (an integrity error, reported by /api/integrity): never name a proposal."""
        if decision["status"] != "superseded":
            return None
        head = self.repo.in_force(decision["id"])
        if not head or not self._human_approved(head.pop("attribution")) or not self._can_be_in_force(head["head"]):
            return None
        return head

    @staticmethod
    def _human_approved(attribution: list[dict]) -> bool:
        """Every approved edge on the chain was approved by a person (or is unlabelled legacy). An edge
        labelled as written by a system, GitHub or an unknown kind replaces nothing (integrity reports it)."""
        return all(is_human(a) for a in attribution)

    def _can_be_in_force(self, d: dict) -> bool:
        """Status alone is not enough: the decision must also have been accepted at some point
        (a deferred or contested decision that was accepted is still in force; one never accepted, or
        accepted only by a system or migration, is not)."""
        return d["status"] not in NOT_IN_FORCE and any(is_acceptance(e) for e in self.repo.decision_events(d["id"]))

    # ----------------------------------------------------------------- impact
    def impact(self, decision_id: str) -> dict | None:
        row = self.repo.get_decision(decision_id)
        if row is None:
            return None
        d = row["decision"]
        raw = self.repo.impact(decision_id)
        dec_ref = {"id": d["id"], "label": "Decision", "title": d["title"]}
        prs_by_issue: dict[str, list[dict]] = {}
        for p in raw["pull_requests"]:
            prs_by_issue.setdefault(p["issue"]["id"], []).append(p["pull_request"])

        components = [{**c, "path": [dec_ref, {"rel": "AFFECTS", "dir": "out"},
                                     {"id": c["id"], "label": "Component", "title": c["name"]}],
                       "issue_ids": [i["issue"]["id"] for i in raw["issues"] if i["component"] and i["component"]["id"] == c["id"]]}
                      for c in raw["components"]]
        issues = [{**i["issue"], "component": i["component"], "component_affected": i["component_affected"],
                   "open": i["issue"]["status"] in OPEN_ISSUE,
                   "pull_request_ids": [p["id"] for p in prs_by_issue.get(i["issue"]["id"], [])],
                   "path": [dec_ref, {"rel": "DEPENDS_ON", "dir": "in"},
                            {"id": i["issue"]["id"], "label": "Issue", "title": i["issue"]["title"]}]}
                  for i in raw["issues"]]
        prs = [{**p["pull_request"], "issue": p["issue"], "open": p["pull_request"]["status"] in OPEN_PR,
                "path": [dec_ref, {"rel": "DEPENDS_ON", "dir": "in"},
                         {"id": p["issue"]["id"], "label": "Issue", "title": p["issue"]["title"]},
                         {"rel": "IMPLEMENTS", "dir": "in"},
                         {"id": p["pull_request"]["id"], "label": "PullRequest", "title": p["pull_request"]["title"]}]}
               for p in raw["pull_requests"]]
        adjacent = [{**a["issue"], "component": a["component"], "via_decision": a["via_decision"],
                     "path": [dec_ref, {"rel": "AFFECTS", "dir": "out"},
                              {"id": a["component"]["id"], "label": "Component", "title": a["component"]["name"]},
                              {"rel": "IN_COMPONENT", "dir": "in"},
                              {"id": a["issue"]["id"], "label": "Issue", "title": a["issue"]["title"]},
                              {"rel": "DEPENDS_ON", "dir": "out"},
                              {"id": a["via_decision"]["id"], "label": "Decision", "title": a["via_decision"]["title"]}]}
                    for a in raw["adjacent"]]
        return {
            "decision": d,
            "components": components,
            "issues": issues,
            "pull_requests": prs,
            "adjacent": adjacent,
            "summary": {
                "components": len(components),
                "issues_open": sum(1 for i in issues if i["open"]),
                "issues_closed": sum(1 for i in issues if not i["open"]),
                "pull_requests_open": sum(1 for p in prs if p["open"]),
                "pull_requests_done": sum(1 for p in prs if not p["open"]),
            },
        }

    # ---------------------------------------------------- supersession impact
    def reassessment(self, decision_id: str | None = None) -> dict:
        """Work still depending on a superseded decision, and (separately) on a rejected proposal.

        Open issues (and the PRs implementing them) are flagged as needing
        reassessment. Closed issues are counted separately as historical: a
        superseded decision is not invalid in every historical context.
        """
        items: dict[tuple[str, str], dict] = {}
        historical: dict[tuple[str, str], dict] = {}
        for r in self.repo.superseded_dependencies(decision_id):
            issue, old, head = r["issue"], r["old_decision"], r["successor"]
            if not self._human_approved(r["attribution"]) or not self._can_be_in_force(head):
                continue  # an automated approval on the chain, or a head never accepted: an integrity error, not a successor
            key = (issue["id"], old["id"])
            bucket = items if issue["status"] in OPEN_ISSUE else historical
            if key in bucket and len(bucket[key]["chain"]) <= len(r["chain"]):
                continue  # keep the shortest explanation when several chains reach the same item
            # chain runs head -> ... -> old; present it as old <- ... <- head.
            path: list[dict] = [{"id": issue["id"], "label": "Issue", "title": issue["title"]}, {"rel": "DEPENDS_ON", "dir": "out"}]
            chain = list(reversed(r["chain"]))
            hops = list(reversed(r["hops"]))
            for n, dec in enumerate(chain):
                path.append({"id": dec["id"], "label": "Decision", "title": dec["title"]})
                if n < len(hops):
                    path.append({"rel": "SUPERSEDES", "dir": "in"})
            prs = [{**p, "open": p["status"] in OPEN_PR} for p in sorted(r["pull_requests"], key=lambda p: p["id"])]
            via = " → ".join(d["id"] for d in chain[1:-1])
            bucket[key] = {
                "id": f"{issue['id']}@{old['id']}",
                "issue": issue,
                "old_decision": old,
                "successor": head,
                "chain": chain,
                "hops": hops,
                "depth": len(hops),
                "component": r["component"],
                "old_affects_component": r["old_affects_component"],
                "successor_affects_component": r["successor_affects_component"],
                "pull_requests": prs,
                "path": path,
                "explanation": (f"{issue['id']} still depends on {old['id']}, which was superseded by {head['id']}"
                                + (f" (via {via})" if via else "") + "."
                                + (f" {head['id']} also affects {r['component']['name']}." if r["component"] and r["successor_affects_component"] else "")),
            }
        flagged = sorted(items.values(), key=lambda x: (x["old_decision"]["id"], x["issue"]["id"]))
        rejected = []
        for r in self.repo.rejected_dependencies(decision_id):
            issue, dec = r["issue"], r["decision"]
            targets = ", ".join(t["id"] for t in r["targets"])
            entry = {
                "id": f"{issue['id']}@{dec['id']}", "kind": "rejected_proposal", "issue": issue, "decision": dec,
                "targets": r["targets"], "component": r["component"],
                "pull_requests": [{**p, "open": p["status"] in OPEN_PR} for p in sorted(r["pull_requests"], key=lambda p: p["id"])],
                "path": [{"id": issue["id"], "label": "Issue", "title": issue["title"]}, {"rel": "DEPENDS_ON", "dir": "out"},
                         {"id": dec["id"], "label": "Decision", "title": dec["title"]}],
                "explanation": (f"{issue['id']} depends on {dec['id']}, a proposal that was rejected"
                                + (f" on {dec['status_changed_at'][:10]}" if dec.get("status_changed_at") else "") + "."
                                + (f" It never replaced {targets}." if targets else "")
                                + " Re-plan the work against a decision in force, or close it."),
            }
            if issue["status"] in OPEN_ISSUE:  # closed work on a rejected proposal needs nothing
                rejected.append(entry)
        # Structural errors make the chain queries above return less without failing: say so.
        integrity = [p for p in integrity_check(self.repo.integrity_inputs(), now_iso()) if p["severity"] == "error"]
        return {
            "items": flagged,
            "rejected": rejected,
            "integrity": integrity,
            "historical": sorted(historical.values(), key=lambda x: x["issue"]["id"]),
            "summary": {"issues": len(flagged),
                        "pull_requests_open": len({p["id"] for x in flagged for p in x["pull_requests"] if p["open"]}),
                        "superseded_decisions": len({x["old_decision"]["id"] for x in flagged}),
                        "historical": len(historical),
                        "rejected": len(rejected)},
        }

    # ------------------------------------------------------------- lineage
    def lineage(self, decision_id: str) -> dict:
        """The approved supersessions this decision is connected to, with the reason and approver of
        every transition, the evidence behind each decision and its open work.

        Decisions are in topological order (each after everything it replaced; approval time, then id,
        breaks ties), and each one names what it replaces and what replaced it, so a merge or a branch
        is shown as such and never flattened into one chain. Pending proposals are listed separately,
        only where they touch this decision's own line (its predecessors and successors)."""
        seen, frontier = {decision_id}, [decision_id]
        transitions: dict[tuple, dict] = {}
        pending: dict[tuple, dict] = {}
        rejected: dict[tuple, dict] = {}
        attribution: dict[tuple, dict] = {}
        truncated = False
        while frontier:
            did = frontier.pop()
            sup = self.repo.supersessions(did)
            for direction, rows in (("out", sup["outgoing"]), ("in", sup["incoming"])):
                for r in rows:
                    other, edge = r["decision"]["id"], r["edge"]
                    newer, older = (did, other) if direction == "out" else (other, did)
                    entry = {"from": newer, "to": older, **{k: edge.get(k) for k in (
                        "state", "rationale", "proposed_at", "decided_at", "decided_by", "decision_reason")}}
                    # trust attribution decides approved_by but is not part of the public lineage shape
                    attribution[(newer, older)] = {k: edge.get(k) for k in ("actor_kind", "origin") if k in edge}
                    if edge["state"] == "proposed":
                        target_status = (r["decision"] if direction == "out" else self.repo.get_decision(did)["decision"])["status"]
                        entry["orphaned"] = target_status in ("superseded", "rejected")
                        pending[(newer, older)] = entry
                    elif edge["state"] == "rejected":
                        rejected[(newer, older)] = entry
                    elif edge["state"] == "approved":
                        transitions[(newer, older)] = entry
                        if other not in seen:
                            if len(seen) < LINEAGE_LIMIT:
                                seen.add(other)
                                frontier.append(other)
                            else:
                                truncated = True
        transitions = {k: t for k, t in transitions.items() if t["from"] in seen and t["to"] in seen}
        replaces = {d: sorted(t["to"] for t in transitions.values() if t["from"] == d) for d in seen}
        replaced_by = {d: sorted(t["from"] for t in transitions.values() if t["to"] == d) for d in seen}
        for key, t in transitions.items():
            t["approved_by"] = self._approver({**t, **attribution.get(key, {})})

        order, problems = topological_lineage(seen, transitions)
        problems += [{"kind": "multiple_successors", "decisions": [d, *replaced_by[d]],
                      "explanation": f"{d} has {len(replaced_by[d])} approved successors ({', '.join(replaced_by[d])}); "
                                     f"a decision should be replaced by at most one."}
                     for d in sorted(seen) if len(replaced_by[d]) > 1]
        if truncated:
            problems.append({"kind": "truncated", "decisions": [],
                             "explanation": f"Lineage limited to {LINEAGE_LIMIT} decisions; older or newer decisions on this line are not shown."})

        line = _reachable(decision_id, replaces) | _reachable(decision_id, replaced_by)
        decisions = []
        for did in order:
            d = self.repo.get_decision(did)
            claims = group_claims(self.repo.lineage(did))
            issues = self.repo.impact(did)["issues"]
            dd = d["decision"]
            decisions.append({**{k: dd.get(k) for k in ("id", "title", "status", "owner", "created_at", "status_changed_at")},
                              "replaces": replaces[did], "replaced_by": replaced_by[did], "on_line": did in line,
                              "components": [{"id": c["id"], "name": c["name"]} for c in d["components"]],
                              "evidence": [{"id": i, "relation": r} for i, r in sorted({(e["id"], e["relation"]) for c in claims for e in c["evidence"]})],
                              "open_issues": sorted(i["issue"]["id"] for i in issues if i["issue"]["status"] in OPEN_ISSUE)})
        return {"decisions": decisions,
                "transitions": sorted(transitions.values(), key=lambda t: (t["decided_at"] or "", t["from"], t["to"])),
                "pending": sorted((p for p in pending.values() if p["from"] in line or p["to"] in line),
                                  key=lambda t: (t["proposed_at"] or "", t["from"])),
                "rejected": sorted((p for p in rejected.values() if p["from"] in line or p["to"] in line),
                                   key=lambda t: (t["decided_at"] or "", t["from"])),
                "integrity": problems}

    def _approver(self, t: dict) -> dict:
        """Who approved a supersession, and where that comes from. Never guessed: the edge's
        decided_by, else the actor of the matching review event, else of the state event that
        recorded the replaced decision as superseded at that moment, else unknown. Events
        reconstructed by a store upgrade or written by a system (e.g. a GitHub sync) carry no human actor and are skipped."""
        if t.get("decided_by") and is_human(t):
            return {"name": t["decided_by"], "basis": "edge", "event_id": None}
        for e in self.repo.decision_review_events(t["from"]):
            if (e.get("kind") == "supersession" and e.get("edge_to") == t["to"] and e.get("to_state") == "approved"
                    and is_human(e) and e.get("actor")):
                return {"name": e["actor"], "basis": "review_event", "event_id": e["id"]}
        if not t.get("decided_at"):  # nothing ties a state event to this approval: do not guess
            return {"name": None, "basis": "unknown", "event_id": None}
        for e in self.repo.decision_events(t["to"]):
            if (e.get("to_state") == "superseded" and is_human(e) and e.get("actor")
                    and e.get("effective_at") == t["decided_at"]):
                return {"name": e["actor"], "basis": "state_event", "event_id": e["id"]}
        return {"name": None, "basis": "unknown", "event_id": None}

    # ------------------------------------------------------------------ graph
    def neighbourhood(self, decision_id: str) -> dict | None:
        if self.repo.get_decision(decision_id) is None:
            return None
        nodes: dict[str, dict] = {}
        edges: dict[str, dict] = {}
        for row in self.repo.neighbourhood_edges(decision_id):
            a, b = to_node(row["a_label"], row["a"]), to_node(row["b_label"], row["b"])
            nodes[a["id"]], nodes[b["id"]] = a, b
            key = f"{a['id']}|{row['type']}|{b['id']}"
            edges[key] = {"id": key, "source": a["id"], "target": b["id"], "type": row["type"], "props": row["props"]}
        now = now_iso()
        for e in edges.values():
            if e["type"] == "FROM_SOURCE" and nodes[e["source"]]["label"] == "Evidence":
                ev = nodes[e["source"]]
                ev["freshness"] = evidence_freshness(ev["props"], nodes[e["target"]]["props"].get("kind"), now)
                ev["supersession"] = supersession(ev["props"])
        return {"root": decision_id, "nodes": list(nodes.values()), "edges": list(edges.values())}

    def node(self, node_id: str) -> dict | None:
        row = self.repo.node(node_id)
        if row is None or row["label"] == "StateEvent":
            return None
        center = to_node(row["label"], row["props"])
        outgoing, incoming = self.repo.node_relationships(node_id)
        if row["label"] == "Evidence":
            src = next((r["node"] for r in outgoing if r["type"] == "FROM_SOURCE"), {})
            center["freshness"] = evidence_freshness(row["props"], src.get("kind"), now_iso())
            center["supersession"] = supersession(row["props"])
        nodes = {center["id"]: center}
        edges, rels = [], []
        for direction, rows in (("out", outgoing), ("in", incoming)):
            for r in rows:
                other = to_node(r["label"], r["node"])
                nodes[other["id"]] = other
                src, dst = (center["id"], other["id"]) if direction == "out" else (other["id"], center["id"])
                key = f"{src}|{r['type']}|{dst}"
                edges.append({"id": key, "source": src, "target": dst, "type": r["type"], "props": r["props"]})
                rels.append({"type": r["type"], "direction": direction, "props": r["props"],
                             "other": {k: other[k] for k in ("id", "label", "title", "status")}})
        return {"node": center, "relationships": rels, "nodes": list(nodes.values()), "edges": edges}

    def search(self, q: str) -> list[dict]:
        return self.repo.search(q) if q.strip() else []

    # -------------------------------------------------------------- evidence
    def evidence(self, evidence_id: str) -> dict | None:
        row = self.repo.get_evidence(evidence_id)
        if row is None:
            return None
        return {**row, "freshness": evidence_freshness(row["evidence"], row["source"].get("kind"), now_iso()),
                "supersession": supersession(row["evidence"])}

    def sources(self) -> list[dict]:
        now, out = now_iso(), []
        for r in self.repo.list_sources():
            src = r["source"]
            counts = {"stale": 0, "due_soon": 0, "unknown": 0, "superseded": 0}
            for e in self.repo.source_evidence(src["id"]):
                state = evidence_freshness(e["evidence"], src.get("kind"), now)["state"]
                if state in counts:
                    counts[state] += 1
                counts["superseded"] += bool(e["evidence"].get("superseded_at"))
            out.append({**src, "evidence_count": r["evidence_count"], "decision_ids": sorted(set(r["decision_ids"])),
                        "freshness": counts})
        return out

    def source(self, source_id: str) -> dict | None:
        src = self.repo.get_source(source_id)
        if src is None:
            return None
        path = SOURCES_DIR / src["path"]
        text = path.read_text(encoding="utf-8") if path.exists() else None
        integrity = "missing" if text is None else (
            "verified" if hashlib.sha256(text.encode()).hexdigest() == src["content_hash"] else "modified")
        now = now_iso()
        evidence = [{**r["evidence"], "links": r["links"], "freshness": evidence_freshness(r["evidence"], src.get("kind"), now),
                     "supersession": supersession(r["evidence"])} for r in self.repo.source_evidence(source_id)]
        return {"source": src, "lines": text.splitlines() if text else [], "integrity": integrity, "evidence": evidence}

    # --------------------------------------------------------------- overview
    def overview(self) -> dict:
        decisions = self.repo.list_decisions()
        statuses = [r["decision"]["status"] for r in decisions]
        reviews = self.reviews.items()
        events = self.repo.all_events()
        activity = [{"kind": "state_event", "at": r["event"].get("effective_at") or "", "decision": r["decision"], "event": r["event"]}
                    for r in events]
        for c in self.repo.challenges():
            activity.append({"kind": "evidence", "at": c["evidence"].get("recorded_at") or "", "decision": {"id": c["decision_id"]},
                             "evidence": c["evidence"], "relation": c["relation"], "claim": c["claim"], "source": c["source"]})
        titles = {r["decision"]["id"]: r["decision"]["title"] for r in decisions}
        for a in activity:
            a["decision"]["title"] = titles.get(a["decision"]["id"])
        activity.sort(key=lambda a: (a["at"], a.get("event", {}).get("seq", 0)), reverse=True)

        components: dict[str, dict] = {}
        for r in decisions:
            for c in r["components"]:
                comp = components.setdefault(c["id"], {**c, "decisions": [], "open_issues": 0, "open_pull_requests": 0, "needs_review": False})
                comp["decisions"].append({k: r["decision"][k] for k in ("id", "title", "status")})
        review_ids = {i["decision"]["id"] for i in reviews} | {p["decision"]["id"] for i in reviews for p in i["proposals"]}
        for r in decisions:
            impact = self.repo.impact(r["decision"]["id"])
            for i in impact["issues"]:
                if i["component"] and i["issue"]["status"] in OPEN_ISSUE:
                    components[i["component"]["id"]]["open_issues"] += 1
            for p in impact["pull_requests"]:
                comp_ids = [i["component"]["id"] for i in impact["issues"] if i["issue"]["id"] == p["issue"]["id"] and i["component"]]
                for cid in comp_ids:
                    if p["pull_request"]["status"] in OPEN_PR:
                        components[cid]["open_pull_requests"] += 1
            if r["decision"]["id"] in review_ids:
                for c in r["components"]:
                    components[c["id"]]["needs_review"] = True
        for comp in components.values():
            comp["last_change"] = max((a["at"] for a in activity if a["kind"] == "state_event" and a["at"]
                                       and a["decision"]["id"] in {d["id"] for d in comp["decisions"]}), default=None)

        return {
            "project": self.project,
            "metrics": {
                "accepted": statuses.count("accepted"),
                "awaiting_review": statuses.count("proposed") + statuses.count("under_review"),
                "contested": statuses.count("contested"),
                "open_reviews": len(reviews),
                "superseded": statuses.count("superseded"),
                "total": len(statuses),
                "state_events": len(events),
            },
            "counts": self.repo.counts(),
            "activity": activity[:12],
            "reviews": [{"id": i["id"], "kind": i["kind"], "decision": {k: i["decision"][k] for k in ("id", "title", "status")},
                         "reasons": i["reasons"], "lead_reason": i.get("lead_reason"), "target_in_force": i.get("target_in_force", False), "opened_at": i["opened_at"],
                         "proposals": [{k: p["decision"][k] for k in ("id", "title", "status")} for p in i["proposals"]],
                         "challenge_count": sum(1 for c in i["challenges"] if c["relation"] == "CONTRADICTS"),
                         "open_issue_count": len(i["impact"]["open_issues"])} for i in reviews],
            "components": sorted(components.values(), key=lambda c: c["last_change"] or "", reverse=True),
        }
