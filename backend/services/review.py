"""Review queue derivation and human review actions.

Nothing in this module changes a decision's state automatically. The queue is
*derived* from graph facts; state only changes through ``apply_action`` or
``acknowledge``, which a person triggers, which require a reason, and which
append events rather than overwriting history.

Two different kinds of decision can be under review, and they get different
actions:

- A **proposal**: a decision with an outgoing ``SUPERSEDES {state:'proposed'}``
  edge (or a brand-new decision that was never accepted). Only proposals can
  be accepted or rejected.
- An **existing decision under reconsideration**: a decision that was accepted
  and is now challenged. It can be kept under review, marked contested or
  reaffirmed, never "accepted as a proposal".

A decision needs review when any of these hold:
- another decision proposes to supersede it (folded into its item);
- evidence CONTRADICTS one of its claims, was recorded after the decision was
  first accepted, and has not been explicitly acknowledged;
- its status is 'contested' or 'under_review';
- its scheduled review date has passed (or is near) and nobody has assessed it since;
- evidence supporting it became stale or was marked superseded after it was last assessed.
None of these change the decision's status: they only put it in front of a person.
A proposal whose target can no longer be superseded (the target is rejected or
already superseded) gets its own "orphaned proposal" item, so it never
silently disappears.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend import config
from backend.repositories.graph_repository import GraphRepository
from backend.services.freshness import decision_concerns, evidence_freshness, supersession
from backend.services.history import now_iso

TERMINAL = {"superseded", "rejected"}
UNDER_REVIEW = {"contested", "under_review"}
PROPOSAL_ACTIONS = {"accept_proposal", "reject_proposal"}

ACTIONS = {
    # action: (allowed from-states, to-state)
    "accept_proposal": ({"proposed", "under_review"}, "accepted"),
    "reject_proposal": ({"proposed", "under_review"}, "rejected"),
    "keep_under_review": ({"proposed", "under_review", "accepted", "contested"}, "under_review"),
    "mark_contested": ({"accepted", "under_review"}, "contested"),
    "reaffirm": ({"accepted", "contested", "under_review"}, "accepted"),
}


class ReviewError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def acknowledgement(props: dict | None) -> dict | None:
    props = props or {}
    if not props.get("reviewed_at"):
        return None
    return {"reviewed_at": props["reviewed_at"], "reviewed_by": props.get("reviewed_by"), "note": props.get("review_note")}


def group_claims(rows: list[dict], now: str | None = None) -> list[dict]:
    """Group lineage rows (one per evidence->claim edge) under their claims."""
    now = now or now_iso()
    claims: dict[str, dict] = {}
    for row in rows:
        claim = claims.setdefault(row["claim"]["id"], {**row["claim"], "evidence": []})
        if row["evidence"] is not None:
            claim["evidence"].append({**row["evidence"], "relation": row["relation"],
                                      "rationale": (row["relation_props"] or {}).get("rationale"),
                                      "acknowledgement": acknowledgement(row["relation_props"]),
                                      "source": row["source"],
                                      "freshness": evidence_freshness(row["evidence"], row["source"]["kind"], now),
                                      "supersession": supersession(row["evidence"])})
    return list(claims.values())


def last_assessed(events: list[dict]) -> dict | None:
    """The latest human assessment of a decision: any status transition or reaffirmation after it was
    created. Being superseded as a side effect of accepting another decision does not count."""
    assessed = [e for e in events if e.get("from_state") is not None and e.get("action") != "superseded_by_proposal"]
    return assessed[-1] if assessed else None


def created_by(events: list[dict]) -> str | None:
    """Who recorded the decision: the actor of its creation event (no from_state). None when that
    event is missing or was reconstructed by a migration, so authorship is never guessed."""
    first = next((e for e in events if e.get("from_state") is None), None)
    if first is None or first.get("origin") == "migration" or not first.get("actor"):
        return None
    return first["actor"]


def schedule_state(next_review_at: str | None, assessed_at: str | None, now: str) -> str | None:
    """overdue / due_soon / scheduled, or None when no review is scheduled. A review counts as done
    when the decision was assessed on or after its scheduled date."""
    if not next_review_at:
        return None
    if assessed_at and assessed_at >= next_review_at:
        return "done"
    if now >= next_review_at:
        return "overdue"
    soon = datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(days=config.REVIEW_DUE_SOON_DAYS)
    return "due_soon" if soon.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") >= next_review_at else "scheduled"


class ReviewService:
    def __init__(self, repo: GraphRepository):
        self.repo = repo

    # ------------------------------------------------------------- context
    def _accepted_at(self, decision_id: str) -> str | None:
        accepted = [e["effective_at"] for e in self.repo.decision_events(decision_id) if e["to_state"] == "accepted"]
        return accepted[0] if accepted else None

    def context(self, decision: dict) -> dict:
        """Classify a decision for review: proposal or existing decision."""
        status = decision["status"]
        pending = [s for s in self.repo.supersessions(decision["id"])["outgoing"] if s["edge"]["state"] == "proposed"]
        accepted_at = self._accepted_at(decision["id"])
        is_proposal = status not in TERMINAL and (bool(pending) or (accepted_at is None and status in ("proposed", "under_review")))
        blocked_targets = [s["decision"] for s in pending if s["decision"]["status"] in TERMINAL]
        return {"role": "proposal" if is_proposal else ("existing" if status not in TERMINAL else "closed"),
                "pending_targets": [s["decision"] for s in pending], "blocked_targets": blocked_targets,
                "accepted_at": accepted_at}

    def _baseline(self, decision: dict, accepted_at: str | None) -> str:
        """Evidence recorded after this point was not available when the decision was accepted."""
        return accepted_at or decision.get("created_at") or ""

    def _challenge_rows(self, decision_id: str) -> list[dict]:
        return [r for r in self.repo.challenges() if r["decision_id"] == decision_id]

    def open_contradictions(self, decision: dict, rows: list[dict], accepted_at: str | None) -> list[dict]:
        baseline = self._baseline(decision, accepted_at)
        return [c for c in rows if c["relation"] == "CONTRADICTS" and c["evidence"]["recorded_at"] > baseline
                and acknowledgement(c["relation_props"]) is None]

    def available_actions(self, decision: dict, ctx: dict | None = None) -> list[str]:
        return [a for a, _why in self.action_checks(decision, ctx or self.context(decision)) if _why is None]

    def action_checks(self, decision: dict, ctx: dict) -> list[tuple[str, str | None]]:
        """Every action with the reason it is not allowed (None when allowed)."""
        status, did = decision["status"], decision["id"]
        out = []
        for action, (allowed, _to) in ACTIONS.items():
            why = None
            if status not in allowed:
                why = f"'{action}' is not allowed while {did} is {status}"
            elif action in PROPOSAL_ACTIONS and ctx["role"] != "proposal":
                why = (f"{did} is an existing decision under reconsideration, not a proposal; "
                       f"'{action}' applies only to a decision proposing to supersede another")
            elif action == "accept_proposal" and ctx["blocked_targets"]:
                t = ctx["blocked_targets"][0]
                why = f"{did} cannot be accepted as a replacement: its target {t['id']} is already {t['status']}"
            elif action in ("mark_contested", "reaffirm") and ctx["role"] == "proposal":
                why = f"'{action}' applies to an accepted decision; {did} is a proposal"
            elif action == "reaffirm" and ctx["accepted_at"] is None:
                why = f"{did} was never accepted, so it cannot be reaffirmed"
            out.append((action, why))
        return out

    # ----------------------------------------------------------- derivation
    def items(self) -> list[dict]:
        decisions = {r["decision"]["id"]: r for r in self.repo.list_decisions()}
        proposals: dict[str, list[dict]] = {}
        orphaned: dict[str, list[dict]] = {}
        for row in self.repo.proposed_supersessions():
            if row["target"]["status"] in TERMINAL:
                orphaned.setdefault(row["proposal"]["id"], []).append(row)
            else:
                proposals.setdefault(row["target"]["id"], []).append(row)
        proposers = {p["proposal"]["id"] for rows in proposals.values() for p in rows}
        challenge_rows: dict[str, list[dict]] = {}
        for row in self.repo.challenges():
            challenge_rows.setdefault(row["decision_id"], []).append(row)

        items = []
        for dec_id, row in decisions.items():
            d = row["decision"]
            if d["status"] in TERMINAL:
                continue
            if dec_id in orphaned:
                items.append(self._orphan_item(row, orphaned[dec_id]))
                continue
            if dec_id in proposers:
                continue  # reviewed inside the item of the decision it would replace
            accepted_at = self._accepted_at(dec_id)
            open_challenges = self.open_contradictions(d, challenge_rows.get(dec_id, []), accepted_at)
            steward = self.stewardship(d)
            reasons = []
            if proposals.get(dec_id):
                reasons.append("competing_proposal")
            if open_challenges:
                reasons.append("contradicting_evidence")
            if d["status"] in UNDER_REVIEW:
                reasons.append(f"status_{d['status']}")
            if steward["schedule"] in ("overdue", "due_soon"):
                reasons.append(f"review_{steward['schedule']}")
            if any(c["needs_review"] for c in steward["evidence_concerns"]):
                reasons.append("evidence_freshness")
            if not reasons:
                continue
            items.append(self._build_item(row, reasons, proposals.get(dec_id, []), challenge_rows.get(dec_id, []),
                                          open_challenges, accepted_at, steward))
        items.sort(key=lambda i: i["opened_at"], reverse=True)
        return items

    def stewardship(self, decision: dict, events: list[dict] | None = None, claims: list[dict] | None = None,
                    now: str | None = None) -> dict:
        """Ownership, authorship, last assessment, review schedule and evidence concerns for one decision."""
        now = now or now_iso()
        events = self.repo.decision_events(decision["id"]) if events is None else events
        claims = group_claims(self.repo.lineage(decision["id"]), now) if claims is None else claims
        assessed = last_assessed(events)
        assessed_at = assessed["effective_at"] if assessed else None
        terminal = decision["status"] in TERMINAL
        return {
            "owner": decision.get("owner") or None,
            "created_by": created_by(events),
            "last_assessed": assessed and {k: assessed.get(k) for k in ("id", "effective_at", "actor", "to_state", "action")},
            "next_review_at": decision.get("next_review_at"),
            "schedule": None if terminal else schedule_state(decision.get("next_review_at"), assessed_at, now),
            "evidence_concerns": [] if terminal else decision_concerns(claims, assessed_at),
        }

    def item_for(self, decision_id: str) -> dict | None:
        for item in self.items():
            if item["decision"]["id"] == decision_id or any(p["decision"]["id"] == decision_id for p in item["proposals"]):
                return item
        return None

    def _orphan_item(self, row: dict, links: list[dict]) -> dict:
        d = row["decision"]
        targets = []
        for link in links:
            t = link["target"]
            by = link["target_superseded_by"]
            why = (f"{t['id']} was superseded by {by[0]['decision']['id']}" if t["status"] == "superseded" and by
                   else f"{t['id']} is {t['status']}")
            targets.append({"decision": {k: t[k] for k in ("id", "title", "status")}, "edge": link["edge"],
                            "superseded_by": by, "explanation": why})
        explanation = (f"{d['id']} proposes to supersede {', '.join(t['decision']['id'] for t in targets)}, but "
                       f"{'; '.join(t['explanation'] for t in targets)}. A decision that is no longer in force cannot be "
                       f"superseded, so this proposal cannot be accepted as written. Reject it, or keep it under review "
                       f"while it is re-scoped. Its proposal history is kept.")
        return {
            "id": f"RV-{d['id']}",
            "kind": "orphaned_proposal",
            "decision": {**d, "components": row["components"]},
            "reasons": ["orphaned_proposal"],
            "explanation": explanation,
            "orphaned_targets": targets,
            "opened_at": max(link["edge"]["proposed_at"] for link in links),
            "existing_claims": group_claims(self.repo.lineage(d["id"])),
            "proposals": [],
            "challenges": [],
            "impact": self._impact_summary(d["id"]),
        }

    def _impact_summary(self, decision_id: str) -> dict:
        impact = self.repo.impact(decision_id)
        return {
            "components": impact["components"],
            "open_issues": [i["issue"] for i in impact["issues"] if i["issue"]["status"] == "open"],
            "issues_total": len(impact["issues"]),
            "open_pull_requests": [p["pull_request"] for p in impact["pull_requests"] if p["pull_request"]["status"] in ("open", "draft")],
            "pull_requests_total": len(impact["pull_requests"]),
        }

    def challenge_state(self, decision: dict, relation_props: dict | None, events: list[dict]) -> dict:
        """Acknowledgement semantics for one challenging evidence link.

        unreviewed   - nobody has explicitly acknowledged it;
        unresolved   - acknowledged, but the decision is still under review or contested;
        resolved     - acknowledged, and a later review action settled the decision
                       (reaffirmed, superseded, rejected...);
        acknowledged - acknowledged; no status change was needed.
        """
        ack = acknowledgement(relation_props)
        if ack is None:
            return {"state": "unreviewed"}
        if decision["status"] in UNDER_REVIEW:
            return {"state": "unresolved", **ack}
        outcome = next((e for e in events if e.get("origin") == "review" and e["effective_at"] >= ack["reviewed_at"]
                        and (e["to_state"] != e.get("from_state") or e.get("action") == "reaffirm")), None)
        if outcome:
            return {"state": "resolved", **ack, "outcome": {k: outcome.get(k) for k in ("id", "action", "to_state", "effective_at")}}
        return {"state": "acknowledged", **ack}

    def _build_item(self, row: dict, reasons: list[str], proposals: list[dict], challenges: list[dict],
                    open_challenges: list[dict], accepted_at: str | None, steward: dict) -> dict:
        d = row["decision"]
        existing_claims = group_claims(self.repo.lineage(d["id"]))
        proposal_views = []
        for p in proposals:
            p_claims = group_claims(self.repo.lineage(p["proposal"]["id"]))
            existing_subjects = {c["subject"]: c for c in existing_claims}
            differences = []
            for pc in p_claims:
                ec = existing_subjects.get(pc["subject"])
                differences.append({"subject": pc["subject"], "existing_claim": ec and {"id": ec["id"], "text": ec["text"]},
                                    "proposal_claim": {"id": pc["id"], "text": pc["text"]}})
            proposal_views.append({"decision": p["proposal"], "edge": p["edge"], "claims": p_claims,
                                   "differences": differences})
        events = self.repo.decision_events(d["id"])
        baseline = self._baseline(d, accepted_at)
        open_ids = {(c["evidence"]["id"], c["claim"]["id"]) for c in open_challenges}
        challenge_views = [{"relation": c["relation"], "rationale": (c["relation_props"] or {}).get("rationale"),
                            "claim": c["claim"], "evidence": c["evidence"], "source": c["source"],
                            "unreviewed": (c["evidence"]["id"], c["claim"]["id"]) in open_ids,
                            "acknowledgement": self.challenge_state(d, c["relation_props"], events)}
                           for c in challenges if c["evidence"]["recorded_at"] > baseline]
        opened = [c["evidence"]["recorded_at"] for c in open_challenges] + [p["edge"]["proposed_at"] for p in proposals]
        if d["status"] in UNDER_REVIEW:
            opened.append(d["status_changed_at"])
        if "review_overdue" in reasons or "review_due_soon" in reasons:
            opened.append(min(d["next_review_at"], now_iso()))
        opened += [c["since"] for c in steward["evidence_concerns"] if c["needs_review"]]
        kind = "proposal_review" if proposals else "reconsideration"
        return {
            "id": f"RV-{d['id']}",
            "kind": kind,
            "decision": {**d, "components": row["components"]},
            "reasons": reasons,
            "explanation": self._explain(d, kind, proposals, challenge_views, steward),
            "stewardship": steward,
            "opened_at": max(opened) if opened else d["status_changed_at"],
            "existing_claims": existing_claims,
            "proposals": proposal_views,
            "challenges": challenge_views,
            "impact": self._impact_summary(d["id"]),
        }

    @staticmethod
    def _explain(d: dict, kind: str, proposals: list[dict], challenges: list[dict], steward: dict) -> str:
        parts = []
        if kind == "proposal_review":
            ids = ", ".join(p["proposal"]["id"] for p in proposals)
            parts.append(f"{ids} propose{'s' if len(proposals) == 1 else ''} to supersede {d['id']}. "
                         f"{d['id']} stays in force until a reviewer accepts one.")
            if len(proposals) > 1:
                parts.append("These proposals compete: accepting one leaves the others as orphaned proposals that must be rejected or re-scoped.")
        else:
            parts.append(f"{d['id']} is an existing decision being reconsidered. It is not a proposal, so it can be "
                         f"kept under review, marked contested or reaffirmed, but not accepted or rejected.")
        contra = [c for c in challenges if c["relation"] == "CONTRADICTS"]
        quals = [c for c in challenges if c["relation"] == "QUALIFIES"]
        same_claim = {c["claim"]["id"] for c in contra} & {c["claim"]["id"] for c in quals}
        if same_claim:
            cid = sorted(same_claim)[0]
            parts.append(f"The evidence pulls in different directions on {cid}: "
                         f"{', '.join(c['evidence']['id'] for c in contra if c['claim']['id'] == cid)} contradicts it, while "
                         f"{', '.join(c['evidence']['id'] for c in quals if c['claim']['id'] == cid)} only qualifies it "
                         f"(the claim holds under some conditions).")
        if steward["schedule"] == "overdue":
            parts.append(f"Its scheduled review on {steward['next_review_at'][:10]} has passed and it has not been assessed since.")
        elif steward["schedule"] == "due_soon":
            parts.append(f"Its scheduled review on {steward['next_review_at'][:10]} is coming up.")
        flagged = sorted({f"{c['evidence_id']} ({c['kind']})" for c in steward["evidence_concerns"] if c["needs_review"]})
        if flagged:
            parts.append(f"Supporting evidence needs a re-check since the decision was last assessed: {', '.join(flagged)}. "
                         f"Old evidence is not necessarily wrong: re-check it, then reaffirm or reconsider the decision.")
        return " ".join(parts)

    # -------------------------------------------------------------- actions
    def apply_action(self, decision_id: str, action: str, actor: str, reason: str,
                     acknowledge: list[str] | None = None) -> dict:
        if action not in ACTIONS:
            raise ReviewError(f"unknown action '{action}'", 400)
        row = self.repo.get_decision(decision_id)
        if row is None:
            raise ReviewError(f"decision {decision_id} not found", 404)
        decision = row["decision"]
        ctx = self.context(decision)
        why = dict(self.action_checks(decision, ctx))[action]
        if why:
            raise ReviewError(why)
        acknowledge = list(dict.fromkeys(acknowledge or []))
        if action == "reaffirm":
            pending = {c["evidence"]["id"] for c in self.open_contradictions(decision, self._challenge_rows(decision_id), ctx["accepted_at"])}
            missing = sorted(pending - set(acknowledge))
            if missing:
                raise ReviewError(f"reaffirming {decision_id} requires acknowledging the contradicting evidence first: {', '.join(missing)}")
        _allowed, to_state = ACTIONS[action]
        at = now_iso()

        def write(_g) -> dict:
            review_events = [e for ev in acknowledge for e in self._acknowledge(decision_id, ev, at, actor, reason)]
            events = [self._event(decision_id, decision["status"], to_state, at, actor, reason, action)]
            if action in PROPOSAL_ACTIONS:
                for target in ctx["pending_targets"]:
                    new_edge_state = "approved" if action == "accept_proposal" else "rejected"
                    self.repo.set_supersession_state(decision_id, target["id"], "proposed", new_edge_state, at, actor, reason)
                    review_events.append(self._review_event(
                        [decision_id, target["id"]], "supersession", new_edge_state, at, actor, reason, action,
                        {"from_state": "proposed", "edge_from": decision_id, "edge_to": target["id"]}))
                    if action == "accept_proposal":
                        events.append(self._event(target["id"], target["status"], "superseded", at, actor,
                                                  f"Superseded by {decision_id}: {reason}", "superseded_by_proposal"))
            return {"events": events, "review_events": review_events}

        result = self.repo.g.transaction(write)
        updated = self.repo.get_decision(decision_id)["decision"]
        return {"decision": updated, **result}

    def acknowledge(self, decision_id: str, evidence_id: str, actor: str, reason: str) -> dict:
        if self.repo.get_decision(decision_id) is None:
            raise ReviewError(f"decision {decision_id} not found", 404)
        links = [c for c in self._challenge_rows(decision_id) if c["evidence"]["id"] == evidence_id]
        if not links:
            raise ReviewError(f"{evidence_id} does not contradict or qualify a claim of {decision_id}", 404)
        if all(acknowledgement(c["relation_props"]) for c in links):
            raise ReviewError(f"{evidence_id} was already acknowledged for {decision_id}")
        at = now_iso()
        events = self.repo.g.transaction(lambda _g: self._acknowledge(decision_id, evidence_id, at, actor, reason))
        return {"decision": self.repo.get_decision(decision_id)["decision"], "events": [], "review_events": events}

    def _acknowledge(self, decision_id: str, evidence_id: str, at: str, actor: str, reason: str) -> list[dict]:
        rows = self.repo.acknowledge_evidence(decision_id, evidence_id, at, actor, reason)
        if not rows:
            raise ReviewError(f"{evidence_id} has no unacknowledged challenge to {decision_id}")
        return [self._review_event([decision_id], "acknowledgement", "acknowledged", at, actor, reason, "acknowledge_evidence",
                                   {"evidence_id": evidence_id, "claim_id": r["claim_id"], "relation": r["relation"]})
                for r in rows]

    def _event(self, decision_id: str, frm: str, to: str, at: str, actor: str, reason: str, action: str) -> dict:
        seq = self.repo.next_event_seq()
        return self.repo.append_event(decision_id=decision_id, id=f"SE-{seq:04d}", seq=seq, from_state=frm, to_state=to,
                                      effective_at=at, recorded_at=at, actor=actor, reason=reason, origin="review", action=action)

    # ------------------------------------------- stewardship and evidence edits
    def update_stewardship(self, decision_id: str, actor: str, reason: str | None, changes: dict) -> dict:
        """Change owner and/or next review date. Every changed field appends a ReviewEvent with its
        previous and new value; the decision's status is never touched."""
        row = self.repo.get_decision(decision_id)
        if row is None:
            raise ReviewError(f"decision {decision_id} not found", 404)
        d = row["decision"]
        if changes.get("next_review_at") and d["status"] in TERMINAL:
            raise ReviewError(f"{decision_id} is {d['status']}; a decision no longer in force cannot be scheduled for review")
        diff = {k: v for k, v in changes.items() if d.get(k) != v}
        if not diff:
            raise ReviewError("nothing changed: the new values equal the current ones", 422)
        at = now_iso()

        def write(_g) -> list[dict]:
            self.repo.set_decision_fields(decision_id, diff)
            return [self._review_event([decision_id], "metadata_change", "changed", at, actor, reason or "", "update_" + k,
                                       {"field": k, "previous_value": d.get(k), "new_value": v}) for k, v in diff.items()]

        events = self.repo.g.transaction(write)
        return {"decision": self.repo.get_decision(decision_id)["decision"], "events": [], "review_events": events}

    def supersede_evidence(self, evidence_id: str, actor: str, reason: str, replacement_id: str | None) -> dict:
        """Record that newer evidence replaces this one. The evidence and all its links stay in the
        graph (its contribution to earlier decisions is history); it is only flagged."""
        row = self.repo.get_evidence(evidence_id)
        if row is None:
            raise ReviewError(f"evidence {evidence_id} not found", 404)
        if row["evidence"].get("superseded_at"):
            raise ReviewError(f"{evidence_id} was already marked superseded on {row['evidence']['superseded_at'][:10]}")
        if replacement_id is not None:
            if replacement_id == evidence_id:
                raise ReviewError("evidence cannot replace itself", 422)
            if self.repo.get_evidence(replacement_id) is None:
                raise ReviewError(f"replacement evidence {replacement_id} not found", 404)
        at = now_iso()
        decision_ids = sorted({d["id"] for link in row["links"] for d in link["decisions"]})

        def write(_g) -> list[dict]:
            self.repo.mark_evidence_superseded(evidence_id, at, actor, reason, replacement_id)
            return [self._review_event(decision_ids, "evidence_supersession", "superseded", at, actor, reason,
                                       "supersede_evidence", {"evidence_id": evidence_id, "replacement_id": replacement_id})]

        events = self.repo.g.transaction(write)
        return {"evidence": self.repo.get_evidence(evidence_id)["evidence"], "review_events": events}

    def _review_event(self, decision_ids: list[str], kind: str, to_state: str, at: str, actor: str, reason: str,
                      action: str, extra: dict) -> dict:
        seq = self.repo.next_review_seq()
        return self.repo.append_review_event(decision_ids, extra, id=f"RE-{seq:04d}", seq=seq, kind=kind, to_state=to_state,
                                             effective_at=at, recorded_at=at, actor=actor, reason=reason, origin="review",
                                             action=action)
