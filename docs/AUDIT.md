# Proof-of-concept audit

The original proof of concept (`poc/`) proved that Relate 1.6.0 works as an embedded, persistent graph store from Python. Running it on 2026-12-11 under Python 3.12 confirmed the capabilities: parameterised Cypher, quantified traversal, vector search, explicit transactions, and close/reopen persistence all work.

The domain model and queries had five defects. Each one is fixed in the application. The table names the test that guards each fix.

| # | Defect in the PoC | Observed symptom | Fix | Guarding test |
|---|---|---|---|---|
| A | `seed()` linked **both** `dec-int` and `dec-uuid` to claim `cl-int-1`. The UUID evidence was attached as `CONTRADICTS` on the integer claim. | The conflict query flagged the UUID proposal as contradicted by its own supporting evidence. Lineage for `dec-int` listed UUID evidence as part of its own reasoning. | Every decision has its own claims (`CLM-014-*`, `CLM-022-*`). The proposal relates to DEC-014 only through `SUPERSEDES {state: 'proposed'}`. RFC evidence that undermines DEC-014 is linked to the specific DEC-014 claim it challenges (privacy: `CONTRADICTS`, index performance: `QUALIFIES`). | `test_each_decision_has_its_own_claims`, `test_uuid_proposal_does_not_supersede` |
| B | The impact query joined `Evidence → Source` into the same row as `Issue → PullRequest`. | `impact` returned 4 rows for one issue and one PR: one copy per evidence record. `DISTINCT` could not help because evidence IDs differed per row. | Impact and lineage are separate statements. Impact is three independent queries (components, issues, PRs) plus one for adjacent work. Each returns distinct entities with the path that justifies them. | `test_impact_integer_decision`, `test_impact_unrelated_decision_is_selective` |
| C | The "historical" query filtered evidence by `observed_at` but returned the **current** `d.status`. | An as-of date before supersession still showed the present status. This is not reconstruction. | Append-only `StateEvent` nodes hold `from_state`, `to_state`, `effective_at`, `recorded_at`, `actor`, `reason` and `origin`. State at T is the latest event with `effective_at <= T`. `Decision.status` is only a cached projection, updated in the same transaction as the event. | `test_historical_state`, `test_accept_proposal_appends_history` |
| D | Evidence had `text`, `observed_at`, `confidence` and `review_status`, but no location in its source. | Users could not verify where an excerpt came from. | Evidence stores `excerpt`, `section`, `line_start`, `line_end`, `char_start`, `char_end` and `anchor`. The seeder computes anchors by locating each excerpt verbatim in the source file, and fails if one is missing. Sources store a `sha256` content hash, which the API re-verifies when serving the file. | `test_evidence_provenance_to_source` |
| E | Redundant or inconsistent edges: `Issue -[:RELATES_TO]-> Component`, `PullRequest -[:FROM_SOURCE]-> Source`, `PullRequest -[:IMPLEMENTS]-> Decision`. The schema document also listed `Source -[:CONTAINS]-> Evidence` next to `Evidence -[:FROM_SOURCE]-> Source`. | Two paths carried the same meaning, so impact could double-count. | One canonical direction per relationship and no stored inverses. `FROM_SOURCE` is used only for Evidence. A PR reaches a decision only through `IMPLEMENTS → Issue → DEPENDS_ON`. Issue location uses `IN_COMPONENT` (justified below). | `test_graph_edges_match_relate_records` |

## Other corrections

- **Wrong conflict query semantics.** The PoC's `WHERE` clause after the second `OPTIONAL MATCH` filtered only that optional match, not the rows. Review items are now derived by explicit rules in `backend/services/review.py`:
  - a proposed supersession;
  - contradicting evidence recorded after the decision was first accepted and not yet explicitly acknowledged;
  - a decision that is `contested` or `under_review`;
  - an orphaned proposal (its target is already superseded or rejected).

## Review findings addressed later (DT items)

A later product review found that the first version still conflated some concepts. Each was verified against the code and corrected:

- **Proposal vs reconsideration (DT-01, DT-02).** `available_actions` offered Accept/Reject to any `under_review` decision, so DEC-009 put under review would have been "accepted as a proposal". A proposal is now identified by a *proposed* outgoing SUPERSEDES edge (or never having been accepted); invalid proposal actions return 409.
- **Orphaned proposals (DT-03).** Proposals whose target became terminal vanished from the queue. They now get their own item with an explanation.
- **Acknowledgement (DT-04).** "Unreviewed" meant "observed after the last status change", so *Keep under review* silently cleared it. Acknowledgement is now explicit (`reviewed_at` on the evidence link plus a `ReviewEvent`).
- **Supersession history (DT-09).** Accepting overwrote the edge state while keeping a rationale that said "Not approved". The rationale is now proposal-only, and each transition is an append-only `ReviewEvent`.
- **Knowledge time (DT-10).** As-of queries used `observed_at`. They now use `recorded_at`.
- **Reason validation (DT-11).** Whitespace-only reasons passed the API's length check because stripping happened after validation; Pydantic now strips first.
- **Thread affinity.** Relate connections are thread-affine, and FastAPI runs sync handlers on a thread pool. The backend therefore owns one connection on one dedicated worker thread (`backend/database/connection.py`). Every query is marshalled onto that thread.
- **Null properties.** Relate does not store properties whose value is `null` on `CREATE`. For example, a first state event has no `from_state`, and a proposed supersession has no `decided_at`. API models treat these fields as optional.

## Model refinement: `IN_COMPONENT`

The brief's suggested relationships have no Issue→Component edge. The impact screen needs one for two things:

- Show which affected component each dependent issue sits in.
- Find *adjacent work*: issues in an affected component that depend on a **different** decision. ISS-447 is the example; it is in the Ledger store but depends on DEC-022.

`(Issue)-[:IN_COMPONENT]->(Component)` carries that fact. It is never used to decide whether an issue depends on a decision. Only `DEPENDS_ON` does that.
