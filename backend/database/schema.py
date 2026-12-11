"""Indexes on stable IDs. Every entity carries a unique, prefixed ``id``."""
LABELS = ["Source", "Evidence", "Claim", "Decision", "Component", "Issue", "PullRequest", "StateEvent", "ReviewEvent"]


def ensure_schema(graph) -> None:
    for label in LABELS:
        graph.query(f"CREATE INDEX {label.lower()}_id IF NOT EXISTS FOR (n:{label}) ON (n.id)")
