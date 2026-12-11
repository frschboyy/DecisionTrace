"""Seed the persistent Relate store with the Ledgerline dataset.

Usage:
    python -m backend.seed.seed           # seed only if the store is empty
    python -m backend.seed.seed --reset   # delete the store and reseed

The backend must be stopped before ``--reset``: a ``.rl`` bundle is exclusive
to one process while open.
"""
from __future__ import annotations

import argparse
import hashlib
import shutil
from pathlib import Path

from backend.config import DB_PATH, DEMO_PROJECT_ID, PROJECT_ID, SOURCES_DIR
from backend.database.connection import Graph
from backend.database.schema import ensure_schema
from backend.seed import data


def _props(props: dict) -> str:
    return "{" + ", ".join(f"{k}: ${k}" for k in props) + "}"


def create_node(g: Graph, label: str, props: dict) -> None:
    g.query(f"CREATE (n:{label} {_props(props)})", props)


def create_rel(g: Graph, a_label: str, a_id: str, rel: str, b_label: str, b_id: str, props: dict | None = None) -> None:
    props = props or {}
    prop_text = f" {_props(props)}" if props else ""
    rows = g.query(
        f"MATCH (a:{a_label} {{id: $__a}}), (b:{b_label} {{id: $__b}}) "
        f"CREATE (a)-[r:{rel}{prop_text}]->(b) RETURN count(r) AS n",
        {"__a": a_id, "__b": b_id, **props},
    )
    if not rows or rows[0]["n"] != 1:
        raise ValueError(f"could not link {a_label} {a_id} -[{rel}]-> {b_label} {b_id}")


def locate_excerpt(text: str, excerpt: str) -> dict:
    """Compute an anchor (section, lines, char offsets) for an exact excerpt."""
    start = text.find(excerpt)
    if start < 0:
        raise ValueError(f"excerpt not found in source: {excerpt[:60]!r}")
    end = start + len(excerpt)
    line_start = text.count("\n", 0, start) + 1
    line_end = text.count("\n", 0, end) + 1
    section = ""
    for line in text[:start].splitlines():
        if line.startswith("#"):
            section = line.lstrip("#").strip()
    return {"section": section, "line_start": line_start, "line_end": line_end, "char_start": start, "char_end": end,
            "anchor": f"§ {section} · L{line_start}" + (f"–L{line_end}" if line_end != line_start else "")}


def load_sources() -> dict[str, str]:
    return {s["id"]: (SOURCES_DIR / s["path"]).read_text(encoding="utf-8") for s in data.SOURCES}


SEED_ISSUES_MARKER = "MIG-seed-issues"


def seed_graph(g: Graph) -> None:
    texts = load_sources()

    def write(g: Graph) -> None:
        for s in data.SOURCES:
            text = texts[s["id"]]
            create_node(g, "Source", {**s, "content_hash": hashlib.sha256(text.encode()).hexdigest(),
                                      "line_count": len(text.splitlines())})
        for c in data.COMPONENTS:
            create_node(g, "Component", c)

        first_event = {}
        for dec_id, _frm, to, at, *_ in data.STATE_EVENTS:
            first_event.setdefault(dec_id, at)
        latest = {}
        for dec_id, _frm, to, at, *_ in data.STATE_EVENTS:
            latest[dec_id] = (to, at)
        for d in data.DECISIONS:
            props = {k: v for k, v in d.items() if k != "components"}
            status, changed = latest[d["id"]]
            create_node(g, "Decision", {**props, "status": status, "status_changed_at": changed,
                                        "created_at": first_event[d["id"]]})
            for comp in d["components"]:
                create_rel(g, "Decision", d["id"], "AFFECTS", "Component", comp)

        for s in data.SUPERSESSIONS:
            create_rel(g, "Decision", s["from"], "SUPERSEDES", "Decision", s["to"],
                       {"state": s["state"], "proposed_at": s["proposed_at"], "decided_at": s["decided_at"], "rationale": s["rationale"]})

        for c in data.CLAIMS:
            create_node(g, "Claim", {"id": c["id"], "text": c["text"], "subject": c["subject"]})
            create_rel(g, "Claim", c["id"], "INFORMS", "Decision", c["decision"])

        published = {s["id"]: s["published_at"] for s in data.SOURCES}
        for e in data.EVIDENCE:
            anchor = locate_excerpt(texts[e["source"]], e["excerpt"])
            recorded_at = e.get("recorded_at", published[e["source"]])
            if recorded_at < e["observed_at"]:
                raise ValueError(f"{e['id']} is recorded before it was observed")
            create_node(g, "Evidence", {"id": e["id"], "excerpt": e["excerpt"], "observed_at": e["observed_at"],
                                        "recorded_at": recorded_at, "confidence": e["confidence"],
                                        "review_status": e["review_status"], **anchor})
            create_rel(g, "Evidence", e["id"], "FROM_SOURCE", "Source", e["source"])
            for link in e["links"]:
                create_rel(g, "Evidence", e["id"], link["type"], "Claim", link["claim"],
                           {"rationale": link["rationale"], "recorded_at": recorded_at})

        for i in data.ISSUES:
            create_node(g, "Issue", {k: v for k, v in i.items() if k not in ("decision", "component")})
            create_rel(g, "Issue", i["id"], "DEPENDS_ON", "Decision", i["decision"])
            create_rel(g, "Issue", i["id"], "IN_COMPONENT", "Component", i["component"])
        # the demo issues are in: the upgrade must never add them again (e.g. after one is deleted)
        g.query("CREATE (:Migration {id: $id, applied_at: $at, added: [], skipped: []})",
                {"id": SEED_ISSUES_MARKER, "at": data.STATE_EVENTS[-1][3]})
        for p in data.PULL_REQUESTS:
            create_node(g, "PullRequest", {k: v for k, v in p.items() if k != "issue"})
            create_rel(g, "PullRequest", p["id"], "IMPLEMENTS", "Issue", p["issue"])

        for n, (dec_id, frm, to, at, actor, reason) in enumerate(data.STATE_EVENTS, start=1):
            ev_id = f"SE-{n:04d}"
            create_node(g, "StateEvent", {"id": ev_id, "seq": n, "from_state": frm, "to_state": to, "effective_at": at,
                                          "recorded_at": at, "actor": actor, "reason": reason, "origin": "seed"})
            create_rel(g, "Decision", dec_id, "HAS_STATE_EVENT", "StateEvent", ev_id)

        for n, (frm_id, to_id, frm, to, at, actor, reason) in enumerate(data.SUPERSESSION_EVENTS, start=1):
            ev_id = f"RE-{n:04d}"
            create_node(g, "ReviewEvent", {"id": ev_id, "seq": n, "kind": "supersession", "from_state": frm, "to_state": to,
                                           "effective_at": at, "recorded_at": at, "actor": actor, "reason": reason,
                                           "origin": "seed", "action": "propose" if frm is None else "accept_proposal",
                                           "edge_from": frm_id, "edge_to": to_id})
            for dec_id in (frm_id, to_id):
                create_rel(g, "Decision", dec_id, "HAS_REVIEW_EVENT", "ReviewEvent", ev_id)

    ensure_schema(g)
    g.transaction(write)


def is_seeded(g: Graph) -> bool:
    return g.one("MATCH (d:Decision) RETURN count(d) AS n")["n"] > 0


def remove_store(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="delete the existing store first")
    args = parser.parse_args()
    if PROJECT_ID != DEMO_PROJECT_ID:
        raise SystemExit(f"Refusing to seed: project {PROJECT_ID!r} is not the Ledgerline demo ({DB_PATH} keeps its own data only).")
    if args.reset:
        remove_store(DB_PATH)
    g = Graph(DB_PATH)
    try:
        if is_seeded(g):
            print(f"Store already seeded: {DB_PATH} (use --reset to rebuild)")
            return
        seed_graph(g)
        counts = g.query("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS n ORDER BY label")
        print(f"Seeded {DB_PATH}")
        for row in counts:
            print(f"  {row['label']:<12} {row['n']}")
    finally:
        g.close()


if __name__ == "__main__":
    main()
