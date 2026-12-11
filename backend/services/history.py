"""Historical reconstruction from append-only state events.

What is reconstructed, and what is not:

- **Decision status as of T** is reconstructed: the ``to_state`` of the
  decision's latest StateEvent whose ``effective_at`` is <= T. Before its first
  event the decision did not exist. ``Decision.status`` is never consulted.
- **Evidence known as of T** is reconstructed from knowledge time: evidence
  counts only if its ``recorded_at`` (when the team had it) is <= T. Its
  ``observed_at`` (when the underlying event happened) is reported but never
  used for this filter, so an incident from January that was written up in
  February is not "known" in January.
- Everything else (claims, relationships, issues, PRs, component links) is the
  **current** graph. It is not versioned, so the app never presents a full
  historical graph snapshot. This is not a bitemporal database.
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from backend.repositories.graph_repository import GraphRepository

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalise_as_of(value: str) -> str:
    """Accept YYYY-MM-DD (end of that day, UTC) or a full ISO timestamp."""
    value = value.strip()
    if _DATE.match(value):
        datetime.strptime(value, "%Y-%m-%d")
        return f"{value}T23:59:59Z"
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_as_of(events: list[dict], as_of: str) -> dict | None:
    """Return the latest event effective at ``as_of`` (events sorted ascending)."""
    current = None
    for event in events:
        if not event.get("effective_at"):
            continue  # undatable: cannot be placed in time (reported by /api/integrity)
        if event["effective_at"] <= as_of:
            current = event
        else:
            break
    return current


class HistoryService:
    def __init__(self, repo: GraphRepository):
        self.repo = repo

    def timeline(self, as_of: str | None) -> dict:
        cutoff = normalise_as_of(as_of) if as_of else None
        rows = self.repo.all_events()
        by_decision: dict[str, list[dict]] = {}
        titles: dict[str, str] = {}
        for row in rows:
            by_decision.setdefault(row["decision"]["id"], []).append(row["event"])
            titles[row["decision"]["id"]] = row["decision"]["title"]

        decisions = {d["decision"]["id"]: d["decision"] for d in self.repo.list_decisions()}
        challenges = self.repo.challenges()
        states = []
        for dec_id, events in sorted(by_decision.items()):
            latest = state_as_of(events, cutoff) if cutoff else events[-1]
            known = [c for c in challenges if c["decision_id"] == dec_id
                     and (cutoff is None or (c["evidence"].get("recorded_at") or "~") <= cutoff)]
            states.append({
                "decision_id": dec_id,
                "title": titles[dec_id],
                "state": latest["to_state"] if latest else None,
                "since": latest.get("effective_at") if latest else None,
                "current_status": decisions[dec_id]["status"],
                "event_count": sum(1 for e in events if cutoff is None or (e.get("effective_at") or "~") <= cutoff),
                "contradictions_known": sum(1 for c in known if c["relation"] == "CONTRADICTS"),
                "challenges_known": sorted({c["evidence"]["id"] for c in known}),
            })
        events = [{**row["event"], "decision_id": row["decision"]["id"], "decision_title": row["decision"]["title"],
                   "after_as_of": bool(cutoff and (row["event"].get("effective_at") or "") > cutoff)} for row in rows]
        review_events = [{**r["event"], "decision_ids": r["decision_ids"],
                          "after_as_of": bool(cutoff and (r["event"].get("effective_at") or "") > cutoff)}
                         for r in self.repo.all_review_events()]
        return {"as_of": cutoff, "decisions": states, "events": events, "review_events": review_events}

    def decision_state(self, decision_id: str, as_of: str) -> dict:
        cutoff = normalise_as_of(as_of)
        events = self.repo.decision_events(decision_id)
        latest = state_as_of(events, cutoff)
        evidence = {}
        for row in self.repo.lineage(decision_id):
            e = row["evidence"]
            if e is not None and (e.get("recorded_at") or "~") <= cutoff:
                evidence.setdefault(e["id"], {"id": e["id"], "observed_at": e.get("observed_at"), "recorded_at": e["recorded_at"],
                                              "relations": []})["relations"].append({"relation": row["relation"], "claim_id": row["claim"]["id"]})
        return {
            "decision_id": decision_id,
            "as_of": cutoff,
            "state": latest["to_state"] if latest else None,
            "since": latest["effective_at"] if latest else None,
            "event": latest,
            "events_considered": sum(1 for e in events if (e.get("effective_at") or "~") <= cutoff),
            "evidence_known": sorted(evidence.values(), key=lambda e: e["id"]),
        }
