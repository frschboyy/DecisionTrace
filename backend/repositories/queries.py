"""Every Cypher statement used by the application, in one place.

Rules followed throughout:
- All user-supplied values are bound as parameters, never interpolated.
- Lineage (evidence/sources) and impact (components/issues/PRs) are separate
  queries, so one path can never multiply the rows of the other.
- Relationship directions are canonical; no inverse edges are stored.
"""

# ---------------------------------------------------------------- decisions
LIST_DECISIONS = """
MATCH (d:Decision)
RETURN properties(d) AS decision,
       [(d)-[:AFFECTS]->(c:Component) | c{.id, .name}] AS components,
       COUNT { (d)<-[:INFORMS]-(:Claim) } AS claim_count,
       COUNT { (d)<-[:INFORMS]-(:Claim)<-[:SUPPORTS|CONTRADICTS|QUALIFIES]-(:Evidence) } AS evidence_link_count,
       COUNT { (d)<-[:DEPENDS_ON]-(:Issue) } AS issue_count
ORDER BY d.id
"""

GET_DECISION = """
MATCH (d:Decision {id: $id})
RETURN properties(d) AS decision,
       [(d)-[:AFFECTS]->(c:Component) | properties(c)] AS components
"""

# Lineage: Decision <- Claim <- Evidence -> Source. One row per evidence->claim
# relationship (an evidence node has exactly one source).
DECISION_LINEAGE = """
MATCH (d:Decision {id: $id})<-[:INFORMS]-(c:Claim)
OPTIONAL MATCH (c)<-[r:SUPPORTS|CONTRADICTS|QUALIFIES]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
RETURN properties(c) AS claim, type(r) AS relation, properties(r) AS relation_props,
       properties(e) AS evidence, s{.id, .title, .kind, .author, .published_at} AS source
ORDER BY c.id, e.recorded_at
"""

DECISION_SUPERSESSIONS = """
MATCH (d:Decision {id: $id})
OPTIONAL MATCH (d)-[out:SUPERSEDES]->(older:Decision)
OPTIONAL MATCH (newer:Decision)-[inc:SUPERSEDES]->(d)
RETURN collect(DISTINCT CASE WHEN older IS NULL THEN NULL ELSE
         {direction: 'supersedes', decision: older{.id, .title, .status}, edge: properties(out)} END) AS outgoing,
       collect(DISTINCT CASE WHEN newer IS NULL THEN NULL ELSE
         {direction: 'superseded_by', decision: newer{.id, .title, .status}, edge: properties(inc)} END) AS incoming
"""

# ------------------------------------------------------------------- impact
IMPACT_COMPONENTS = """
MATCH (d:Decision {id: $id})-[:AFFECTS]->(c:Component)
RETURN properties(c) AS component
ORDER BY c.id
"""

IMPACT_ISSUES = """
MATCH (i:Issue)-[:DEPENDS_ON]->(d:Decision {id: $id})
OPTIONAL MATCH (i)-[:IN_COMPONENT]->(c:Component)
RETURN properties(i) AS issue, c{.id, .name} AS component,
       EXISTS { (d)-[:AFFECTS]->(c) } AS component_affected
ORDER BY i.id
"""

IMPACT_PULL_REQUESTS = """
MATCH (p:PullRequest)-[:IMPLEMENTS]->(i:Issue)-[:DEPENDS_ON]->(d:Decision {id: $id})
RETURN properties(p) AS pull_request, i{.id, .title, .status} AS issue
ORDER BY p.id
"""

# Work that shares an affected component but depends on a different decision.
IMPACT_ADJACENT = """
MATCH (d:Decision {id: $id})-[:AFFECTS]->(c:Component)<-[:IN_COMPONENT]-(i:Issue)-[:DEPENDS_ON]->(other:Decision)
WHERE other.id <> $id
RETURN DISTINCT properties(i) AS issue, c{.id, .name} AS component, other{.id, .title, .status} AS via_decision
ORDER BY issue.id
"""

# ------------------------------------------------------ supersession impact
# Work that still depends on a decision that has since been superseded.
# Variable-length: follow 1..MAX_CHAIN approved SUPERSEDES hops back from the
# decision currently in force (the head, which nothing approved supersedes) to
# the old decision the work depends on. Relate never reuses a relationship
# inside one path, so cycles cannot loop; the hop bound caps the search.
# Rejected or merely proposed edges never count. Every hop is returned so the
# UI can show the reasoning path.
SUPERSEDED_DEPENDENCIES = """
MATCH (i:Issue)-[:DEPENDS_ON]->(old:Decision)
WHERE old.status = 'superseded' AND ($decision_id IS NULL OR old.id = $decision_id)
MATCH chain = (head:Decision)-[:SUPERSEDES*1..6]->(old)
WHERE all(r IN relationships(chain) WHERE r.state = 'approved')
  AND NOT EXISTS { (:Decision)-[a:SUPERSEDES]->(head) WHERE a.state = 'approved' }
  AND head.status <> 'superseded'
OPTIONAL MATCH (i)-[:IN_COMPONENT]->(c:Component)
RETURN properties(i) AS issue, old{.id, .title, .status, .status_changed_at} AS old_decision,
       head{.id, .title, .status} AS successor,
       [n IN nodes(chain) | n{.id, .title, .status}] AS chain,
       [r IN relationships(chain) | {state: r.state, decided_at: r.decided_at, decided_by: r.decided_by}] AS hops,
       [r IN relationships(chain) | {actor_kind: r.actor_kind, origin: r.origin}] AS attribution,
       c{.id, .name} AS component,
       EXISTS { (old)-[:AFFECTS]->(c) } AS old_affects_component,
       EXISTS { (head)-[:AFFECTS]->(c) } AS successor_affects_component,
       [(p:PullRequest)-[:IMPLEMENTS]->(i) | p{.id, .title, .status}] AS pull_requests
ORDER BY old.id, i.id
"""

# Work that depends on a proposal that was rejected. Kept apart from the
# supersession chains above: a rejected proposal never replaced anything, so the
# decision it targeted is still in force and is returned alongside.
REJECTED_DEPENDENCIES = """
MATCH (i:Issue)-[:DEPENDS_ON]->(d:Decision)
WHERE d.status = 'rejected' AND ($decision_id IS NULL OR d.id = $decision_id)
OPTIONAL MATCH (i)-[:IN_COMPONENT]->(c:Component)
RETURN properties(i) AS issue, d{.id, .title, .status, .status_changed_at} AS decision, c{.id, .name} AS component,
       [(d)-[s:SUPERSEDES]->(t:Decision) WHERE s.state = 'rejected' | t{.id, .title, .status}] AS targets,
       [(p:PullRequest)-[:IMPLEMENTS]->(i) | p{.id, .title, .status}] AS pull_requests
ORDER BY d.id, i.id
"""

# For a superseded decision: the decision now in force, reached by following
# approved SUPERSEDES edges forward through any number of replacements (1..6).
DECISION_IN_FORCE = """
MATCH chain = (head:Decision)-[:SUPERSEDES*1..6]->(d:Decision {id: $id})
WHERE all(r IN relationships(chain) WHERE r.state = 'approved')
  AND NOT EXISTS { (:Decision)-[a:SUPERSEDES]->(head) WHERE a.state = 'approved' }
RETURN head{.id, .title, .status} AS head, [n IN nodes(chain) | n.id] AS chain, size(relationships(chain)) AS depth,
       [r IN relationships(chain) | {actor_kind: r.actor_kind, origin: r.origin}] AS attribution
ORDER BY depth
LIMIT 1
"""

# ------------------------------------------------------------------ history
ALL_STATE_EVENTS = """
MATCH (d:Decision)-[:HAS_STATE_EVENT]->(e:StateEvent)
RETURN d{.id, .title} AS decision, properties(e) AS event
ORDER BY e.effective_at, e.seq
"""

DECISION_STATE_EVENTS = """
MATCH (d:Decision {id: $id})-[:HAS_STATE_EVENT]->(e:StateEvent)
RETURN properties(e) AS event
ORDER BY e.effective_at, e.seq
"""

MAX_EVENT_SEQ = "MATCH (e:StateEvent) RETURN coalesce(max(e.seq), 0) AS seq"

# Conditional on the status the caller read: if another write moved the decision
# in between, nothing matches and the caller aborts its transaction.
APPEND_STATE_EVENT = """
MATCH (d:Decision {id: $decision_id})
WHERE d.status = $from_state
CREATE (d)-[:HAS_STATE_EVENT]->(e:StateEvent {
  id: $id, seq: $seq, from_state: $from_state, to_state: $to_state,
  effective_at: $effective_at, recorded_at: $recorded_at,
  actor: $actor, actor_kind: $actor_kind, reason: $reason, origin: $origin, action: $action})
SET d.status = $to_state, d.status_changed_at = $effective_at
RETURN properties(e) AS event
"""

# Only the current state and the decision metadata change. Approval also requires
# that nothing approved already supersedes the target (one successor per decision). The original
# proposal rationale and proposed_at are never overwritten; every transition is
# also appended as a ReviewEvent (see APPEND_REVIEW_EVENT).
SET_SUPERSESSION_STATE = """
MATCH (p:Decision {id: $from_id})-[s:SUPERSEDES]->(t:Decision {id: $to_id})
WHERE s.state = $expected_state
  AND ($state <> 'approved' OR NOT EXISTS { (w:Decision)-[a:SUPERSEDES]->(t) WHERE a.state = 'approved' AND w.id <> p.id })
SET s.state = $state, s.decided_at = $decided_at, s.decided_by = $decided_by, s.decision_reason = $decision_reason,
    s.actor_kind = $actor_kind, s.origin = $origin
RETURN properties(s) AS edge
"""

# Review events record transitions that are not decision-status changes:
# a SUPERSEDES edge moving between states, or an explicit acknowledgement of
# challenging evidence. Append-only, linked to every decision involved.
MAX_REVIEW_SEQ = "MATCH (e:ReviewEvent) RETURN coalesce(max(e.seq), 0) AS seq"

APPEND_REVIEW_EVENT = """
MATCH (d:Decision) WHERE d.id IN $decision_ids
WITH collect(d) AS ds
CREATE (e:ReviewEvent {id: $id, seq: $seq, kind: $kind, to_state: $to_state, effective_at: $effective_at,
  recorded_at: $recorded_at, actor: $actor, actor_kind: $actor_kind, reason: $reason, origin: $origin, action: $action})
SET e += $extra
FOREACH (d IN ds | CREATE (d)-[:HAS_REVIEW_EVENT]->(e))
RETURN properties(e) AS event, size(ds) AS linked
"""

DECISION_REVIEW_EVENTS = """
MATCH (d:Decision {id: $id})-[:HAS_REVIEW_EVENT]->(e:ReviewEvent)
RETURN properties(e) AS event
ORDER BY e.effective_at, e.seq
"""

ALL_REVIEW_EVENTS = """
MATCH (e:ReviewEvent)
RETURN properties(e) AS event, [(d:Decision)-[:HAS_REVIEW_EVENT]->(e) | d.id] AS decision_ids
ORDER BY e.effective_at, e.seq
"""

# Explicit acknowledgement of challenging evidence on one decision's claims.
ACKNOWLEDGE_EVIDENCE = """
MATCH (d:Decision {id: $decision_id})<-[:INFORMS]-(c:Claim)<-[r:CONTRADICTS|QUALIFIES]-(e:Evidence {id: $evidence_id})
WHERE r.reviewed_at IS NULL OR c.id + '|' + type(r) IN $replaceable
WITH r, c, r.reviewed_at AS prev_at, r.reviewed_by AS prev_by, r.reviewed_kind AS prev_kind, r.reviewed_origin AS prev_origin
SET r.reviewed_at = $at, r.reviewed_by = $actor, r.review_note = $reason,
    r.reviewed_kind = $actor_kind, r.reviewed_origin = $origin
RETURN type(r) AS relation, c.id AS claim_id, prev_at, prev_by, prev_kind, prev_origin
"""

# Owner / next review date. Only whitelisted keys reach here (see ReviewService.update_stewardship);
# a null value removes the property. Each change is also appended as a ReviewEvent.
SET_DECISION_FIELDS = """
MATCH (d:Decision {id: $id})
SET d += $fields
RETURN properties(d) AS decision
"""

# Flag evidence as replaced by newer evidence. Nothing is deleted: its links to claims stay.
MARK_EVIDENCE_SUPERSEDED = """
MATCH (e:Evidence {id: $id})
WHERE e.superseded_at IS NULL
SET e.superseded_at = $at, e.superseded_by = $actor, e.superseded_reason = $reason, e.replacement_evidence_id = $replacement_id
RETURN properties(e) AS evidence
"""

# Undo the flag only; the supersession and its retraction both stay as ReviewEvents.
RETRACT_EVIDENCE_SUPERSESSION = """
MATCH (e:Evidence {id: $id})
WHERE e.superseded_at IS NOT NULL
REMOVE e.superseded_at, e.superseded_by, e.superseded_reason, e.replacement_evidence_id
RETURN properties(e) AS evidence
"""

# Evidence that may replace $id: not itself superseded, and about the same thing, meaning
# from the same source or linked to one of the same claims.
REPLACEMENT_CANDIDATES = """
MATCH (e:Evidence {id: $id})-[:FROM_SOURCE]->(src:Source)
MATCH (o:Evidence)-[:FROM_SOURCE]->(s:Source)
WHERE o.id <> e.id AND o.superseded_at IS NULL
  AND (s.id = src.id OR EXISTS { (e)-[r1:SUPPORTS|CONTRADICTS|QUALIFIES]->(:Claim)<-[r2:SUPPORTS|CONTRADICTS|QUALIFIES]-(o) WHERE type(r1) = type(r2) })
RETURN properties(o) AS evidence, s{.id, .title, .kind} AS source, s.id = src.id AS same_source,
       [(e)-[r1:SUPPORTS|CONTRADICTS|QUALIFIES]->(c:Claim)<-[r2:SUPPORTS|CONTRADICTS|QUALIFIES]-(o) WHERE type(r1) = type(r2) | c.id] AS shared_claims
ORDER BY o.observed_at DESC, o.id
"""

# ------------------------------------------------------------------- review
PROPOSED_SUPERSESSIONS = """
MATCH (p:Decision)-[s:SUPERSEDES]->(t:Decision)
WHERE s.state = 'proposed'
RETURN properties(p) AS proposal, properties(t) AS target, properties(s) AS edge,
       [(w:Decision)-[a:SUPERSEDES]->(t) WHERE a.state = 'approved' | {decision: w{.id, .title, .status}, decided_at: a.decided_at}] AS target_superseded_by
ORDER BY t.id, p.id
"""

CONTRADICTIONS = """
MATCH (d:Decision)<-[:INFORMS]-(c:Claim)<-[r:CONTRADICTS|QUALIFIES]-(e:Evidence)-[:FROM_SOURCE]->(s:Source)
RETURN d.id AS decision_id, type(r) AS relation, properties(r) AS relation_props,
       c{.id, .text} AS claim, properties(e) AS evidence, s{.id, .title, .kind} AS source
ORDER BY d.id, e.recorded_at
"""

# -------------------------------------------------------- evidence / sources
GET_EVIDENCE = """
MATCH (e:Evidence {id: $id})-[:FROM_SOURCE]->(s:Source)
RETURN properties(e) AS evidence, properties(s) AS source,
       [(e)-[r:SUPPORTS|CONTRADICTS|QUALIFIES]->(c:Claim) |
          {relation: type(r), rationale: r.rationale, claim: c{.id, .text},
           decisions: [(c)-[:INFORMS]->(d:Decision) | d{.id, .title, .status}]}] AS links
"""

LIST_SOURCES = """
MATCH (s:Source)
RETURN properties(s) AS source, COUNT { (s)<-[:FROM_SOURCE]-(:Evidence) } AS evidence_count,
       [(s)<-[:FROM_SOURCE]-(:Evidence)-[:SUPPORTS|CONTRADICTS|QUALIFIES]->(:Claim)-[:INFORMS]->(d:Decision) | d.id] AS decision_ids
ORDER BY s.published_at DESC
"""

GET_SOURCE = "MATCH (s:Source {id: $id}) RETURN properties(s) AS source"

SOURCE_EVIDENCE = """
MATCH (s:Source {id: $id})<-[:FROM_SOURCE]-(e:Evidence)
RETURN properties(e) AS evidence,
       [(e)-[r:SUPPORTS|CONTRADICTS|QUALIFIES]->(c:Claim) |
          {relation: type(r), rationale: r.rationale, claim: c{.id, .text},
           decisions: [(c)-[:INFORMS]->(d:Decision) | d{.id, .title, .status}]}] AS links
ORDER BY e.line_start
"""

# -------------------------------------------------------------------- graph
NODE = "MATCH (n {id: $id}) RETURN labels(n)[0] AS label, properties(n) AS props"

NODE_OUTGOING = """
MATCH (n {id: $id})-[r]->(m)
WHERE NOT m:StateEvent AND NOT m:ReviewEvent
RETURN type(r) AS type, properties(r) AS props, labels(m)[0] AS label, properties(m) AS node
"""

NODE_INCOMING = """
MATCH (n {id: $id})<-[r]-(m)
WHERE NOT m:StateEvent AND NOT m:ReviewEvent
RETURN type(r) AS type, properties(r) AS props, labels(m)[0] AS label, properties(m) AS node
"""

# The decision neighbourhood: lineage, impact and related decisions. Each
# statement returns edges as (src, type, dst) rows taken straight from Relate.
EDGE_ROW = ("labels(a)[0] AS a_label, properties(a) AS a, type(r) AS type, properties(r) AS props, "
            "labels(b)[0] AS b_label, properties(b) AS b")

NEIGHBOURHOOD = [
    f"MATCH (a:Claim)-[r:INFORMS]->(b:Decision {{id: $id}}) RETURN {EDGE_ROW}",
    f"MATCH (a:Evidence)-[r:SUPPORTS|CONTRADICTS|QUALIFIES]->(b:Claim)-[:INFORMS]->(:Decision {{id: $id}}) RETURN {EDGE_ROW}",
    f"MATCH (a:Evidence)-[r:FROM_SOURCE]->(b:Source) WHERE EXISTS {{ (a)-->(:Claim)-[:INFORMS]->(:Decision {{id: $id}}) }} RETURN {EDGE_ROW}",
    f"MATCH (a:Decision {{id: $id}})-[r:AFFECTS]->(b:Component) RETURN {EDGE_ROW}",
    f"MATCH (a:Issue)-[r:DEPENDS_ON]->(b:Decision {{id: $id}}) RETURN {EDGE_ROW}",
    f"MATCH (a:Issue)-[r:IN_COMPONENT]->(b:Component) WHERE EXISTS {{ (a)-[:DEPENDS_ON]->(:Decision {{id: $id}}) }} RETURN {EDGE_ROW}",
    f"MATCH (a:PullRequest)-[r:IMPLEMENTS]->(b:Issue)-[:DEPENDS_ON]->(:Decision {{id: $id}}) RETURN {EDGE_ROW}",
    f"MATCH (a:Decision)-[r:SUPERSEDES]->(b:Decision) WHERE a.id = $id OR b.id = $id RETURN {EDGE_ROW}",
]

# ---------------------------------------------------------------- integrity
# Read-only inputs for the graph integrity check (services/integrity.py).
INTEGRITY_SUPERSESSIONS = """
MATCH (a:Decision)-[s:SUPERSEDES]->(b:Decision)
RETURN a.id AS from_id, b.id AS to_id, a.status AS from_status, b.status AS to_status, properties(s) AS edge
ORDER BY a.id, b.id
"""

INTEGRITY_DECISIONS = """
MATCH (d:Decision)
RETURN d.id AS id, d.status AS status, d.created_at AS created_at, d.status_changed_at AS status_changed_at
ORDER BY d.id
"""

INTEGRITY_EVIDENCE = "MATCH (e:Evidence) RETURN e.id AS id, e.observed_at AS observed_at, e.recorded_at AS recorded_at ORDER BY e.id"

INTEGRITY_STATE_EVENTS = """
MATCH (d:Decision)-[:HAS_STATE_EVENT]->(e:StateEvent)
RETURN d.id AS decision_id, e.id AS id, e.effective_at AS effective_at, e.to_state AS to_state,
       e.actor_kind AS actor_kind, e.origin AS origin
ORDER BY e.id
"""

INTEGRITY_SOURCES = "MATCH (s:Source) RETURN s.id AS id, s.kind AS kind ORDER BY s.id"

INTEGRITY_MIGRATIONS = "MATCH (m:Migration) RETURN m.id AS id, m.skipped AS skipped ORDER BY m.id"

# ------------------------------------------------------------------- search
SEARCH = """
MATCH (n)
WHERE (n:Decision OR n:Claim OR n:Evidence OR n:Source OR n:Component OR n:Issue OR n:PullRequest)
  AND (toLower(n.id) CONTAINS $q
       OR toLower(coalesce(n.title, n.name, n.text, n.excerpt, '')) CONTAINS $q)
RETURN labels(n)[0] AS label, n.id AS id, coalesce(n.title, n.name, n.text, n.excerpt) AS title,
       n.status AS status
ORDER BY label, id
LIMIT 20
"""

COUNT_BY_LABEL = "MATCH (n) WHERE NOT n:Migration RETURN labels(n)[0] AS label, count(n) AS n ORDER BY label"
