"""Rule-based evidence freshness. Computed on read, never stored, never changes a decision.

Four signals are kept apart because they mean different things:
- age (freshness.state): current / due_soon / stale / no_policy, from the source kind's policy,
  or unknown when the observation date is missing, unreadable or in the future;
- superseded: a person explicitly recorded that newer evidence replaces this one;
- unverified: the extracted evidence has not been checked (Evidence.review_status);
- contradicted: other evidence CONTRADICTS a claim (handled by the review queue's acknowledgements).
Old evidence is not bad evidence: a stale flag asks for a re-check, nothing more.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend import config


def _dt(iso: str | None) -> datetime | None:
    """Parse an ISO date or timestamp. Date-only and naive values are UTC (never the server's local
    zone, so results do not depend on the host). None when missing or unparseable."""
    if not iso or not isinstance(iso, str):
        return None
    try:
        d = datetime.fromisoformat(iso.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def _in_days(n: int) -> str:
    return "today" if n <= 0 else "tomorrow" if n == 1 else f"in {n} days"


def evidence_freshness(evidence: dict, source_kind: str | None, now: str) -> dict:
    kind = (source_kind or "").strip().lower() or None
    policy = config.FRESHNESS_POLICY.get(kind or "")
    base = {"basis": "observed_at", "source_kind": kind, "review_after_days": policy and policy["review_after_days"],
            "warn_days": policy and policy.get("warn_days", 0), "policy_why": policy and policy.get("why")}
    observed, at = _dt(evidence.get("observed_at")), _dt(now)
    if observed is None:
        raw = evidence.get("observed_at")
        return {**base, "state": "unknown", "age_days": None, "due_at": None,
                "explanation": (f"Its observation date ({raw!r}) cannot be read" if raw else "No observation date is recorded")
                + ", so its age cannot be judged. It is not treated as stale; correct the record if it matters."}
    if observed > at:
        return {**base, "state": "unknown", "age_days": None, "due_at": None,
                "explanation": f"Its observation date ({observed:%d %b %Y}) is in the future, which is likely a data error, "
                               f"so its age cannot be judged."}
    age = (at - observed).days
    if not policy:
        return {**base, "state": "no_policy", "age_days": age, "due_at": None,
                "explanation": f"No review interval is configured for {kind or 'this'} evidence, so its age is not treated as a concern."}
    days = policy["review_after_days"]
    due = observed + timedelta(days=days)
    left = (due - at).days
    if at >= due:
        state, what = "stale", f"is {age} days old, past the {days}-day review interval of the {kind} policy"
    elif left <= policy.get("warn_days", 0):
        state, what = "due_soon", f"reaches the {days}-day review interval of the {kind} policy {_in_days(left)}"
    else:
        state, what = "current", f"is {age} days old, inside the {days}-day review interval of the {kind} policy"
    return {**base, "state": state, "age_days": age, "due_at": _iso(due),
            "explanation": f"Observed {observed:%d %b %Y}; it {what}. {policy.get('why', '')}".strip()}


def supersession(evidence: dict) -> dict | None:
    if not evidence.get("superseded_at"):
        return None
    return {"superseded_at": evidence["superseded_at"], "superseded_by": evidence.get("superseded_by"),
            "reason": evidence.get("superseded_reason"), "replacement_id": evidence.get("replacement_evidence_id")}


def decision_concerns(claims: list[dict], last_assessed_at: str | None) -> list[dict]:
    """Concerns about the evidence *supporting* a decision, each naming the evidence responsible.

    ``needs_review`` is true when the concern arose after the decision was last assessed
    (status change or reaffirmation), so a reviewer who has already looked is not nagged again.
    """
    out = []
    since = last_assessed_at or ""
    for claim in claims:
        for e in claim["evidence"]:
            if e["relation"] != "SUPPORTS":
                continue
            ref = {"evidence_id": e["id"], "claim_id": claim["id"], "source": e["source"]}
            sup, fresh = e.get("supersession"), e.get("freshness") or {}
            if sup:
                # superseded and stale are different facts: keep both visible
                out.append({**ref, "kind": "superseded", "also_stale": fresh.get("state") == "stale",
                            "since": sup["superseded_at"], "needs_review": sup["superseded_at"] > since,
                            "explanation": f"{e['id']} was marked superseded by {sup['superseded_by']}"
                                           + (f" (replaced by {sup['replacement_id']})" if sup["replacement_id"] else "")
                                           + f": {sup['reason']}"})
            elif fresh.get("state") in ("stale", "due_soon"):
                out.append({**ref, "kind": fresh["state"], "since": fresh["due_at"],
                            "needs_review": fresh["state"] == "stale" and fresh["due_at"] > since,
                            "policy": {"source_kind": fresh["source_kind"], "review_after_days": fresh["review_after_days"],
                                       "warn_days": fresh["warn_days"]},
                            "explanation": f"{e['id']}: {fresh['explanation']}"})
            elif fresh.get("state") == "unknown":  # shown, never hidden, but not a reason to re-review
                out.append({**ref, "kind": "unknown_age", "since": None, "needs_review": False,
                            "explanation": f"{e['id']}: {fresh['explanation']}"})
            if e.get("review_status") == "needs_review":
                out.append({**ref, "kind": "unverified", "since": e.get("recorded_at"), "needs_review": False,
                            "explanation": f"{e['id']} has not been verified against its source yet."})
    return out
