# DecisionTrace schema and query handoff

## Refined model

The conceptual `Evidence -[:RELATES_TO]-> Source` edge is redundant when every evidence node has exactly one `FROM_SOURCE` edge. Keep only `Evidence -[:FROM_SOURCE]-> Source` unless an evidence item can intentionally cite multiple source artifacts.

Use these nodes:

- `Source`: original artifact, source type, title, URL/path, author, published/updated date, retrieval date, content hash.
- `Evidence`: exact passage or observation, observed date, confidence, review status, source anchor.
- `Claim`: normalized technical assertion, subject, validity interval, confidence.
- `Decision`: title, description, status, created/accepted/review dates, rationale, owner.
- `Component`: subsystem, service, or module.
- `Issue`: engineering issue or task, status.
- `PullRequest`: proposed code change, status.

Use these relationships:

```text
Source -[:CONTAINS]-> Evidence
Evidence -[:SUPPORTS|CONTRADICTS|QUALIFIES]-> Claim
Evidence -[:FROM_SOURCE]-> Source
Claim -[:INFORMS]-> Decision
Decision -[:SUPERSEDES {state, proposed_at, approved_at}]-> Decision
Decision -[:AFFECTS]-> Component
Issue -[:DEPENDS_ON]-> Decision
PullRequest -[:IMPLEMENTS]-> Issue
PullRequest -[:IMPLEMENTS]-> Decision
```

`Decision.status` is application state: `proposed`, `accepted`, `superseded`, `contested`, or `stale`. A later discussion should create evidence and possibly a proposed `SUPERSEDES` edge. It must not mutate the earlier decision to `superseded` until a human or explicit workflow approves it.

## Actual query inventory

The runnable implementation contains the full parameterized statements. The core shapes are:

```cypher
// lineage
MATCH (d:Decision {id: $decision_id})
OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:SUPPORTS|CONTRADICTS]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
OPTIONAL MATCH (replacement:Decision)-[sup:SUPERSEDES]->(d)
RETURN d, c, e, s, sup, replacement
```

```cypher
// impact
MATCH (d:Decision {id: $decision_id})
OPTIONAL MATCH (d)-[:AFFECTS]->(component:Component)
OPTIONAL MATCH (issue:Issue)-[:DEPENDS_ON]->(d)
OPTIONAL MATCH (pr:PullRequest)-[:IMPLEMENTS]->(issue)
OPTIONAL MATCH (pr)-[:IMPLEMENTS]->(d)
RETURN d, component, issue, pr
```

```cypher
// unresolved conflict or proposed replacement
MATCH (d:Decision)
OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:CONTRADICTS]-(e:Evidence)
OPTIONAL MATCH (replacement:Decision)-[sup:SUPERSEDES]->(d)
WHERE e.id IS NOT NULL OR (sup.state = 'proposed' AND d.status <> 'superseded')
RETURN d, e, replacement, sup
```

```cypher
// application-level as-of query
MATCH (d:Decision)
WHERE d.created_at <= $as_of
OPTIONAL MATCH (d)<-[:INFORMS]-(c:Claim)<-[:SUPPORTS|CONTRADICTS]-(e:Evidence)
WHERE e.observed_at <= $as_of
RETURN d, e
```

The as-of query is not database time travel. It is a product query over explicit event dates. If stronger historical semantics are needed, model immutable decision-state records or versioned status events and query those records.
