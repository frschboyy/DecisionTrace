"""Rule-based evidence freshness. Computed on read, never stored, never changes a decision.

Four signals are kept apart because they mean different things:
- age (freshness.state): current / due_soon / stale / no_policy, from the source kind's policy;
- superseded: a person explicitly recorded that newer evidence replaces this one;
- unverified: the extracted evidence has not been checked (Evidence.review_status);
- contradicted: other evidence CONTRADICTS a claim (handled by the review queue's acknowledgements).
Old evidence is not bad evidence: a stale flag asks for a re-check, nothing more.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend import config


def _dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(timezone.utc)


def _iso(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def evidence_freshness(evidence: dict, source_kind: str | None, now: str) -> dict:
    observed = _dt(evidence["observed_at"])
    age = max(0, (_dt(now) - observed).days)
    policy = config.FRESHNESS_POLICY.get(source_kind or "")
    base = {"age_days": age, "basis": "observed_at", "source_kind": source_kind}
    if not policy:
        return {**base, "state": "no_policy", "due_at": None, "review_after_days": None,
                "explanation": f"No review interval is configured for {source_kind or 'this'} evidence, so its age is not treated as a concern."}
    due = observed + timedelta(days=policy["review_after_days"])
    left = (due - _dt(now)).days
    if _dt(now) >= due:
        state, what = "stale", f"is {age} days old, past the {policy['review_after_days']}-day review interval for {source_kind} evidence"
    elif left <= policy.get("warn_days", 0):
        state, what = "due_soon", f"reaches the {policy['review_after_days']}-day review interval for {source_kind} evidence in {left} days"
    else:
        state, what = "current", f"is {age} days old, inside the {policy['review_after_days']}-day review interval for {source_kind} evidence"
    return {**base, "state": state, "due_at": _iso(due), "review_after_days": policy["review_after_days"],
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
                out.append({**ref, "kind": "superseded", "since": sup["superseded_at"], "needs_review": sup["superseded_at"] > since,
                            "explanation": f"{e['id']} was marked superseded by {sup['superseded_by']}"
                                           + (f" (replaced by {sup['replacement_id']})" if sup["replacement_id"] else "")
                                           + f": {sup['reason']}"})
            elif fresh.get("state") in ("stale", "due_soon"):
                out.append({**ref, "kind": fresh["state"], "since": fresh["due_at"],
                            "needs_review": fresh["state"] == "stale" and fresh["due_at"] > since,
                            "explanation": f"{e['id']}: {fresh['explanation']}"})
            if e.get("review_status") == "needs_review":
                out.append({**ref, "kind": "unverified", "since": e["recorded_at"], "needs_review": False,
                            "explanation": f"{e['id']} has not been verified against its source yet."})
    return out
