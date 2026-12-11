# DecisionTrace + Relate proof of concept (historical)

> Superseded by the application in the repository root. Kept for reference; see `docs/AUDIT.md` for the defects this PoC contained and how they were fixed.

This proof of concept validates a persistent, queryable decision/evidence graph using Relate from Python. It is intentionally local and synthetic: no GitHub, Slack, OAuth, LLM, or frontend is required.

## Requirements

- Python 3.9 or later
- A platform supported by the `relate-db` wheel

## Clean setup

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install relate-db
python decisiontrace_poc.py
```

The verified environment used `relate-db==1.6.0`, imported as `relate`.

## Files

- `decisiontrace_poc.py` — complete seed, schema, four Cypher workflows, close/reopen persistence test, and output.
- `baseline_comparison.py` — same fixture and questions using ordinary Python filtering.
- `capability_smoke.py` — variable-length traversal, vector index/search, and explicit transaction smoke tests.
- `decisiontrace.rl` — generated persistent Relate single-file bundle. Delete it to reseed.

## Run the tests

```bash
python capability_smoke.py
python decisiontrace_poc.py
python baseline_comparison.py
```

The main script creates three decisions:

- `dec-int`: accepted integer-ID decision with supporting evidence.
- `dec-uuid`: proposed UUID replacement, linked with `SUPERSEDES {state: 'proposed'}` but not approved.
- `dec-cache`: accepted cache decision with later contradicting evidence and no replacement decision.

The four required queries are stored in `QUERIES` in `decisiontrace_poc.py`:

1. `lineage` — decision, claims, supporting/contradicting evidence, source artifacts, and proposed replacement.
2. `impact` — affected components, open dependent issues, implementing pull requests, and relevant evidence sources.
3. `conflicts` — contradicting evidence and unreviewed proposed replacements.
4. `historical` — application-level as-of filtering using `created_at` and `observed_at` properties.

Relate does not provide automatic business-level temporal reconstruction. The application must store timestamps and query them explicitly. A later discussion is not automatically an approved replacement, and contradicting evidence does not automatically change decision status.

## Persistence

The main script opens `decisiontrace.rl`, writes the graph, closes the connection, reopens the same store, and verifies that all three decisions remain. Relate's persistent stores use a local WAL plus snapshot/checkpoint representation; the proof of concept does not use `:memory:` for the persistence test.

## Scope boundaries

The dataset is small enough to inspect manually. The graph demonstrates declarative multi-hop traversal and explicit provenance. It does not claim a performance advantage over Python filtering on a tiny fixture. It also does not include an LLM extraction layer; extraction should be added only after the graph workflow is stable.
