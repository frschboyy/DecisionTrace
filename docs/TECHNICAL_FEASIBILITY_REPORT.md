# Relate + DecisionTrace technical feasibility report

**Investigation date:** 2026-12-11  
**Environment:** Ubuntu sandbox, Python 3.12, official Relate repository commit `c0df217127d31090bdf20567a725df3c340b94be`  
**Package tested:** `relate-db==1.6.0`  
**Verdict:** **Go for the hackathon MVP.** Relate is technically suitable as the local persistent graph foundation for DecisionTrace. The Python package opens an embedded database in-process, executes parameterized Cypher, supports relationships, variable-length traversal, vector search, explicit transactions, and durable local stores. The MVP should use a small `.rl` store, application-managed timestamps and decision states, and deterministic fixtures. It should not depend on live connectors, distributed writes, automatic time travel, or vector search for the core demo.

## Executive verdict

The decisive proof succeeded:

- `pip install relate-db` installed the official Python wheel.
- `import relate` worked and reported version `1.6.0`.
- `relate.connect(path)` opened a persistent `.rl` store without an external database server.
- Parameterized `CREATE`, `MATCH`, relationship creation, and result iteration worked.
- Quantified traversal `-[:R]->+` returned multi-hop results.
- Vector index creation and `SEARCH ... SCORE AS` returned ranked results.
- Explicit transactions with `autocommit = False` and `commit()` worked.
- The DecisionTrace fixture supported lineage, impact, conflict, and historical queries.
- The store closed, reopened, and returned the previously written decisions.

The result is a technical go for a local, single-process hackathon backend. Relate is not a substitute for a multi-tenant Neo4j server. The live graph is memory-resident, writes use one serialized WAL path, and a `.rl` bundle is exclusive while open. Those limits are acceptable for a seeded one-user demo.

## Verified Python integration

### Installation

The official installation page currently documents the following package and import:

```bash
python -m pip install relate-db
```

```python
import relate
```

The official docs identify `relate-db` as the PyPI package and `relate` as the import name. [1] The installation page was verified against Relate 1.6.0. [2]

The clean setup used for this investigation is:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install relate-db==1.6.0
```

The wheel installed successfully in the sandbox. No Rust compiler, external database server, subprocess, or Neo4j account was needed.

### Open a database

The verified DB-API connection call is:

```python
import relate

memory = relate.connect(":memory:")
persistent = relate.connect("./decisiontrace.rl")
read_only = relate.connect("./decisiontrace.rl", read_only=True)
```

The exact signature inspected in the installed package is:

```text
(database: str = ':memory:', namespace: str = 'neo4j', read_only: bool = False, preview: Optional[str] = None)
```

The official Python specification says that a missing writable path is created at open. A missing read-only path is an error. It also documents that a directory store allows one writer plus read-only readers, while a single-file `.rl` bundle admits one process at a time. [3]

Relate runs in-process through a native extension. The official README states that Python queries execute without a server or subprocess. [4]

### Create nodes and relationships

Nodes and relationships are created with ordinary Cypher. Properties are supplied as a Python dictionary and referenced with `$name` parameters.

```python
conn = relate.connect(":memory:")

conn.execute(
    "CREATE (d:Decision {id: $id, status: $status})",
    {"id": "dec-int", "status": "accepted"},
)

conn.execute(
    "CREATE (c:Component {id: $id, name: $name})",
    {"id": "comp-billing-db", "name": "Billing database"},
)

conn.execute(
    "MATCH (d:Decision {id: $decision_id}), "
    "(c:Component {id: $component_id}) "
    "CREATE (d)-[:AFFECTS]->(c)",
    {"decision_id": "dec-int", "component_id": "comp-billing-db"},
)
```

The official Python API reference documents parameter dictionaries, `execute`, and `executemany`. [5]

### Execute Cypher and process results

`Connection.execute()` returns a materialized cursor. Rows behave like dictionaries and support convenience methods such as `fetchone()`, `fetchall()`, `single()`, `keys()`, `data()`, `graph()`, and `consume()`.

```python
rows = conn.execute(
    "MATCH (d:Decision) "
    "WHERE d.status = $status "
    "RETURN d.id AS id, d.status AS status "
    "ORDER BY id",
    {"status": "accepted"},
).fetchall()

for row in rows:
    print(row["id"], row["status"])
```

Mutation statistics are available through `cursor.stats`. Query timing and summary information are available through `cursor.consume()`. [5]

The PoC uses a small helper:

```python
def run_rows(db, query, params):
    return [dict(row) for row in db.execute(query, params)]
```

### Transactions

The verified transaction pattern is:

```python
conn.autocommit = False
try:
    conn.execute("CREATE (:Decision {id: $id})", {"id": "dec-int"})
    conn.execute("CREATE (:Claim {id: $id})", {"id": "cl-int-1"})
    bookmark = conn.commit()
except Exception:
    conn.rollback()
    raise
finally:
    conn.autocommit = True
```

The official transaction example uses the same `autocommit = False` and `commit()` pattern. [6] The tested PoC printed a commit bookmark of the form `relate:5`.

The official storage guide states that autocommit makes one Cypher statement one WAL commit. Explicit transactions share one overlay and snapshot, append combined redo on commit, and roll back when the connection drops with an open transaction. [7]

For the hackathon, seed the fixture in one explicit transaction. For user edits, either use one transaction per review action or keep edits serialized in the Python backend.

### Close, reopen, and recover

The tested lifecycle is:

```python
conn = relate.connect("./decisiontrace.rl")
# write and query
conn.close()

reopened = relate.connect("./decisiontrace.rl")
rows = reopened.execute(
    "MATCH (d:Decision) RETURN d.id AS id ORDER BY id"
).fetchall()
reopened.close()
```

The PoC closed and reopened the same `.rl` file. It recovered all three decisions:

```text
{'id': 'dec-cache', 'status': 'accepted'}
{'id': 'dec-int', 'status': 'accepted'}
{'id': 'dec-uuid', 'status': 'proposed'}
```

The official storage guide describes a fsync’d WAL plus a snapshot codec. On open, Relate loads the snapshot, replays WAL records after the checkpoint, and checkpoints durable stores on close. [7]

Use the default full durability for the hackathon. Python does not expose a durability argument on `connect`; the official guide says `RELATE_DURABILITY_MODE` must be set before the first open if another mode is required. [7]

### Local-only operation

Relate can operate entirely locally. The Python binding runs the engine in-process. A persistent database is a local directory or `.rl` bundle. The application does not need a database server, network port, hosted Neo4j instance, or external service for the core graph workflow. [3] [4]

This is a strong fit for a one-day hackathon. It also keeps the demo reproducible and avoids connector or credential risk.

## Graph capability assessment

### Proposed model: recommended corrections

The original model is close, but two changes improve semantics.

First, `Evidence -[:RELATES_TO]-> Source` is redundant if every evidence item has a source. Use one directional edge:

```text
Evidence -[:FROM_SOURCE]-> Source
```

If an evidence passage can cite several sources, allow multiple `FROM_SOURCE` edges. Do not add a second generic relationship that means the same thing.

Second, the impact direction should be consistent. For readable traversal from a decision, use:

```text
Decision -[:AFFECTS]-> Component
Issue -[:DEPENDS_ON]-> Decision
PullRequest -[:IMPLEMENTS]-> Issue
PullRequest -[:IMPLEMENTS]-> Decision
```

This lets a query start with a decision and traverse to components, then match issues that depend on that decision and pull requests implementing those issues.

Recommended nodes:

- `Source`: source ID, type, title, URL/path, author, published date, retrieved date, content hash.
- `Evidence`: evidence ID, exact text, observed date, confidence, review status, source anchor.
- `Claim`: claim ID, text, subject, valid-from and valid-to dates.
- `Decision`: decision ID, title, description, status, created date, accepted date, review date, rationale, owner.
- `Component`: subsystem, service, or module.
- `Issue`: issue ID, title, status.
- `PullRequest`: PR ID, title, status.

Recommended relationships:

```text
Evidence -[:FROM_SOURCE]-> Source
Evidence -[:SUPPORTS|CONTRADICTS|QUALIFIES]-> Claim
Claim -[:INFORMS]-> Decision
Decision -[:SUPERSEDES {state, proposed_at, approved_at}]-> Decision
Decision -[:AFFECTS]-> Component
Issue -[:DEPENDS_ON]-> Decision
PullRequest -[:IMPLEMENTS]-> Issue
PullRequest -[:IMPLEMENTS]-> Decision
```

### Current, proposed, and contested state

Do not encode all state in the existence of a relationship.

A later discussion proposing UUIDs should create a new `Decision` node with `status: 'proposed'` and a relationship:

```text
(:Decision {id: 'dec-uuid', status: 'proposed'})
  -[:SUPERSEDES {state: 'proposed', proposed_at: '2025-06-04', approved_at: null}]->
(:Decision {id: 'dec-int', status: 'accepted'})
```

Only an explicit approval should change the original decision to `status: 'superseded'` and the relationship to `state: 'approved'`.

Contradicting evidence should create an `Evidence -[:CONTRADICTS]-> Claim` edge and move the application-level review view to `contested` or `review_needed`. It should not automatically mutate the decision to invalid or superseded.

This preserves the product distinction that a later discussion is not automatically a replacement decision.

### Required traversal support

The PoC verified the following capabilities.

#### Multi-hop traversal

The smoke test executed:

```cypher
MATCH (a:A {id: 'a'})-[:R]->+(x)
RETURN x.id AS id
ORDER BY id
```

Actual result:

```text
[{'id': 'b'}, {'id': 'c'}]
```

Relate therefore supports the quantified relationship syntax needed for bounded reachability and multi-hop impact analysis. The official README also demonstrates `-[:KNOWS]->+` traversal. [4]

#### Forward and backward relationship traversal

The PoC used both directions:

```cypher
(d:Decision)<-[:INFORMS]-(c:Claim)

(issue:Issue)-[:DEPENDS_ON]->(d:Decision)
```

Both executed successfully. This is enough to find evidence behind a decision and downstream work depending on it.

#### Property filtering

The PoC filtered by decision ID, status, issue status, proposed state, and ISO date strings. Relate supports normal `WHERE` predicates and parameter binding.

For dates, the MVP should use Relate temporal values or canonical ISO strings. ISO strings work for the fixed UTC-like dates in the PoC, but the production model should use a documented temporal representation so timezone and precision rules are explicit.

#### Optional matches and distinct results

The lineage and impact queries use `OPTIONAL MATCH` to preserve decisions with missing evidence or downstream work. The impact query uses `DISTINCT` because multiple evidence paths can otherwise multiply the same issue and pull request rows.

#### Vector search

The smoke test executed a vector index and `SEARCH` query:

```cypher
CREATE VECTOR INDEX doc_embed FOR (d:Doc) ON d.embedding

MATCH (d:Doc)
SEARCH d IN (VECTOR INDEX doc_embed FOR $q LIMIT 2)
SCORE AS score
RETURN d.id AS id, score
ORDER BY score DESC
```

Actual result:

```text
[{'id': 'd1', 'score': 1.0}, {'id': 'd2', 'score': 0.5}]
```

The official vector guide documents vector properties, similarity functions, vector indexes, pre-filtered top-k search, and hybrid vector/full-text search. [8]

Vector search is optional for DecisionTrace. It can retrieve candidate passages related to a user question. It cannot establish that a passage supports a claim, contradicts a claim, supersedes a decision, or affects a pull request. Those typed relationships should remain explicit graph data.

The official guide states that Relate’s vector index is a full scan with a bounded top-k heap, not an approximate HNSW index. Cost grows linearly with the indexed vectors. [8] This is acceptable for a small hackathon corpus and another reason not to build a large embedding system around it.

#### Indexing and performance

Relate supports indexes and constraints, and the repository feature list includes `EXPLAIN` and `PROFILE`. [4] The technical spike did not benchmark large data or establish a production latency advantage. The graph is memory-resident and must fit in RAM. [7]

Use indexes only after the basic workflow works. For the seeded demo, lookup by stable IDs and labels is enough. If adding a larger fixture, index `Decision.id`, `Source.id`, `Evidence.id`, and `Issue.id` where supported by the exact release syntax.

## Executable proof of concept

The complete runnable project is delivered alongside this report:

```text
decisiontrace-poc/
├── decisiontrace_poc.py
├── capability_smoke.py
├── baseline_comparison.py
├── requirements.txt
├── README.md
├── SCHEMA_AND_QUERIES.md
├── ACTUAL_OUTPUT.txt
└── decisiontrace.rl            # generated persistent .rl bundle
```

The primary file is `decisiontrace_poc.py`. It contains the complete dataset, seed logic, four required Cypher queries, close/reopen verification, and output formatting.

### Synthetic scenarios

The fixture includes:

- Three decisions.
- Six evidence records.
- Two claims.
- Six source artifacts.
- Three components.
- Three issues.
- Two pull requests.

The scenarios are:

**A. Current decision:** `dec-int` accepts integer identifiers for the billing database. It has supporting benchmark, design, and privacy evidence.

**B. Potential supersession:** `dec-uuid` proposes UUID migration and points to `dec-int` with `SUPERSEDES {state: 'proposed'}`. The original decision remains accepted because no replacement was approved.

**C. Unresolved conflict:** `dec-cache` is accepted, but later evidence contradicts the assumption that asynchronous cache invalidation is safe. No replacement decision exists, so the conflict remains visible.

### Query 1 — decision lineage

The PoC executes a parameterized query that returns the decision, claims, supporting or contradicting evidence, source artifacts, and any proposed replacement.

For `dec-int`, the actual output included four evidence records, including the later UUID proposal and its `review_needed` status. It also returned `replacement_id: 'dec-uuid'` and `supersession_state: 'proposed'`.

This demonstrates that the graph preserves both the original decision and the later proposal without silently replacing the original.

### Query 2 — impact analysis

The PoC traverses from `dec-int` to the billing database component, open issue `issue-101`, and pull request `pr-201`. It also returns the evidence sources linked to the decision.

Actual core result:

```text
component: Billing database
issue: Backfill billing identifiers
pull_request: Add billing ID backfill
```

### Query 3 — conflict detection

The conflict query found:

- `dec-cache` with contradicting evidence `ev-cache-2` and no replacement.
- `dec-int` with contradicting evidence `ev-uuid-1` and a proposed replacement `dec-uuid`.

This is the central DecisionTrace behavior: contradiction and proposed supersession are surfaced for review, not treated as automatic status changes.

### Query 4 — historical reconstruction

The PoC accepts an `$as_of` date and filters decisions by `created_at` and evidence by `observed_at`.

For `2025-04-01`, it returned the cache decision and the two March evidence records for the integer-ID decision. It excluded the April 5 privacy evidence and June 4 UUID proposal.

Relate does not provide automatic product-level time travel for decision state. Historical reconstruction must be implemented in the application with timestamps, immutable state events, or versioned relationships. The PoC uses timestamp filtering as the smallest valid approach.

### Persistence test

The script:

1. Creates the `.rl` store.
2. Populates the graph in an explicit transaction.
3. Runs all four queries.
4. Closes the connection.
5. Reopens the same `.rl` store.
6. Requeries decisions.
7. Asserts that all three decisions remain.

Actual output ended with:

```text
=== after close and reopen (3 rows) ===
{'id': 'dec-cache', 'status': 'accepted'}
{'id': 'dec-int', 'status': 'accepted'}
{'id': 'dec-uuid', 'status': 'proposed'}

PERSISTENCE TEST: PASS
```

## Baseline comparison

The project includes `baseline_comparison.py`, which answers the same small questions using ordinary Python dictionaries and list filtering.

Actual baseline output:

```text
lineage: 4 rows; 0.014 ms
impact: 1 rows; 0.007 ms
conflicts: 2 rows; 0.007 ms
```

The baseline can answer the tiny fixture. That is expected. It would be dishonest to claim a performance advantage from a dataset this small.

The meaningful Relate advantage is structural:

- Relationship direction and type are stored rather than reconstructed by application conventions.
- A new query can traverse existing edges without writing a new join loop for every path.
- Contradiction and proposed supersession are inspectable graph facts.
- Multi-hop impact analysis is expressed declaratively in Cypher.
- The same graph can support a UI, an agent tool, and a future graph visualization.

The baseline wins when the data is tiny, static, and used by one fixed workflow. Relate earns its place when DecisionTrace adds more artifact types, more relationship paths, and repeated questions over the same evolving evidence graph.

The correct hackathon claim is therefore **query and model clarity**, not speed.

## Recommended MVP architecture

Use the simplest architecture that keeps the graph workflow visible:

```text
Local fixture files / manual import
              |
              v
      Python DecisionTrace backend
              |
        relate.connect(.rl)
              |
       Relate decision graph
              |
     JSON query results for UI
```

Add an LLM only as an assistive extraction layer after the graph queries work:

```text
Source text -> LLM proposes evidence/claim edges -> human review -> Relate
```

Do not allow the LLM to silently mutate decision status. The graph should contain reviewed facts and explicit proposal states.

### What belongs in Relate

Store:

- Stable IDs and typed entities.
- Decision, claim, evidence, issue, PR, component, and source metadata.
- Typed relationships and relationship state.
- Exact short evidence passages needed for the demo.
- Source dates, retrieval dates, confidence, review status, and hashes.
- Decision status and supersession metadata.

### What belongs in ordinary application storage

Keep in local files or object storage:

- Original long documents, PDFs, email exports, and chat transcripts.
- Raw GitHub JSON or Markdown exports.
- Uploaded binary files.
- LLM prompts and extraction logs if they are too large for the graph.
- UI sessions and temporary files.

Each graph `Source` should contain a local path or URL, content hash, and exact anchor. Each `Evidence` should contain a short excerpt plus page, line, or character offsets where available. The UI should open the original source at that anchor.

### Backend interface

For the hackathon, expose four Python functions or HTTP endpoints:

```text
GET  /decisions/{id}/lineage
GET  /decisions/{id}/impact
GET  /conflicts
GET  /history?as_of=YYYY-MM-DD
```

Each function should:

1. Bind user values as parameters.
2. Execute one bounded Cypher query.
3. Return JSON-safe dictionaries.
4. Include source IDs and anchors in every material result.
5. Never return an ungrounded LLM statement as a decision fact.

A lightweight Streamlit or single-page UI can call these functions. No separate graph server is needed.

## Ranked technical risks and workarounds

| Risk | Status | Severity | Workaround |
|---|---|---:|---|
| Python API mismatch or immaturity | **Resolved for core path**: `relate-db==1.6.0` installed and executed | High | Pin `relate-db==1.6.0`; run the smoke test before building UI |
| Persistent store lifecycle | **Resolved for PoC**: close/reopen passed | High | Use one `.rl` file, close cleanly, keep backups, do not use `:memory:` for the demo |
| Historical decision state | **Confirmed limitation**: application concern, not automatic database time travel | High | Store event dates and immutable state/proposal records; query `as_of` explicitly |
| Cypher compatibility | **Core syntax verified**: CREATE, MATCH, OPTIONAL MATCH, WHERE, ORDER BY, DISTINCT, quantified traversal, vector SEARCH | Medium | Keep queries within tested syntax; run them against the pinned version |
| Concurrent writes | **Documented constraint**: one WAL write path; connections are thread-affine | High for production, low for demo | One backend writer; serialize edits; use directory stores for concurrent read-only readers |
| Graph size and memory | **Confirmed limitation**: live graph must fit in RAM; no spill-to-disk | Medium | Keep corpus bounded; store long originals outside the graph |
| Index performance | **Partly unresolved for product scale** | Medium | Use stable-ID lookups first; profile only after correctness; avoid claims about benchmark superiority |
| Vector search scope | **Resolved**: works, but full-scan top-k index | Low | Use vector retrieval only for candidate evidence; keep typed relationships explicit |
| Graph visualization | **Supported** through `cursor.graph()` and optional `relate.viz` | Low | Return paths and relationships as JSON first; add visualization only after core queries |
| LLM extraction errors | **Product risk** | High | Seed deterministic facts; show source excerpts; require review for conflict and supersession edges |
| Relationship quality | **Product risk** | High | Use stable IDs, provenance, review status, and human confirmation |
| External integrations | **Unbuilt by design** | Medium | Use local fixtures for hackathon; defer GitHub/Slack/OAuth |

The official Python thread example states that connections are thread-affine and that `relate.threadsafety` is 1. A connection opened on one thread must not be used from another. [10] The MVP should keep all graph calls on the backend thread or use one connection per worker.

## Implementation priorities

### First: lock down the graph and queries

- Keep the exact seed dataset in version control.
- Keep the four required Cypher queries passing.
- Add source anchors and stable IDs.
- Verify the close/reopen test on every change.

### Second: add reviewable evidence state

- Add UI controls for `verified`, `review_needed`, and `rejected` evidence.
- Add a separate `proposed` versus `approved` supersession action.
- Preserve every status change as an event or append-only record.

### Third: add a narrow UI

- Decision detail page with supporting and contradicting evidence.
- Impact page with affected components, issues, and PRs.
- Conflict queue with proposed replacement and review action.
- Source drawer with exact excerpt and timestamp.

Only after those work should the team add LLM extraction, embeddings, or graph visualization.

## Claude Code technical handoff

Implement the next stage from `/home/ubuntu/work/decisiontrace-poc`.

### Verified installation and initialization

```bash
python -m pip install relate-db==1.6.0
```

```python
import relate

db = relate.connect("./decisiontrace.rl")
```

Use `read_only=True` for read-only UI sessions. Use one writer connection for graph mutations. Do not use `:memory:` for the persistent demo.

### Schema

```text
Source
Evidence
Claim
Decision
Component
Issue
PullRequest

Evidence -[:FROM_SOURCE]-> Source
Evidence -[:SUPPORTS|CONTRADICTS|QUALIFIES]-> Claim
Claim -[:INFORMS]-> Decision
Decision -[:SUPERSEDES {state, proposed_at, approved_at}]-> Decision
Decision -[:AFFECTS]-> Component
Issue -[:DEPENDS_ON]-> Decision
PullRequest -[:IMPLEMENTS]-> Issue
PullRequest -[:IMPLEMENTS]-> Decision
```

### Exact queries

Use the complete parameterized statements in `decisiontrace_poc.py` under `QUERIES`:

- `lineage`
- `impact`
- `conflicts`
- `historical`

Do not replace the application-state rules with automatic mutation. Proposed supersession remains proposed until explicitly approved. Contradicting evidence remains visible and does not automatically invalidate a decision.

### Backend structure

```text
backend/
  db.py              # connect, close, seed, transaction helpers
  queries.py         # four Cypher statements
  models.py          # JSON serialization and validation
  review.py          # approve supersession / mark evidence reviewed
  app.py             # optional small HTTP or Streamlit entrypoint
fixtures/
  project.json
```

### Known limitations

- Graph working set is memory-resident.
- `.rl` single-file stores are exclusive while open.
- Connections are thread-affine.
- Historical reconstruction is application-managed.
- Vector indexes are useful for candidate retrieval but are not the decision model.
- No live connector or authentication layer has been implemented.

### Immediate next task

Build the smallest UI that renders one decision’s lineage, impact paths, and conflicts from the verified Cypher functions. Keep the data synthetic and deterministic. Do not start with ingestion, OAuth, or a general chat interface.

## Go/no-go recommendation

**Proceed with Relate for the DecisionTrace hackathon architecture.** The technical spike proved the core requirement: a Python application can build a persistent, queryable decision-evidence graph and answer a useful multi-hop engineering question.

The project should proceed only with the narrow MVP described here. Relate is the graph foundation. Python owns ingestion, provenance policy, review workflow, and API serialization. Original source files remain outside the graph with exact references stored in graph properties. LLMs may propose edges, but reviewed graph state must remain explicit and auditable.

## References

[1]: https://github.com/relatedb/relate/blob/main/docs/api/python/spec.md "Relate Python API specification"
[2]: https://relatedb.ai/docs/get-started/install "Relate installation guide"
[3]: https://github.com/relatedb/relate/blob/main/docs/api/python/spec.md "Relate Python connection and store behavior"
[4]: https://github.com/relatedb/relate "Relate official GitHub repository and Python quick start"
[5]: https://github.com/relatedb/relate/blob/main/docs/reference/python-library.md "Relate Python library reference"
[6]: https://github.com/relatedb/relate/blob/main/docs/api/python/examples/transaction.py "Relate Python transaction example"
[7]: https://github.com/relatedb/relate/blob/main/docs/guides/storage-engine.md "Relate storage engine and persistence guide"
[8]: https://github.com/relatedb/relate/blob/main/docs/guides/vector-similarity.md "Relate vector similarity guide"
[9]: https://github.com/relatedb/relate/blob/main/docs/api/python/examples/python_demo.py "Relate Python demo"
[10]: https://github.com/relatedb/relate/blob/main/docs/api/python/examples/thread_affinity.py "Relate Python thread affinity example"
