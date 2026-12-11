"""Graph integrity check. Read-only: it reports problems and never repairs them.

The rest of the app assumes some structural rules (one approved successor per decision, no
approved supersession cycles, status consistent with the SUPERSEDES edges, usable timestamps).
No route can break them today, but direct writes or future ingestion can, and the queries that
rely on them then return less, silently. This check makes such problems visible instead.
"""
from __future__ import annotations

from backend.repositories.graph_repository import GraphRepository
from backend.services.freshness import _dt
from backend.services.history import now_iso

TERMINAL = {"superseded", "rejected"}


def _problem(kind: str, severity: str, entities: list[str], explanation: str) -> dict:
    return {"kind": kind, "severity": severity, "entities": entities, "explanation": explanation}


def check(inputs: dict, now: str) -> list[dict]:
    problems: list[dict] = []
    approved = [r for r in inputs["supersessions"] if r["edge"].get("state") == "approved"]
    status = {d["id"]: d["status"] for d in inputs["decisions"]}

    # cycles: a decision reachable from itself along approved edges (newer -> older)
    older: dict[str, set[str]] = {}
    for r in approved:
        older.setdefault(r["from_id"], set()).add(r["to_id"])
    on_cycle = set()
    for start in older:
        seen, todo = set(), list(older[start])
        while todo:
            n = todo.pop()
            if n == start:
                on_cycle.add(start)
                break
            if n not in seen:
                seen.add(n)
                todo.extend(older.get(n, ()))
    if on_cycle:
        ids = sorted(on_cycle)
        problems.append(_problem("supersession_cycle", "error", ids,
                                 f"Approved supersessions form a cycle through {', '.join(ids)}. No decision on it can be in force, "
                                 f"so reassessment and 'in force' answers for this line are empty until the data is corrected."))

    successors: dict[str, list[str]] = {}
    for r in approved:
        successors.setdefault(r["to_id"], []).append(r["from_id"])
    for old, news in sorted(successors.items()):
        if len(news) > 1:
            problems.append(_problem("multiple_successors", "error", [old, *sorted(news)],
                                     f"{old} has {len(news)} approved successors ({', '.join(sorted(news))}); a decision "
                                     f"should be replaced by one. Which one is in force is ambiguous."))

    for d in inputs["decisions"]:
        if d["status"] == "superseded" and d["id"] not in successors:
            problems.append(_problem("superseded_without_successor", "error", [d["id"]],
                                     f"{d['id']} is marked superseded, but no approved SUPERSEDES edge points to it."))
    for old in sorted(successors):
        if status.get(old) not in (None, "superseded"):
            problems.append(_problem("successor_but_not_superseded", "error", [old, *sorted(successors[old])],
                                     f"{old} has an approved successor ({', '.join(sorted(successors[old]))}) but its status is "
                                     f"{status.get(old)}, not superseded."))

    for r in inputs["supersessions"]:
        e, pair = r["edge"], [r["from_id"], r["to_id"]]
        if e.get("state") == "proposed" and r["to_status"] in TERMINAL:
            problems.append(_problem("orphaned_proposal", "warning", pair,
                                     f"{r['from_id']} still proposes to supersede {r['to_id']}, which is {r['to_status']}. "
                                     f"It is in the review queue to be rejected or re-scoped."))
        if e.get("state") in ("approved", "rejected") and not e.get("decided_at"):
            problems.append(_problem("missing_timestamp", "warning", pair,
                                     f"The {e['state']} supersession {r['from_id']} -> {r['to_id']} has no decided_at."))
        if not e.get("proposed_at"):
            problems.append(_problem("missing_timestamp", "warning", pair,
                                     f"The supersession {r['from_id']} -> {r['to_id']} has no proposed_at."))
        elif e.get("decided_at") and e["decided_at"] < e["proposed_at"]:
            problems.append(_problem("timestamp_order", "warning", pair,
                                     f"The supersession {r['from_id']} -> {r['to_id']} was decided ({e['decided_at'][:10]}) "
                                     f"before it was proposed ({e['proposed_at'][:10]})."))

    for d in inputs["decisions"]:
        missing = [k for k in ("created_at", "status_changed_at") if not d.get(k)]
        if missing:
            problems.append(_problem("missing_timestamp", "warning", [d["id"]], f"{d['id']} has no {' or '.join(missing)}."))

    at = _dt(now)
    for ev in inputs["evidence"]:
        observed = _dt(ev.get("observed_at"))
        if observed is None:
            what = "no observation date" if not ev.get("observed_at") else f"an unreadable observation date ({ev['observed_at']!r})"
            problems.append(_problem("missing_timestamp", "warning", [ev["id"]],
                                     f"{ev['id']} has {what}; its age cannot be judged (shown as 'age unknown')."))
        elif observed > at:
            problems.append(_problem("timestamp_order", "warning", [ev["id"]],
                                     f"{ev['id']} was observed in the future ({ev['observed_at'][:10]})."))
        if not ev.get("recorded_at"):
            problems.append(_problem("missing_timestamp", "warning", [ev["id"]],
                                     f"{ev['id']} has no recorded_at; 'known as of' views cannot place it."))
    return problems


class IntegrityService:
    def __init__(self, repo: GraphRepository):
        self.repo = repo

    def report(self) -> dict:
        now = now_iso()
        problems = check(self.repo.integrity_inputs(), now)
        errors = sum(p["severity"] == "error" for p in problems)
        summary: dict[str, int] = {}
        for p in problems:
            summary[p["kind"]] = summary.get(p["kind"], 0) + 1
        return {"ok": errors == 0, "checked_at": now, "errors": errors, "warnings": len(problems) - errors,
                "summary": summary, "problems": problems}
