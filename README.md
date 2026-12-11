# DecisionTrace

**A decision evidence graph for engineering teams.** Every architectural decision is linked to:

- the claims it rests on;
- the evidence for and against those claims;
- the exact lines in the source documents;
- the components, issues and pull requests that depend on it.

The questions a team usually answers from memory become traversals: *why did we decide this*, *is it still true*, *what breaks if we change it*, and *what status did this decision have on 1 March*.

The core question DecisionTrace answers, which issue trackers and document search struggle with:

> **This decision has changed. What evidence led to that change, and what engineering work still depends on the old decision?**

Built on [Relate](https://pypi.org/project/relate-db/) 1.6.0, an embedded graph database with Cypher. GitHub topic: `relate`.

![Overview](docs/screenshots/01-overview.png)

---

## The problem

Architecture decision records go stale quietly:

- A benchmark that justified a choice is re-run with different results.
- A postmortem contradicts an assumption.
- A newer RFC proposes a replacement.

The ADR still says "Accepted", and nobody can easily answer two questions:

1. **Lineage.** Which evidence does this decision actually rest on, and has any of it been contradicted since it was accepted?
2. **Impact.** If we replace this decision, which components, open issues and in-flight PRs are affected, and which are *not*?

## Why a graph

Both questions are traversals across seven kinds of entity. Lineage and direct impact are fixed-depth patterns; following a decision's *replacements* is variable-depth, because a decision can be superseded, and its successor superseded again:

```
Lineage:       Decision <-INFORMS- Claim <-SUPPORTS|CONTRADICTS|QUALIFIES- Evidence -FROM_SOURCE-> Source
Impact:        Decision -AFFECTS-> Component      Decision <-DEPENDS_ON- Issue <-IMPLEMENTS- PullRequest
Reassessment:  Issue -DEPENDS_ON-> old Decision <-SUPERSEDES*1..6 {approved}- Decision in force
```

In a relational schema these become join chains across link tables. The baseline in `poc/baseline_comparison.py` shows how they fan out. In Cypher each question is one readable pattern. Relationships carry their own properties, so the graph records *why* evidence contradicts a claim, and whether a supersession is merely proposed or approved. Relate runs embedded in the Python process and persists to a single `.rl` file, so there is no server to operate.

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    UI["React + TypeScript (Vite)<br/>Tailwind · React Flow · TanStack Query"]
  end
  subgraph "Python 3.12 process"
    API["FastAPI<br/>backend/api"] --> SVC["Services<br/>explorer · review · history"]
    SVC --> REPO["GraphRepository<br/>backend/repositories (all Cypher)"]
    REPO --> DB["Graph executor<br/>one thread owns the Relate connection"]
  end
  DB --> RL[("data/decisiontrace.rl<br/>Relate 1.6.0")]
  UI -- "/api (Vite proxy)" --> API
  SEED["backend/seed<br/>synthetic project + source docs"] --> DB
```

| Layer | Path | Responsibility |
|---|---|---|
| Database | `backend/database/` | `Graph` executes every statement on one dedicated thread because Relate connections are thread-affine. Also handles transactions and indexes. |
| Models | `backend/models/schemas.py` | Pydantic response and request models. |
| Repositories | `backend/repositories/` | Every Cypher statement, all parameterised. |
| Services | `backend/services/` | Impact paths, supersession reassessment, review-queue derivation, review actions and acknowledgements, as-of reconstruction, source integrity checks. |
| API | `backend/api/app.py` | Read-only endpoints plus six writes: `POST /api/decisions/{id}/review`, `POST /api/decisions/{id}/evidence/{evidence_id}/acknowledge`, `POST /api/decisions/{id}/stewardship` (owner, next review date), `POST /api/evidence/{id}/supersede`, `POST /api/evidence/{id}/retract-supersession` and `POST /api/supersessions/{from}/{to}/resolve` (a person confirms or revokes a supersession approved by a system; no UI yet). Every write checks its preconditions and writes inside one transaction (a conflicting concurrent write gets 409 and nothing is applied) and appends an event. `GET /api/integrity` is a read-only graph integrity report, summarised in `/api/health`. No arbitrary Cypher is accepted. |
| Upgrade | `backend/database/migrate.py` | Additive, idempotent upgrade of stores created by an earlier version (fills `Evidence.recorded_at` and supersession history, and adds missing demo issues once: a `Migration` marker node records that step, so a deleted issue is never resurrected and an issue whose decision is missing is skipped and reported). |
| Seed | `backend/seed/` | A deterministic demo project. Evidence anchors are computed from the real source files. |
| Frontend | `frontend/` | Seven routes (Overview, Decisions, Evidence graph, Impact analysis, Review queue, Sources, History), a global inspector drawer addressable by URL (`?inspect=ID`), and a command palette. |

No LLM is involved. Every relationship in the demo is authored data, and every state change goes through a human-confirmed review action.

## Graph schema

| Node | Key properties |
|---|---|
| `Decision` | `id, title, summary, status, status_changed_at, owner, created_at`, optional `next_review_at` |
| `Claim` | `id, text, subject` |
| `Evidence` | `id, excerpt, observed_at, recorded_at, confidence, review_status, section, line_start, line_end, char_start, char_end, anchor`; once marked superseded: `superseded_at, superseded_by, superseded_reason, replacement_evidence_id` |
| `Source` | `id, title, kind, author, published_at, path, content_hash, line_count` |
| `Component` | `id, name, description, owner` |
| `Issue` | `id, title, status, priority` |
| `PullRequest` | `id, title, status, author` |
| `StateEvent` | `id, seq, from_state, to_state, effective_at, recorded_at, actor, reason, origin, action` (decision status changes only) |
| `ReviewEvent` | `id, seq, kind: supersession\|acknowledgement\|metadata_change\|evidence_supersession`, plus `field, previous_value, new_value` for metadata changes, from_state, to_state, effective_at, recorded_at, actor, reason, origin, action`, plus `edge_from, edge_to` or `evidence_id, claim_id, relation` |

| Relationship | Properties |
|---|---|
| `(Claim)-[:INFORMS]->(Decision)` | |
| `(Evidence)-[:SUPPORTS\|CONTRADICTS\|QUALIFIES]->(Claim)` | `rationale, recorded_at`; once acknowledged: `reviewed_at, reviewed_by, review_note` |
| `(Evidence)-[:FROM_SOURCE]->(Source)` | |
| `(Decision)-[:AFFECTS]->(Component)` | |
| `(Decision)-[:SUPERSEDES]->(Decision)` | `state: proposed\|approved\|rejected, proposed_at, rationale` (the original proposal rationale, never overwritten); once decided: `decided_at, decided_by, decision_reason` |
| `(Issue)-[:DEPENDS_ON]->(Decision)` | |
| `(Issue)-[:IN_COMPONENT]->(Component)` | Location only, never dependency. Used to find adjacent work. |
| `(PullRequest)-[:IMPLEMENTS]->(Issue)` | |
| `(Decision)-[:HAS_STATE_EVENT]->(StateEvent)` | Append-only status history. |
| `(Decision)-[:HAS_REVIEW_EVENT]->(ReviewEvent)` | Append-only supersession transitions (linked to both decisions) and evidence acknowledgements. A SUPERSEDES edge's `state` always equals the `to_state` of its latest transition. |

**Two timestamps on evidence.** `observed_at` is when the event or measurement happened; `recorded_at` is when the team had it (by default the source's `published_at`). "Known as of" questions use `recorded_at` only. Example from the seed: EV-12's support tickets were observed in January but only recorded in ADR-009 on 3 February, so a 20 January query does not include them. This is not a bitemporal database: only decision status and evidence knowledge are reconstructed over time.

Each relationship has one canonical direction, and no inverses are stored. `Decision.status` is a cached projection of the latest `StateEvent`, written in the same transaction. History is never overwritten. [docs/AUDIT.md](docs/AUDIT.md) lists the proof-of-concept defects and how this model fixes them.

## Key Cypher

All statements live in [backend/repositories/queries.py](backend/repositories/queries.py).

Lineage is one row per evidence→claim link and never joins impact:

```cypher
MATCH (d:Decision {id: $id})<-[:INFORMS]-(c:Claim)
OPTIONAL MATCH (c)<-[r:SUPPORTS|CONTRADICTS|QUALIFIES]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
RETURN properties(c) AS claim, type(r) AS relation, properties(r) AS relation_props,
       properties(e) AS evidence, s{.id, .title, .kind, .author, .published_at} AS source
```

Impact uses independent queries, so a PR is never multiplied by evidence rows:

```cypher
MATCH (i:Issue)-[:DEPENDS_ON]->(d:Decision {id: $id})
OPTIONAL MATCH (i)-[:IN_COMPONENT]->(c:Component)
RETURN properties(i) AS issue, c{.id, .name} AS component,
       EXISTS { (d)-[:AFFECTS]->(c) } AS component_affected

MATCH (p:PullRequest)-[:IMPLEMENTS]->(i:Issue)-[:DEPENDS_ON]->(d:Decision {id: $id})
RETURN properties(p) AS pull_request, i{.id, .title, .status} AS issue
```

Adjacent work is in the same component but depends on a different decision:

```cypher
MATCH (d:Decision {id: $id})-[:AFFECTS]->(c:Component)<-[:IN_COMPONENT]-(i:Issue)-[:DEPENDS_ON]->(other:Decision)
WHERE other.id <> $id
RETURN DISTINCT properties(i) AS issue, c{.id, .name} AS component, other{.id, .title, .status} AS via_decision
```

Review actions append history; they never overwrite it:

```cypher
MATCH (d:Decision {id: $decision_id})
CREATE (d)-[:HAS_STATE_EVENT]->(e:StateEvent {id: $id, seq: $seq, from_state: $from_state, to_state: $to_state,
  effective_at: $effective_at, recorded_at: $recorded_at, actor: $actor, reason: $reason, origin: $origin, action: $action})
SET d.status = $to_state, d.status_changed_at = $effective_at
```

Work that still depends on a superseded decision uses a variable-length path. Only approved hops count, the head is the decision now in force, and Relate never reuses a relationship within a path, so cycles cannot loop; `*1..6` bounds the search. Every hop is returned so the UI can explain the result:

```cypher
MATCH (i:Issue)-[:DEPENDS_ON]->(old:Decision)
WHERE old.status = 'superseded' AND ($decision_id IS NULL OR old.id = $decision_id)
MATCH chain = (head:Decision)-[:SUPERSEDES*1..6]->(old)
WHERE all(r IN relationships(chain) WHERE r.state = 'approved')
  AND NOT EXISTS { (:Decision)-[a:SUPERSEDES]->(head) WHERE a.state = 'approved' }
  AND head.status <> 'superseded'
RETURN properties(i) AS issue, old{.id, .title, .status} AS old_decision, head{.id, .title, .status} AS successor,
       [n IN nodes(chain) | n{.id, .title, .status}] AS chain, ...
```

The service keeps open issues (with their PRs) as *work requiring reassessment*, lists closed issues separately as history, and keeps one entry per (issue, old decision), choosing the shortest chain. The same pattern finds the decision now in force for any superseded decision (`DECISION_IN_FORCE`).

To reconstruct status as of a date, the service takes each decision's latest event with `effective_at <= as_of`. See [backend/services/history.py](backend/services/history.py).

## Review semantics

Two kinds of decision can be under review, and they get different actions:

| | How it is identified | Actions |
|---|---|---|
| **Proposal** | An outgoing `SUPERSEDES {state: 'proposed'}` edge, or a new decision that was never accepted | Accept, reject, keep under review |
| **Existing decision under reconsideration** | Was accepted; challenged by evidence or put under review | Keep under review, mark contested, reaffirm. Accept/reject return **409**. |

- An approved or rejected SUPERSEDES edge never makes a decision a proposal.
- **Orphaned proposals.** If a proposal's target is already superseded or rejected (for example, a competing proposal was accepted first), the proposal gets its own review item explaining why it cannot be accepted. Accepting it returns 409; it can be rejected or kept under review. Nothing is deleted.
- **Acknowledgement is explicit.** Changing a decision's status never acknowledges evidence. Each challenging evidence link is *not acknowledged*, *acknowledged*, *considered but unresolved* (acknowledged while the decision is still under review or contested) or *led to a review outcome*. Reaffirming requires every contradicting item recorded since acceptance to be acknowledged; the review dialog does this explicitly in the same transaction.
- Reasons are stripped before validation, so whitespace-only reasons are rejected with 422.

## Keeping decisions current

- **Evidence freshness** is computed on read from the evidence's `observed_at` and a per-source-kind policy in `backend/config.py` (`FRESHNESS_POLICY`, overridable with the `DECISIONTRACE_FRESHNESS_POLICY` JSON env var, merged per kind and field over the defaults, e.g. `{"benchmark": {"review_after_days": 90}}`; `{"review": null}` turns a kind off; kinds are case-insensitive; an invalid value stops the server at startup with a readable error). Defaults: benchmarks 180 days, reviews 365 days; ADRs, RFCs and postmortems have no expiry and are never flagged for age. States: *current*, *re-check due soon*, *stale*, *no policy*, and *age unknown* when `observed_at` is missing, unreadable or in the future (shown, never treated as stale). Date-only and naive timestamps are read as UTC. They stay separate from *superseded* (a person recorded that newer evidence replaces it), *unverified* (`review_status`) and *contradicted* (claim-level, handled by acknowledgements). Every flag carries an explanation.
- **Decision roll-up.** Stale or superseded *supporting* evidence is listed on the decision, naming the evidence responsible. A decision enters the review queue for it only if the concern arose after the decision was last assessed (any status change or reaffirmation by a person). Status never changes automatically.
- **Ownership.** *Owner* (accountable, editable) is distinct from *Created by* (the actor on the decision's creation event, or *Unknown* when that is missing or reconstructed) and *Last assessed* (latest human status change or reaffirmation).
- **Review scheduling.** An optional next review date puts the decision in the queue as *review due soon* (within `DECISIONTRACE_REVIEW_DUE_SOON_DAYS`, default 14) or *review overdue*, until someone assesses it on or after that date. Dates are UTC calendar days: a review is *due today* through its whole day and *overdue* from the next; past dates are rejected. Only conclusive actions count as an assessment (reaffirm, mark contested, accept or reject a proposal, or a recorded status change); *keep under review* defers and does not, nor does being superseded as a side effect. Owner and date changes append `metadata_change` review events with previous and new values.
- **Lineage.** The decision page shows the approved supersessions a decision is connected to in topological order (each decision after everything it replaced; approval time breaks ties), with exactly what each one replaced, so merges and parallel lines are never shown as one chain. Each transition shows who approved it: the edge's `decided_by`, else the actor of the matching review or state event, else *Unknown*; events reconstructed by a store upgrade never count as an approver. Pending proposals are listed only where they touch the decision's own line; cycles and double supersessions are reported as integrity problems.
- **Evidence supersession** can be recorded only with a replacement that is current and either comes from the same source or bears on a shared claim the same way (supporting evidence is never replaced by evidence that only qualifies or contradicts the claim; the dialog offers just those), after a confirmation step. A mistaken supersession is corrected with an append-only *retraction*; both events stay in the history.
- **Work on rejected proposals.** Open issues that depend on a rejected proposal are listed under reassessment as *Depends on a rejected proposal*, separately from supersession chains.

## Screens

| | |
|---|---|
| **Overview.** Derived metrics, recent activity, items needing attention, components. ![](docs/screenshots/01-overview.png) | **Decision detail.** Claims with supporting, contradicting and qualifying evidence; supersession banner; downstream work; history. ![](docs/screenshots/02-decision-detail.png) |
| **Evidence graph.** Deterministic layered layout from Source to PR. Expand, focus, inspect. ![](docs/screenshots/03-evidence-graph.png) | **Impact analysis.** Components, issues and PRs, each with the path that justifies it; adjacent work; selectivity. ![](docs/screenshots/04-impact-analysis.png) |
| **Review queue.** Side-by-side comparison of a proposal against the current decision, with confirmed actions. ![](docs/screenshots/05-review-queue.png) | **Source inspector.** The original document with highlighted evidence lines and an integrity check (sha256). ![](docs/screenshots/06-source-inspector.png) |
| **History.** Swimlanes, decision status as of a date, evidence known as of a date, and the append-only event log. ![](docs/screenshots/07-history.png) | **Proposal.** The UUIDv7 proposal shown as *under review*, not as a replacement. ![](docs/screenshots/08-proposal.png) |

The screenshots predate the review-semantics and reassessment changes; they show the layout but not the *Work requiring reassessment* section or the acknowledgement states.

The Decision Explorer list is at `/decisions`. A global inspector drawer opens any entity, and **Ctrl+K** opens search.

## Demo data: "Ledgerline Billing"

All data is synthetic: 5 decisions, 9 claims, 13 evidence records, 8 source documents (in `backend/seed/sources/`), 4 components, 8 issues, 4 PRs, 11 state events and 3 supersession transition events.

| Scenario | What it shows |
|---|---|
| **DEC-014** int64 identifiers, *accepted* | Full lineage. A privacy review contradicts one claim, and an RFC qualifies another. |
| **DEC-022** UUIDv7 proposal, *under review* | Linked to DEC-014 by `SUPERSEDES {state: 'proposed'}`. It does **not** replace DEC-014 until a reviewer accepts it. |
| **DEC-009** async cache invalidation, *accepted* | Incident INC-2026-1119 contradicts a claim. The decision is flagged for review, **not** auto-invalidated. |
| **DEC-003** balance cache TTL, *superseded* | Superseded by DEC-009 via an approved edge. Open issue **ISS-398** still depends on it, so it appears under *Work requiring reassessment* from the start. EV-12 shows observed (January) vs recorded (February). |
| **DEC-031** OpenTelemetry, *accepted* | Unrelated. Shows that impact analysis is selective. |

## Install and run

Requirements: **Python 3.12** (or [uv](https://docs.astral.sh/uv/), which fetches it) and **Node.js 20+**.

### Quick start (one command)

```powershell
.\run.ps1            # Windows
```

```bash
./run.sh             # macOS / Linux
```

The script creates the virtualenv, installs dependencies, builds the frontend (the first time only), seeds the demo store if it is empty, and serves the whole app on **http://localhost:8000**. Use `-Reset` / `--reset` to start from a pristine demo store, and `-Port` / `PORT=` to change the port. The API docs are at `/docs`.

After you change frontend code, delete `frontend/dist` (or run `npm --prefix frontend run build`) so the script serves the new build. For development with hot reload, use the two-process setup below.

### 1. Backend

Windows (PowerShell):

```powershell
py -3.12 -m venv .venv          # or: uv venv --seed --python 3.12
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

macOS / Linux:

```bash
python3.12 -m venv .venv        # or: uv venv --seed --python 3.12
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Frontend

```bash
cd frontend
npm install
cd ..
```

### 3. Seed (optional)

The API seeds `data/decisiontrace.rl` automatically on first start if the store is empty. To reset to the pristine demo state, **stop the backend first** (a `.rl` file is opened exclusively by one process), then run:

```bash
python -m backend.seed.seed --reset
```

### 4. Run

Use two terminals, each with the virtualenv active for the backend:

```bash
python -m uvicorn backend.api.app:app --port 8000
```

```bash
npm --prefix frontend run dev
```

Open **http://localhost:5173**. The Vite dev server proxies `/api` to port 8000. The API docs are at http://127.0.0.1:8000/docs.

Store configuration (validated at startup; a mistake stops the server with a `ConfigError`):

| Set | Project | Store | Demo seed and demo upgrades |
|-----|---------|-------|-----------------------------|
| nothing | Ledgerline demo | `data/decisiontrace.rl` | yes (seeded when empty) |
| `DECISIONTRACE_PROJECT=acme-api` | `acme-api` | `data/projects/acme-api.rl` | never |
| `DECISIONTRACE_PROJECT=acme-api` + `DECISIONTRACE_DB=D:/stores/acme.rl` | `acme-api` | that path | never |
| `DECISIONTRACE_PROJECT=ledgerline-billing` + `DECISIONTRACE_DB=...` | Ledgerline demo | that path (outside `data/`, or the canonical store) | only if it is the canonical store; a copy elsewhere is opened as it is |
| `DECISIONTRACE_DB` alone | refused | | |

A project id is lower-case letters, digits, `-` and `_` (max 64, not a Windows device name such as `con`). A non-demo store given with `DECISIONTRACE_DB` may not sit in `data/` outside `data/projects/`, where the demo store and its backups live, nor be one of them by another name (hard link, symlink, `\\?\` path); the demo identity may use only `data/decisiontrace.rl` inside `data/`. `data/projects` must be a real folder, not a symlink or junction. `python -m backend.seed.seed` refuses to run for a non-demo project. The active project and store are logged at startup and shown in `/api/health`.

### 5. Test

```bash
python -m pytest
```

There are 143 tests (`tests/test_api.py`, `tests/test_review_semantics.py`, `tests/test_maintenance.py`, `tests/test_integrity.py`, `tests/test_consistency.py`, `tests/test_graph_integrity.py`, `tests/test_fix_pass.py`), each against a fresh temporary `.rl` store; the demo store is never touched. Date-dependent tests use a fixed clock (`tests/conftest.py`). They cover:

- seed integrity and separate claims per decision;
- impact selectivity with exact expected IDs;
- graph edges matching direct Relate queries;
- provenance and hashes;
- every review action and its invalid transitions (404/409/422);
- proposal vs existing-decision actions, orphaned and competing proposals;
- supersession transition history and preserved rationale;
- explicit evidence acknowledgement;
- work still depending on superseded decisions, including a two-hop chain;
- "known as of" using recording time, not observation time;
- whitespace-only reasons;
- historical reconstruction before and after a change;
- persistence across a close and reopen, and upgrading an older store;
- concurrent conflicting writes through the API (one succeeds, the rest get 409) and rollback on injected failures;
- freshness configuration validation, missing/naive/future timestamps, scheduling boundaries;
- topological lineage with out-of-order chains, merges, branches and cycles, and approver attribution;
- the graph integrity report, including invalid successors, invalid edge states and self-supersession;
- every main screen staying available (200) when one record has a missing or malformed timestamp or source kind;
- review-queue urgency order, a proposal's own schedule and contradictions, and consistent composite reads under concurrent writes.

Build the frontend for production with:

```bash
npm --prefix frontend run build
```

## Demo workflow (about 4 minutes)

Start from a fresh seed.

1. **Overview.** *Work requiring reassessment* already shows ISS-398, still built on DEC-003, which DEC-009 superseded in February. The review list separates a proposal review (DEC-014 ← DEC-022) from an existing decision under reconsideration (DEC-009).
2. **Decisions → DEC-014.** Walk the claims. The privacy review *contradicts* the "IDs are not sensitive" claim. Click the source link on EV-04: the **Source** opens at the highlighted lines with a breadcrumb *Back to DEC-014*. Return.
3. **Evidence graph → DEC-014.** Lineage on the left, impact on the right. Click EV-06: *Expand 1 new relationship* (two of its three are already shown). Click the dashed `SUPERSEDES · proposed` label to inspect the edge and its rationale.
4. **Review queue → DEC-009.** An existing decision, so only *Keep under review*, *Mark contested* and *Reaffirm* are offered. Note the explanation: EV-09 contradicts the claim while EV-10 only qualifies it. Choose **Keep under review**: EV-09 stays *not acknowledged*. Click **Acknowledge** on EV-09: it becomes *considered · unresolved*.
5. **Review queue → DEC-014.** Compare with the DEC-022 proposal. Click **Accept proposal**: the dialog lists ISS-412, ISS-420 and PR-1187 as work that will need reassessment. Confirm.
6. **Overview / Impact → DEC-014.** *Work requiring reassessment* now shows "ISS-412 still depends on DEC-014, which was superseded by DEC-022", with PR-1187 and the path. Closed ISS-418 is listed as history, not as a problem. DEC-031 never appears.
7. **History.** Step through every recorded change with the arrows. At 20 Jan 2026 DEC-003 has no known contradictions; at 10 Feb 2026 EV-12 is known. The event log shows the supersession transition (proposed → approved) with your reason, after the original proposal event.

Reset afterwards (see below).

### Reset or restore the demo data

The store is a single `.rl` file, exclusive to one process. **Stop the backend first.** To keep the current state, copy `data/decisiontrace.rl` somewhere safe; to restore it, stop the backend and copy it back. To reset to the pristine seed:

```bash
python -m backend.seed.seed --reset
```

Stores created by an earlier version of DecisionTrace are upgraded in place on startup (additive only), but they keep the older demo content; reseed to get ISS-398 and the corrected seed rationale and timestamps.

## Known limitations

- **Single process.** A Relate `.rl` file is exclusive to one process. Run one API worker; stop it before reseeding.
- **No authentication.** The reviewer name is chosen in the UI and stored in `localStorage`, so it is attribution, not identity.
- **Desktop layout.** The shell has a minimum width of 1180 px and is not designed for mobile. Checked at 1280 px and 1920 px.
- **History is status history, not a graph snapshot.** Decision status and evidence knowledge are reconstructed as of a date; claims, relationships, issues and PRs are always current.
- **Reassessment uses issue status only.** An issue is "open" when its status is `open`; PRs are shown for context. Depth is capped at 6 supersession hops.
- **One project.** The project selector shows the single seeded project; multi-project data is not modelled.
- **Synthetic data, no ingestion.** There are no importers for real ADR repositories, issue trackers or Git hosts. All relationships in the demo are authored by hand.
- **No AI features.** Nothing is generated or inferred. This is deliberate, so nothing can silently change a decision's state.
- **No undo.** History is append-only by design; to reverse an action, take another action (for example reaffirm, or retract an evidence supersession), or reseed.
- **Integrity is reported, not repaired.** `GET /api/integrity` finds cycles, double supersession, approved successors that were never accepted, invalid edge states, self-supersession, status/edge mismatches, orphaned proposals and timestamp problems; a missing timestamp that makes an answer incomplete is an error, so `/api/health` shows `ok: false`. Fixing them is a deliberate data correction. While an error touches a decision, its page says so at the top and does not name a decision in force.

## Repository layout

```
backend/        FastAPI app, services, repository (Cypher), Relate connection, seed
frontend/       React + TypeScript UI
tests/          pytest API tests
docs/           AUDIT.md (PoC defects and fixes), screenshots, feasibility report
poc/            Original proof of concept, kept for reference
data/           Runtime .rl store (git-ignored)
```
