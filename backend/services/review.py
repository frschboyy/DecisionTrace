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

from datetime import date, timedelta

from backend import config
from backend.repositories.graph_repository import GraphRepository
from backend.services.freshness import _dt, decision_concerns, evidence_freshness, supersession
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
    """A person's acknowledgement of challenging evidence, or None. One written by a system, GitHub or an
    unknown kind is not one (is_human); an unlabelled one is legacy and keeps its v2.1 meaning."""
    props = props or {}
    if not props.get("reviewed_at") or not is_human({"actor_kind": props.get("reviewed_kind"),
                                                      "origin": props.get("reviewed_origin")}):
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


# Review actions that conclude something about a decision. keep_under_review defers; being
# superseded is a side effect of accepting another decision. Neither is an assessment.
CONCLUSIVE_ACTIONS = {"accept_proposal", "reject_proposal", "mark_contested", "reaffirm"}


# The only origins a person's judgement is written with: the review UI, and the demo seed.
# An allowlist, so a new or misspelt automated origin (github, github-app, ci, sync...) fails safe.
HUMAN_ORIGINS = {"review", "seed"}


def _norm(value):
    return value.strip().lower() if isinstance(value, str) else value


def is_human(e: dict) -> bool:
    """Trust boundary for automated writes, applied to events and SUPERSEDES edges alike.
    - actor_kind set: human only if it is "human" (any case) and the origin is a human origin;
      "system", "bot", or anything unknown is not.
    - actor_kind missing (a v2.1 or earlier record, never rewritten): its v2.1 meaning, human, when
      the origin is missing (edges) or a human origin; never for migration, github or unknown origins.
    An actor name (decided_by, actor) is never evidence either way."""
    kind, origin = _norm(e.get("actor_kind")), _norm(e.get("origin"))
    if kind is None:
        return origin is None or origin in HUMAN_ORIGINS
    return kind == "human" and origin in HUMAN_ORIGINS


def is_dated(e: dict) -> bool:
    """effective_at is a readable date or timestamp (the shared freshness parser; date-only and naive
    values are UTC). Blank, malformed or non-string values are not, and no date is ever substituted."""
    return _dt(e.get("effective_at")) is not None


def is_acceptance(e: dict) -> bool:
    """A valid acceptance: a dated, human transition to accepted. A decision without one was never
    accepted (it is still a proposal by role) and cannot be in force, whatever its status or edges say."""
    return e.get("to_state") == "accepted" and is_dated(e) and is_human(e)


def is_assessment(e: dict) -> bool:
    if e.get("from_state") is None or e.get("to_state") in ("superseded", "under_review"):
        return False
    if not is_human(e) or not is_dated(e):  # automated, reconstructed or undatable: not a human assessment
        return False
    if e.get("action"):
        return e["action"] in CONCLUSIVE_ACTIONS
    return e["to_state"] != e["from_state"]  # seed/legacy events carry no action: a real status change


def last_assessed(events: list[dict]) -> dict | None:
    """The latest human assessment of a decision: a conclusive review action or status change."""
    assessed = [e for e in events if is_assessment(e)]
    return assessed[-1] if assessed else None


def created_by(events: list[dict]) -> str | None:
    """Who recorded the decision: the actor of its creation event (no from_state). None when that
    event is missing or was reconstructed by a migration, so authorship is never guessed."""
    first = next((e for e in events if e.get("from_state") is None), None)
    if first is None or not is_human(first) or not first.get("actor"):
        return None
    return first["actor"]


def schedule_state(next_review_at: str | None, assessed_at: str | None, now: str, scheduled_at: str | None = None) -> str | None:
    """scheduled / due_soon / due_today / overdue / done, or None when no review is scheduled.

    Dates are UTC calendar days: a review is due through the whole of its day and overdue only from
    the next one. It counts as done when the decision was assessed on or after its scheduled day and
    after the review was scheduled (an assessment made before someone set the date does not answer it)."""
    if not next_review_at:
        return None
    due, today = next_review_at[:10], now[:10]
    if assessed_at and assessed_at >= max(due, scheduled_at or ""):
        return "done"
    if today > due:
        return "overdue"
    if today == due:
        return "due_today"
    soon = (date.fromisoformat(today) + timedelta(days=config.REVIEW_DUE_SOON_DAYS)).isoformat()
    return "due_soon" if due <= soon else "scheduled"


# Queue urgency: the lowest rank among an item's reasons decides its place, and that reason leads.
# Proposals never outrank a due review; a proposal's own schedule and contradictions rank like the decision's.
PRIORITY = {"review_overdue": 0, "proposal_review_overdue": 0,
            "contradicting_evidence": 1, "status_contested": 1, "proposal_contradiction": 1,
            "review_due_today": 2, "proposal_review_due_today": 2,
            "review_due_soon": 3, "proposal_review_due_soon": 3,
            "evidence_freshness": 4, "proposal_evidence": 4,
            "competing_proposal": 5, "orphaned_proposal": 5,
            "status_under_review": 6}
DUE = ("overdue", "due_today", "due_soon")


class ReviewService:
    def __init__(self, repo: GraphRepository):
        self.repo = repo

    # ------------------------------------------------------------- context
    def _accepted_at(self, decision_id: str) -> str | None:
        accepted = [e["effective_at"] for e in self.repo.decision_events(decision_id) if is_acceptance(e)]
        return accepted[0] if accepted else None

    def context(self, decision: dict) -> dict:
        """Classify a decision for review: proposal or existing decision."""
        status = decision["status"]
        pending = [s for s in self.repo.supersessions(decision["id"])["outgoing"] if s["edge"]["state"] == "proposed"]
        accepted_at = self._accepted_at(decision["id"])
        # Never validly accepted = still a proposal, whatever the status string says (the same rule as
        # in force and the integrity check). An accepted decision proposing to replace another is also one.
        is_proposal = status not in TERMINAL and (bool(pending) or accepted_at is None)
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
        # a missing recorded_at is unknown, not "recorded after baseline"; the integrity check reports it
        return [c for c in rows if c["relation"] == "CONTRADICTS" and (c["evidence"].get("recorded_at") or "") > baseline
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
                approvals = [r for r in self.repo.supersessions(t["id"])["incoming"] if r["edge"].get("state") == "approved"]
                if approvals and not any(is_human(r["edge"]) for r in approvals):
                    by = ", ".join(r["decision"]["id"] for r in approvals)
                    why += (f", but only by an approval not made by a person ({by}). A person can confirm or revoke it first: "
                            f"POST /api/supersessions/{{from}}/{t['id']}/resolve")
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
                items.append(self._orphan_item(row, orphaned[dec_id], challenge_rows.get(dec_id, [])))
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
            if steward["schedule"] in DUE:
                reasons.append(f"review_{steward['schedule']}")
            if any(c["needs_review"] for c in steward["evidence_concerns"]):
                reasons.append("evidence_freshness")
            # A proposal is reviewed inside its target's item, so its own schedule, contradictions and
            # evidence concerns are carried there (naming the proposal) rather than lost.
            proposal_state = {}
            for p in proposals.get(dec_id, []):
                ps = self.stewardship(p["proposal"])
                proposal_state[p["proposal"]["id"]] = {
                    "stewardship": ps,
                    "open_contradictions": [c["evidence"]["id"] for c in self.open_contradictions(
                        p["proposal"], challenge_rows.get(p["proposal"]["id"], []), None)]}
            proposal_concerns = {pid: st["stewardship"]["evidence_concerns"] for pid, st in proposal_state.items()}
            for sched in DUE:
                if any(st["stewardship"]["schedule"] == sched for st in proposal_state.values()):
                    reasons.append(f"proposal_review_{sched}")
            if any(st["open_contradictions"] for st in proposal_state.values()):
                reasons.append("proposal_contradiction")
            if any(c["needs_review"] for cs in proposal_concerns.values() for c in cs):
                reasons.append("proposal_evidence")
            if not reasons:
                continue
            items.append(self._build_item(row, reasons, proposals.get(dec_id, []), challenge_rows.get(dec_id, []),
                                          open_challenges, accepted_at, steward, proposal_concerns, proposal_state))
        for item in items:
            item["lead_reason"] = min(item["reasons"], key=lambda r: PRIORITY.get(r, 9))
            item["priority"] = PRIORITY.get(item["lead_reason"], 9)
        # Most urgent first; within a rank the earliest relevant date (the review date for schedule
        # reasons, else when the item opened), then id, so the order is the same on every run.
        items.sort(key=lambda i: (i["priority"], self._relevant_date(i), i["decision"]["id"]))
        return items

    @staticmethod
    def _relevant_date(item: dict) -> str:
        lead = item["lead_reason"]
        if lead.startswith("review_"):
            return (item["decision"].get("next_review_at") or "")[:10]
        if lead.startswith("proposal_review_"):
            sched = lead.removeprefix("proposal_review_")
            return min(((p.get("stewardship") or {}).get("next_review_at") or "")[:10] for p in item["proposals"]
                       if (p.get("stewardship") or {}).get("schedule") == sched)
        return item["opened_at"] or ""

    def stewardship(self, decision: dict, events: list[dict] | None = None, claims: list[dict] | None = None,
                    now: str | None = None) -> dict:
        """Ownership, authorship, last assessment, review schedule and evidence concerns for one decision."""
        now = now or now_iso()
        events = self.repo.decision_events(decision["id"]) if events is None else events
        claims = group_claims(self.repo.lineage(decision["id"]), now) if claims is None else claims
        assessed = last_assessed(events)
        assessed_at = assessed["effective_at"] if assessed else None
        terminal = decision["status"] in TERMINAL
        scheduled_at = None
        if decision.get("next_review_at") and not terminal:
            scheduled_at = max((e.get("effective_at") or "" for e in self.repo.decision_review_events(decision["id"])
                                if e.get("field") == "next_review_at" and e.get("new_value") == decision["next_review_at"]),
                               default=None) or None
        return {
            "owner": decision.get("owner") or None,
            "created_by": created_by(events),
            "last_assessed": assessed and {k: assessed.get(k) for k in ("id", "effective_at", "actor", "to_state", "action")},
            "next_review_at": decision.get("next_review_at"),
            "schedule": None if terminal else schedule_state(decision.get("next_review_at"), assessed_at, now, scheduled_at),
            "evidence_concerns": [] if terminal else decision_concerns(claims, assessed_at),
        }

    def item_for(self, decision_id: str) -> dict | None:
        for item in self.items():
            if item["decision"]["id"] == decision_id or any(p["decision"]["id"] == decision_id for p in item["proposals"]):
                return item
        return None

    def _orphan_item(self, row: dict, links: list[dict], challenge_rows: list[dict] | None = None) -> dict:
        d = row["decision"]
        steward = self.stewardship(d)
        open_challenges = self.open_contradictions(d, challenge_rows or [], None)
        reasons = ["orphaned_proposal"]
        if open_challenges:
            reasons.append("contradicting_evidence")
        if steward["schedule"] in DUE:
            reasons.append(f"review_{steward['schedule']}")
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
            "reasons": reasons,
            "explanation": explanation,
            "orphaned_targets": targets,
            "stewardship": steward,
            "opened_at": max((link["edge"].get("proposed_at") or d.get("created_at") or "" for link in links), default=""),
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
        outcome = next((e for e in events if e.get("origin") == "review" and is_human(e) and (e.get("effective_at") or "") >= ack["reviewed_at"]
                        and (e["to_state"] != e.get("from_state") or e.get("action") == "reaffirm")), None)
        if outcome:
            return {"state": "resolved", **ack, "outcome": {k: outcome.get(k) for k in ("id", "action", "to_state", "effective_at")}}
        return {"state": "acknowledged", **ack}

    def _build_item(self, row: dict, reasons: list[str], proposals: list[dict], challenges: list[dict],
                    open_challenges: list[dict], accepted_at: str | None, steward: dict,
                    proposal_concerns: dict[str, list[dict]] | None = None, proposal_state: dict | None = None) -> dict:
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
            st = (proposal_state or {}).get(p["proposal"]["id"], {})
            proposal_views.append({"decision": p["proposal"], "edge": p["edge"], "claims": p_claims,
                                   "differences": differences,
                                   "evidence_concerns": (proposal_concerns or {}).get(p["proposal"]["id"], []),
                                   "stewardship": st.get("stewardship"),
                                   "open_contradictions": st.get("open_contradictions", [])})
        events = self.repo.decision_events(d["id"])
        baseline = self._baseline(d, accepted_at)
        open_ids = {(c["evidence"]["id"], c["claim"]["id"]) for c in open_challenges}
        challenge_views = [{"relation": c["relation"], "rationale": (c["relation_props"] or {}).get("rationale"),
                            "claim": c["claim"], "evidence": c["evidence"], "source": c["source"],
                            "unreviewed": (c["evidence"]["id"], c["claim"]["id"]) in open_ids,
                            "acknowledgement": self.challenge_state(d, c["relation_props"], events)}
                           for c in challenges if (c["evidence"].get("recorded_at") or "") > baseline]
        opened = [c["evidence"].get("recorded_at") for c in open_challenges] + [p["edge"].get("proposed_at") for p in proposals]
        if d["status"] in UNDER_REVIEW:
            opened.append(d.get("status_changed_at"))
        if any(r.startswith("review_") for r in reasons):
            opened.append(min(d["next_review_at"], now_iso()))
        for st in (proposal_state or {}).values():
            if st["stewardship"]["schedule"] in DUE:
                opened.append(min(st["stewardship"]["next_review_at"], now_iso()))
        opened += [c["since"] for c in steward["evidence_concerns"] if c["needs_review"]]
        opened += [c["since"] for cs in (proposal_concerns or {}).values() for c in cs if c["needs_review"] and c["since"]]
        opened = [o for o in opened if o]  # a missing timestamp is skipped, never invented
        kind = "proposal_review" if proposals else "reconsideration"
        return {
            "id": f"RV-{d['id']}",
            "kind": kind,
            # A proposal review is named after the decision the proposals would replace, which is
            # still in force until one is accepted; the UI must not present it as a proposal itself.
            "target_in_force": kind == "proposal_review" and accepted_at is not None,
            "decision": {**d, "components": row["components"]},
            "reasons": reasons,
            "explanation": self._explain(d, kind, proposals, challenge_views, steward, proposal_concerns or {}, proposal_state or {}),
            "stewardship": steward,
            "opened_at": max(opened) if opened else (d.get("status_changed_at") or d.get("created_at") or ""),
            "existing_claims": existing_claims,
            "proposals": proposal_views,
            "challenges": challenge_views,
            "impact": self._impact_summary(d["id"]),
        }

    @staticmethod
    def _explain(d: dict, kind: str, proposals: list[dict], challenges: list[dict], steward: dict,
                 proposal_concerns: dict[str, list[dict]], proposal_state: dict | None = None) -> str:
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
        elif steward["schedule"] == "due_today":
            parts.append(f"Its scheduled review is due today ({steward['next_review_at'][:10]}).")
        elif steward["schedule"] == "due_soon":
            parts.append(f"Its scheduled review on {steward['next_review_at'][:10]} is coming up.")
        flagged = sorted({f"{c['evidence_id']} ({c['kind']})" for c in steward["evidence_concerns"] if c["needs_review"]})
        if flagged:
            parts.append(f"Supporting evidence needs a re-check since the decision was last assessed: {', '.join(flagged)}. "
                         f"Old evidence is not necessarily wrong: re-check it, then reaffirm or reconsider the decision.")
        for pid, concerns in sorted(proposal_concerns.items()):
            pf = sorted({f"{c['evidence_id']} ({c['kind']})" for c in concerns if c["needs_review"]})
            if pf:
                parts.append(f"Evidence supporting the proposal {pid} needs a re-check before it is accepted: {', '.join(pf)}.")
        for pid, st in sorted((proposal_state or {}).items()):
            ps = st["stewardship"]
            if ps["schedule"] == "overdue":
                parts.append(f"The proposal {pid}'s own scheduled review on {ps['next_review_at'][:10]} has passed.")
            elif ps["schedule"] == "due_today":
                parts.append(f"The proposal {pid}'s own scheduled review is due today.")
            elif ps["schedule"] == "due_soon":
                parts.append(f"The proposal {pid}'s own scheduled review on {ps['next_review_at'][:10]} is coming up.")
            if st["open_contradictions"]:
                parts.append(f"Evidence contradicts the proposal {pid} and has not been acknowledged: {', '.join(st['open_contradictions'])}.")
        return " ".join(parts)

    # -------------------------------------------------------------- actions
    def _atomic(self, fn):
        """Run preconditions and writes as one transaction. The Relate connection lives on a single
        worker thread, so no other request can read or write between the checks and the writes; a
        conditional write that matches nothing (LookupError) is a conflict, and everything rolls back."""
        try:
            return self.repo.g.transaction(lambda _g: fn())
        except LookupError as err:
            raise ReviewError(f"conflict: {err}. The data changed while this was being saved; reload and try again.") from err

    def apply_action(self, decision_id: str, action: str, actor: str, reason: str,
                     acknowledge: list[str] | None = None) -> dict:
        if action not in ACTIONS:
            raise ReviewError(f"unknown action '{action}'", 400)
        acknowledge = list(dict.fromkeys(acknowledge or []))
        _allowed, to_state = ACTIONS[action]
        at = now_iso()

        def write() -> dict:
            row = self.repo.get_decision(decision_id)
            if row is None:
                raise ReviewError(f"decision {decision_id} not found", 404)
            decision = row["decision"]
            ctx = self.context(decision)
            why = dict(self.action_checks(decision, ctx))[action]
            if why:
                raise ReviewError(why)
            if action == "reaffirm":
                pending = {c["evidence"]["id"] for c in self.open_contradictions(decision, self._challenge_rows(decision_id), ctx["accepted_at"])}
                missing = sorted(pending - set(acknowledge))
                if missing:
                    raise ReviewError(f"reaffirming {decision_id} requires acknowledging the contradicting evidence first: {', '.join(missing)}")
            review_events = [e for ev in acknowledge for e in self._acknowledge(decision_id, ev, at, actor, reason)]
            events = [self._event(decision_id, decision["status"], to_state, at, actor, reason, action)]
            if action in PROPOSAL_ACTIONS:
                for target in ctx["pending_targets"]:
                    new_edge_state = "approved" if action == "accept_proposal" else "rejected"
                    self.repo.set_supersession_state(decision_id, target["id"], "proposed", new_edge_state, at, actor, reason,
                                                     actor_kind="human", origin="review")
                    review_events.append(self._review_event(
                        [decision_id, target["id"]], "supersession", new_edge_state, at, actor, reason, action,
                        {"from_state": "proposed", "edge_from": decision_id, "edge_to": target["id"]}))
                    if action == "accept_proposal":
                        events.append(self._event(target["id"], target["status"], "superseded", at, actor,
                                                  f"Superseded by {decision_id}: {reason}", "superseded_by_proposal"))
            return {"events": events, "review_events": review_events}

        result = self._atomic(write)
        updated = self.repo.get_decision(decision_id)["decision"]
        return {"decision": updated, **result}

    def resolve_untrusted_supersession(self, from_id: str, to_id: str, resolution: str, actor: str, reason: str) -> dict:
        """A person's decision on an approved SUPERSEDES edge that is not a person's approval (is_human).
        confirm: the edge becomes their approval (the successor must have been accepted by a person), and
        the replaced decision is marked superseded if it is not already.
        revoke: the edge becomes rejected, and the replaced decision, if superseded and no person approved
        another successor, gets back its last status set by a person (under_review if there is none).
        Append-only: the system's values are kept on the review event; no event is invented or removed."""
        at = now_iso()
        action = f"{resolution}_supersession"

        def write() -> dict:
            edge = next((r["edge"] for r in self.repo.supersessions(to_id)["incoming"] if r["decision"]["id"] == from_id), None)
            if edge is None:
                raise ReviewError(f"no supersession {from_id} -> {to_id}", 404)
            if edge.get("state") != "approved" or is_human(edge):
                raise ReviewError(f"{from_id} -> {to_id} is not an approval made by a system; only those can be confirmed or "
                                  f"revoked here (use the review actions for proposals)")
            target, successor = self.repo.get_decision(to_id)["decision"], self.repo.get_decision(from_id)["decision"]
            replaced = {f"replaced_{k}": edge.get(k) for k in ("decided_at", "decided_by", "decision_reason", "actor_kind", "origin")}
            events = []
            if resolution == "confirm":
                if self._accepted_at(from_id) is None or successor["status"] in TERMINAL:
                    raise ReviewError(f"{from_id} cannot be confirmed as the successor of {to_id}: it was never accepted by a "
                                      f"person or is {successor['status']}. Accept it first, or revoke this approval")
                new_state = "approved"
                if target["status"] != "superseded":
                    events.append(self._event(to_id, target["status"], "superseded", at, actor,
                                              f"Superseded by {from_id} (approval confirmed): {reason}", action))
            else:
                new_state = "rejected"
                others = [r for r in self.repo.supersessions(to_id)["incoming"] if r["decision"]["id"] != from_id
                          and r["edge"].get("state") == "approved" and is_human(r["edge"])]
                if target["status"] == "superseded" and not others:
                    events.append(self._event(to_id, "superseded", self._status_before_supersession(to_id), at, actor,
                                              f"Approval of {from_id} as its successor revoked: {reason}", action))
            new_edge = self.repo.set_supersession_state(from_id, to_id, "approved", new_state, at, actor, reason,
                                                        actor_kind="human", origin="review")
            review_events = [self._review_event([from_id, to_id], "supersession", new_state, at, actor, reason, action,
                                                {"from_state": "approved", "edge_from": from_id, "edge_to": to_id, **replaced})]
            return {"edge": new_edge, "events": events, "review_events": review_events}

        return self._atomic(write)

    def _status_before_supersession(self, decision_id: str) -> str:
        """The last status a person gave the decision other than superseded; under_review if none, so a
        person has to decide again rather than an automated status being restored."""
        for e in reversed(self.repo.decision_events(decision_id)):
            if is_human(e) and is_dated(e) and e.get("to_state") not in (None, "superseded"):
                return e["to_state"]
        return "under_review"

    def acknowledge(self, decision_id: str, evidence_id: str, actor: str, reason: str) -> dict:
        at = now_iso()

        def write() -> list[dict]:
            if self.repo.get_decision(decision_id) is None:
                raise ReviewError(f"decision {decision_id} not found", 404)
            links = [c for c in self._challenge_rows(decision_id) if c["evidence"]["id"] == evidence_id]
            if not links:
                raise ReviewError(f"{evidence_id} does not contradict or qualify a claim of {decision_id}", 404)
            if all(acknowledgement(c["relation_props"]) for c in links):
                raise ReviewError(f"{evidence_id} was already acknowledged for {decision_id}")
            return self._acknowledge(decision_id, evidence_id, at, actor, reason)

        events = self._atomic(write)
        return {"decision": self.repo.get_decision(decision_id)["decision"], "events": [], "review_events": events}

    def _acknowledge(self, decision_id: str, evidence_id: str, at: str, actor: str, reason: str) -> list[dict]:
        # A link acknowledged only by a system may be acknowledged by a person; the replaced values are kept
        # on the (append-only) review event, so the automated record is not lost.
        replaceable = [f"{c['claim']['id']}|{c['relation']}" for c in self._challenge_rows(decision_id)
                       if c["evidence"]["id"] == evidence_id and (c["relation_props"] or {}).get("reviewed_at")
                       and acknowledgement(c["relation_props"]) is None]
        rows = self.repo.acknowledge_evidence(decision_id, evidence_id, at, actor, reason, actor_kind="human", origin="review",
                                              replaceable=replaceable)
        if not rows:
            raise ReviewError(f"{evidence_id} has no unacknowledged challenge to {decision_id}")
        return [self._review_event([decision_id], "acknowledgement", "acknowledged", at, actor, reason, "acknowledge_evidence",
                                   {"evidence_id": evidence_id, "claim_id": r["claim_id"], "relation": r["relation"],
                                    **({"replaced_reviewed_at": r["prev_at"], "replaced_reviewed_by": r["prev_by"],
                                        "replaced_reviewed_kind": r["prev_kind"], "replaced_reviewed_origin": r["prev_origin"]}
                                       if r["prev_at"] else {})})
                for r in rows]

    def _event(self, decision_id: str, frm: str, to: str, at: str, actor: str, reason: str, action: str) -> dict:
        seq = self.repo.next_event_seq()
        return self.repo.append_event(decision_id=decision_id, id=f"SE-{seq:04d}", seq=seq, from_state=frm, to_state=to,
                                      effective_at=at, recorded_at=at, actor=actor, actor_kind="human", reason=reason, origin="review",
                                      action=action)

    # ------------------------------------------- stewardship and evidence edits
    def update_stewardship(self, decision_id: str, actor: str, reason: str | None, changes: dict) -> dict:
        """Change owner and/or next review date. Every changed field appends a ReviewEvent with its
        previous and new value; the decision's status is never touched. The diff is taken inside the
        transaction, so concurrent identical requests record one change, not several."""
        at = now_iso()

        def write() -> list[dict]:
            row = self.repo.get_decision(decision_id)
            if row is None:
                raise ReviewError(f"decision {decision_id} not found", 404)
            d = row["decision"]
            if changes.get("next_review_at") and changes["next_review_at"][:10] < now_iso()[:10]:
                raise ReviewError(f"next_review_at {changes['next_review_at'][:10]} is in the past (dates are UTC days); "
                                  f"schedule today or later", 422)
            if changes.get("next_review_at") and d["status"] in TERMINAL:
                raise ReviewError(f"{decision_id} is {d['status']}; a decision no longer in force cannot be scheduled for review")
            diff = {k: v for k, v in changes.items() if d.get(k) != v}
            if not diff:
                raise ReviewError("nothing changed: the new values equal the current ones", 422)
            self.repo.set_decision_fields(decision_id, diff)
            return [self._review_event([decision_id], "metadata_change", "changed", at, actor, reason or "", "update_" + k,
                                       {"field": k, "previous_value": d.get(k), "new_value": v}) for k, v in diff.items()]

        events = self._atomic(write)
        return {"decision": self.repo.get_decision(decision_id)["decision"], "events": [], "review_events": events}

    def supersede_evidence(self, evidence_id: str, actor: str, reason: str, replacement_id: str | None) -> dict:
        """Record that newer evidence replaces this one. The evidence and all its links stay in the
        graph (its contribution to earlier decisions is history); it is only flagged."""
        at = now_iso()

        def write() -> list[dict]:
            row = self.repo.get_evidence(evidence_id)
            if row is None:
                raise ReviewError(f"evidence {evidence_id} not found", 404)
            if row["evidence"].get("superseded_at"):
                raise ReviewError(f"{evidence_id} was already marked superseded on {row['evidence']['superseded_at'][:10]}")
            if replacement_id is not None:
                self._check_replacement(row, replacement_id)
            decision_ids = sorted({d["id"] for link in row["links"] for d in link["decisions"]})
            self.repo.mark_evidence_superseded(evidence_id, at, actor, reason, replacement_id)
            return [self._review_event(decision_ids, "evidence_supersession", "superseded", at, actor, reason,
                                       "supersede_evidence", {"evidence_id": evidence_id, "replacement_id": replacement_id})]

        events = self._atomic(write)
        return {"evidence": self.repo.get_evidence(evidence_id)["evidence"], "review_events": events}

    def _check_replacement(self, row: dict, replacement_id: str) -> None:
        """A replacement must exist, not be superseded itself (which also rules out cycles: a cycle needs
        an already-superseded member), and be about the same thing: same source or a shared claim."""
        evidence_id = row["evidence"]["id"]
        if replacement_id == evidence_id:
            raise ReviewError("evidence cannot replace itself", 422)
        rep = self.repo.get_evidence(replacement_id)
        if rep is None:
            raise ReviewError(f"replacement evidence {replacement_id} not found", 404)
        if rep["evidence"].get("superseded_at"):
            by = rep["evidence"].get("replacement_evidence_id")
            raise ReviewError(f"{replacement_id} is itself superseded{f' by {by}' if by else ''}; "
                              f"choose the evidence that is current" + ("" if by != evidence_id else
                              f" (choosing it would make {evidence_id} and {replacement_id} replace each other)"))
        if replacement_id not in {c["evidence"]["id"] for c in self.repo.replacement_candidates(evidence_id)}:
            raise ReviewError(f"{replacement_id} shares neither a source nor a claim with {evidence_id}, so it cannot "
                              f"be recorded as its replacement; link it to the same claim first", 422)

    def replacement_candidates(self, evidence_id: str) -> list[dict] | None:
        if self.repo.get_evidence(evidence_id) is None:
            return None
        return [{"id": c["evidence"]["id"], "excerpt": c["evidence"].get("excerpt"), "observed_at": c["evidence"].get("observed_at"),
                 "source": c["source"], "same_source": c["same_source"], "shared_claims": c["shared_claims"]}
                for c in self.repo.replacement_candidates(evidence_id)]

    def retract_evidence_supersession(self, evidence_id: str, actor: str, reason: str) -> dict:
        """Correct a mistaken supersession. Append-only: the original supersession event stays, a
        retraction event records what was undone and why, and only the flag on the evidence is cleared."""
        at = now_iso()

        def write() -> list[dict]:
            row = self.repo.get_evidence(evidence_id)
            if row is None:
                raise ReviewError(f"evidence {evidence_id} not found", 404)
            e = row["evidence"]
            if not e.get("superseded_at"):
                raise ReviewError(f"{evidence_id} is not marked superseded, so there is nothing to retract")
            decision_ids = sorted({d["id"] for link in row["links"] for d in link["decisions"]})
            self.repo.retract_evidence_supersession(evidence_id)
            return [self._review_event(decision_ids, "evidence_supersession_retracted", "retracted", at, actor, reason,
                                       "retract_evidence_supersession",
                                       {"evidence_id": evidence_id, "replacement_id": e.get("replacement_evidence_id"),
                                        "retracted_superseded_at": e["superseded_at"], "retracted_reason": e.get("superseded_reason"),
                                        "retracted_actor": e.get("superseded_by")})]

        events = self._atomic(write)
        return {"evidence": self.repo.get_evidence(evidence_id)["evidence"], "review_events": events}

    def _review_event(self, decision_ids: list[str], kind: str, to_state: str, at: str, actor: str, reason: str,
                      action: str, extra: dict) -> dict:
        seq = self.repo.next_review_seq()
        return self.repo.append_review_event(decision_ids, extra, id=f"RE-{seq:04d}", seq=seq, kind=kind, to_state=to_state,
                                             effective_at=at, recorded_at=at, actor=actor, actor_kind="human", reason=reason,
                                             origin="review", action=action)
