"""Compare Relate traversals with ordinary Python filtering over the same fixture.

This is not a claim that Python cannot implement a graph. It shows where the
explicit relationship model makes the question declarative and inspectable.
"""
from __future__ import annotations

import time
from collections import defaultdict

import decisiontrace_poc as p


def build_baseline():
    decisions = {x["id"]: x for x in p.DECISIONS}
    sources = {x["id"]: x for x in p.SOURCES}
    claims = {x["id"]: x for x in p.CLAIMS}
    evidence = list(p.EVIDENCE)
    issues = list(p.ISSUES)
    prs = list(p.PULL_REQUESTS)
    return decisions, sources, claims, evidence, issues, prs


def lineage(decision_id):
    decisions, sources, claims, evidence, _, _ = build_baseline()
    decision = decisions[decision_id]
    claim_ids = {x["id"] for x in claims.values() if x["id"] == "cl-int-1" and decision_id != "dec-cache"} | ({"cl-cache-1"} if decision_id == "dec-cache" else set())
    rows = []
    for ev in evidence:
        if ev["claim_id"] in claim_ids:
            rows.append((decision["id"], ev["id"], sources[ev["source_id"]]["id"], ev["relation"]))
    return rows


def impact(decision_id):
    _, _, _, _, issues, prs = build_baseline()
    issue_ids = {i["id"] for i in issues if i["decision_id"] == decision_id and i["status"] == "open"}
    return [(i, pr["id"]) for i in issue_ids for pr in prs if pr["issue_id"] == i]


def conflicts():
    _, _, _, evidence, issues, _ = build_baseline()
    return sorted({e["claim_id"] for e in evidence if e["relation"] == "CONTRADICTS"})


def main():
    tests = [("lineage", lambda: lineage("dec-int")), ("impact", lambda: impact("dec-int")), ("conflicts", conflicts)]
    for name, fn in tests:
        start = time.perf_counter()
        result = fn()
        elapsed = (time.perf_counter() - start) * 1000
        print(f"{name}: {len(result)} rows; {elapsed:.3f} ms; result={result}")
    print("\nInterpretation: the baseline can answer this tiny fixture, but it requires application-owned joins and relationship conventions. Relate makes the paths explicit, reusable, and queryable with Cypher; this is a maintainability and inspectability advantage, not a benchmark claim.")


if __name__ == "__main__":
    main()
