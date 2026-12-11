import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

// ---------------------------------------------------------------- types
export type Status = 'proposed' | 'under_review' | 'accepted' | 'contested' | 'superseded' | 'rejected'
export type Relation = 'SUPPORTS' | 'CONTRADICTS' | 'QUALIFIES'
export type Label = 'Decision' | 'Claim' | 'Evidence' | 'Source' | 'Component' | 'Issue' | 'PullRequest'
export type ReviewActionName = 'accept_proposal' | 'reject_proposal' | 'keep_under_review' | 'mark_contested' | 'reaffirm'

export interface Decision {
  id: string; title: string; summary: string; rationale: string; owner?: string | null
  status: Status; status_changed_at?: string | null; created_at?: string | null; next_review_at?: string | null
}
export interface Ref { id: string; name?: string | null; title?: string | null; status?: Status }
export interface DecisionListItem extends Decision {
  components: Ref[]; claim_count: number; evidence_link_count: number; issue_count: number; needs_review: boolean
}
export interface StateEvent {
  id: string; seq: number; from_state?: Status | null; to_state: Status; effective_at?: string | null; recorded_at?: string | null
  actor: string; reason: string; origin: 'seed' | 'review'; action?: string
}
export interface SourceRef { id: string; title: string; kind: string; author?: string; published_at?: string }
export interface Evidence {
  /** observed_at: when it happened; recorded_at: when the team had it (used for "known as of"). */
  id: string; excerpt: string; observed_at?: string | null; recorded_at?: string | null; confidence: number; review_status: string
  anchor: string; section: string; line_start: number; line_end: number; char_start?: number; char_end?: number
}
/** Age-based freshness from the source kind's policy. Says nothing about whether the evidence is right. */
export interface Freshness {
  /** unknown: the observation date is missing, unreadable or in the future (shown, never treated as stale) */
  state: 'current' | 'due_soon' | 'stale' | 'no_policy' | 'unknown'; age_days: number | null; due_at: string | null
  review_after_days: number | null; warn_days?: number | null; source_kind: string | null; explanation: string
}
/** Explicitly recorded by a person: newer evidence replaces this one. Its links are kept. */
export interface EvidenceSupersession { superseded_at: string; superseded_by?: string; reason?: string; replacement_id?: string | null }
export interface Acknowledgement { reviewed_at: string; reviewed_by?: string; note?: string }
export interface EvidenceLink extends Evidence {
  relation: Relation; rationale?: string; acknowledgement?: Acknowledgement | null; source: SourceRef
  freshness?: Freshness; supersession?: EvidenceSupersession | null
}
export interface Claim { id: string; text: string; subject: string; evidence: EvidenceLink[] }
export interface Component { id: string; name: string; kind: string; owner: string; description: string }
export interface Issue { id: string; title: string; status: string; assignee: string; opened_at: string }
export interface PullRequest { id: string; title: string; status: string; author: string; opened_at: string }

export type PathStep = { id: string; label: Label; title: string } | { rel: string; dir: 'in' | 'out' }

export interface Impact {
  decision: Decision
  components: (Component & { path: PathStep[]; issue_ids: string[] })[]
  issues: (Issue & { component: Ref | null; component_affected: boolean; open: boolean; pull_request_ids: string[]; path: PathStep[] })[]
  pull_requests: (PullRequest & { issue: Ref; open: boolean; path: PathStep[] })[]
  adjacent: (Issue & { component: Ref; via_decision: Ref; path: PathStep[] })[]
  summary: { components: number; issues_open: number; issues_closed: number; pull_requests_open: number; pull_requests_done: number }
}

export interface Supersession {
  direction: 'supersedes' | 'superseded_by'; decision: Ref
  edge: { state: string; proposed_at: string; decided_at?: string; decided_by?: string; decision_reason?: string; rationale: string }
}
export interface ReviewEvent {
  id: string; seq: number; kind: 'supersession' | 'acknowledgement' | 'metadata_change' | 'evidence_supersession' | 'evidence_supersession_retracted';
  field?: string; previous_value?: string | null; new_value?: string | null; replacement_id?: string | null; from_state?: string | null; to_state: string
  effective_at: string; recorded_at: string; actor: string; reason: string; origin: string; action: string
  edge_from?: string; edge_to?: string; evidence_id?: string; claim_id?: string; relation?: Relation
  retracted_superseded_at?: string; retracted_reason?: string; retracted_actor?: string
}
export type AckState = 'unreviewed' | 'acknowledged' | 'unresolved' | 'resolved'

export interface Challenge {
  relation: Relation; rationale?: string; claim: { id: string; text: string }
  evidence: Evidence; source: SourceRef; unreviewed: boolean
  acknowledgement: { state: AckState; outcome?: { id: string; action?: string; to_state: Status; effective_at: string } } & Partial<Acknowledgement>
}
export interface EvidenceConcern {
  evidence_id: string; claim_id: string; source: SourceRef; kind: 'stale' | 'due_soon' | 'superseded' | 'unverified' | 'unknown_age'
  since: string | null; needs_review: boolean; explanation: string
  /** superseded evidence that is also past its freshness interval: both labels are shown */
  also_stale?: boolean
  policy?: { source_kind: string; review_after_days: number; warn_days: number }
}
export interface Stewardship {
  owner: string | null
  /** actor on the decision's creation event; null when that is not reliably known */
  created_by: string | null
  last_assessed: { id: string; effective_at: string; actor: string; to_state: Status; action?: string } | null
  next_review_at: string | null
  schedule: 'scheduled' | 'due_soon' | 'due_today' | 'overdue' | 'done' | null
  evidence_concerns: EvidenceConcern[]
}
export interface LineageDecision {
  id: string; title: string; status: Status; owner?: string | null; created_at: string; status_changed_at: string
  components: { id: string; name: string }[]; evidence: { id: string; relation: Relation }[]; open_issues: string[]
  replaces: string[]; replaced_by: string[]; on_line: boolean
}
/** Who approved a supersession and where that comes from; name is null when it is not known. */
export interface Approver { name: string | null; basis: 'edge' | 'review_event' | 'state_event' | 'unknown'; event_id: string | null }
export interface LineageTransition {
  from: string; to: string; state: string; rationale?: string; proposed_at?: string
  decided_at?: string | null; decided_by?: string | null; decision_reason?: string | null; approved_by?: Approver
  /** pending only: the target is already superseded or rejected, so this proposal cannot be accepted as written */
  orphaned?: boolean
}
export interface IntegrityProblem { kind: string; decisions: string[]; explanation: string }
export interface Lineage { decisions: LineageDecision[]; transitions: LineageTransition[]; pending: LineageTransition[]; rejected: LineageTransition[]; integrity: IntegrityProblem[] }
export interface IntegrityReport {
  ok: boolean; checked_at: string; errors: number; warnings: number; summary: Record<string, number>
  problems: { kind: string; severity: 'error' | 'warning'; entities: string[]; explanation: string }[]
}

export interface ReviewItem {
  id: string
  kind: 'proposal_review' | 'reconsideration' | 'orphaned_proposal'
  decision: Decision & { components: Ref[] }
  reasons: string[]
  /** the most urgent reason, which decides the item's place in the queue */
  lead_reason: string
  priority: number
  /** proposal_review only: the decision the proposals would replace is accepted and still in force */
  target_in_force?: boolean
  explanation: string
  orphaned_targets?: { decision: Ref; edge: Supersession['edge']; superseded_by: { decision: Ref; decided_at?: string }[]; explanation: string }[]
  opened_at: string
  existing_claims: Claim[]
  proposals: {
    decision: Decision
    edge: Supersession['edge']
    claims: Claim[]
    differences: { subject: string; existing_claim: { id: string; text: string } | null; proposal_claim: { id: string; text: string } }[]
    evidence_concerns: EvidenceConcern[]
    /** the proposal's own review schedule and unacknowledged contradicting evidence */
    stewardship?: Stewardship | null
    open_contradictions?: string[]
  }[]
  challenges: Challenge[]
  stewardship?: Stewardship
  impact: { components: Component[]; open_issues: Issue[]; issues_total: number; open_pull_requests: PullRequest[]; pull_requests_total: number }
}

export interface DecisionDetail {
  decision: Decision
  components: Component[]
  claims: Claim[]
  stewardship: Stewardship
  lineage: Lineage
  supersessions: { outgoing: Supersession[]; incoming: Supersession[]; in_force: { head: Ref; chain: string[] } | null }
  history: StateEvent[]
  impact: Impact
  review: ReviewItem | null
  review_role: 'proposal' | 'existing' | 'closed'
  review_events: ReviewEvent[]
  available_actions: ReviewActionName[]
  unavailable_actions: Partial<Record<ReviewActionName, string>>
}

export interface ReassessmentItem {
  id: string
  issue: Issue
  old_decision: Ref & { status_changed_at?: string }
  successor: Ref
  chain: Ref[]
  hops: { state: string; decided_at?: string; decided_by?: string }[]
  depth: number
  component: Ref | null
  old_affects_component: boolean
  successor_affects_component: boolean
  pull_requests: (Ref & { status: string; open: boolean })[]
  path: PathStep[]
  explanation: string
}
/** Open work that depends on a proposal that was rejected (it never replaced anything). */
export interface RejectedDependency {
  id: string
  kind: 'rejected_proposal'
  issue: Issue
  decision: Ref & { status_changed_at?: string }
  targets: Ref[]
  component: Ref | null
  pull_requests: (Ref & { status: string; open: boolean })[]
  path: PathStep[]
  explanation: string
}
export interface Reassessment {
  items: ReassessmentItem[]
  rejected: RejectedDependency[]
  /** graph integrity errors that can hide work from this list (cycles, double supersession...) */
  integrity: { kind: string; severity: string; entities: string[]; explanation: string }[]
  historical: ReassessmentItem[]
  summary: { issues: number; pull_requests_open: number; superseded_decisions: number; historical: number; rejected: number }
}

export interface GraphNode {
  id: string; label: Label; title: string; status?: Status | null; review_status?: string | null; props: Record<string, unknown>
  freshness?: Freshness | null; supersession?: EvidenceSupersession | null
}
export interface GraphEdge { id: string; source: string; target: string; type: string; props: Record<string, unknown> }
export interface Neighbourhood { root: string; nodes: GraphNode[]; edges: GraphEdge[] }
export interface NodeDetail {
  node: GraphNode
  relationships: { type: string; direction: 'in' | 'out'; props: Record<string, unknown>; other: { id: string; label: Label; title: string; status?: Status | null } }[]
  nodes: GraphNode[]; edges: GraphEdge[]
}

export interface Activity {
  kind: 'state_event' | 'evidence'; at: string; decision: { id: string; title: string }
  event?: StateEvent; evidence?: Evidence; relation?: Relation; claim?: { id: string; text: string }; source?: SourceRef
}
export interface Overview {
  project: { id: string; name: string; description: string }
  metrics: { accepted: number; awaiting_review: number; contested: number; open_reviews: number; superseded: number; total: number; state_events: number }
  counts: Record<string, number>
  activity: Activity[]
  reviews: { id: string; kind: ReviewItem['kind']; decision: Ref; reasons: string[]; lead_reason?: string; target_in_force?: boolean; opened_at: string; proposals: Ref[]; challenge_count: number; open_issue_count: number }[]
  components: (Ref & { decisions: Ref[]; open_issues: number; open_pull_requests: number; needs_review: boolean; last_change: string | null })[]
}

export interface SourceListItem {
  id: string; kind: string; title: string; author: string; published_at: string; path: string; content_hash: string
  line_count: number; evidence_count: number; decision_ids: string[]
  freshness: { stale: number; due_soon: number; unknown: number; superseded: number }
}
export interface SourceEvidence extends Evidence {
  freshness?: Freshness; supersession?: EvidenceSupersession | null
  links: { relation: Relation; rationale: string; claim: { id: string; text: string }; decisions: Ref[] }[]
}
export interface SourceDetail { source: SourceListItem; lines: string[]; integrity: 'verified' | 'modified' | 'missing'; evidence: SourceEvidence[] }

export interface Timeline {
  as_of: string | null
  decisions: { decision_id: string; title: string; state: Status | null; since: string | null; current_status: Status; event_count: number; contradictions_known: number; challenges_known: string[] }[]
  events: (StateEvent & { decision_id: string; decision_title: string; after_as_of: boolean })[]
  review_events: (ReviewEvent & { decision_ids: string[]; after_as_of: boolean })[]
}
export interface SearchHit { label: Label; id: string; title: string; status?: Status | null }

// ---------------------------------------------------------------- fetch
export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) { super(message); this.status = status }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, { headers: { 'Content-Type': 'application/json' }, ...init })
  } catch {
    throw new ApiError(0, 'Cannot reach the DecisionTrace API. Is the backend running on port 8000?')
  }
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = await res.json()
      detail = typeof body.detail === 'string' ? body.detail : (body.detail?.[0]?.msg ?? detail)
    } catch { /* keep statusText */ }
    throw new ApiError(res.status, detail)
  }
  return res.json() as Promise<T>
}

const qs = (params: Record<string, string | boolean | undefined | null>) => {
  const p = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== '') p.set(k, String(v)) })
  const s = p.toString()
  return s ? `?${s}` : ''
}

// ---------------------------------------------------------------- hooks
export const useOverview = () => useQuery({ queryKey: ['overview'], queryFn: () => request<Overview>('/overview') })
export const useDecisions = (filters: { q?: string; status?: string; component?: string; needs_review?: boolean } = {}) =>
  useQuery({ queryKey: ['decisions', filters], queryFn: () => request<DecisionListItem[]>(`/decisions${qs(filters)}`) })
export const useDecision = (id?: string) =>
  useQuery({ queryKey: ['decision', id], queryFn: () => request<DecisionDetail>(`/decisions/${id}`), enabled: !!id })
export const useImpact = (id?: string) =>
  useQuery({ queryKey: ['impact', id], queryFn: () => request<Impact>(`/decisions/${id}/impact`), enabled: !!id })
export const useNeighbourhood = (id?: string) =>
  useQuery({ queryKey: ['graph', id], queryFn: () => request<Neighbourhood>(`/decisions/${id}/graph`), enabled: !!id })
export const useNode = (id?: string | null) =>
  useQuery({ queryKey: ['node', id], queryFn: () => request<NodeDetail>(`/nodes/${id}`), enabled: !!id })
export const fetchNode = (id: string) => request<NodeDetail>(`/nodes/${id}`)
export const useReviews = () => useQuery({ queryKey: ['reviews'], queryFn: () => request<ReviewItem[]>('/reviews') })
export const useSources = () => useQuery({ queryKey: ['sources'], queryFn: () => request<SourceListItem[]>('/sources') })
export const useSource = (id?: string) =>
  useQuery({ queryKey: ['source', id], queryFn: () => request<SourceDetail>(`/sources/${id}`), enabled: !!id })
export const useTimeline = (asOf?: string) =>
  useQuery({ queryKey: ['history', asOf ?? null], queryFn: () => request<Timeline>(`/history${qs({ as_of: asOf })}`), placeholderData: (prev) => prev })
export const useReassessment = (decisionId?: string) =>
  useQuery({ queryKey: ['reassessment', decisionId ?? null], queryFn: () => request<Reassessment>(`/reassessment${qs({ decision_id: decisionId })}`) })
export const useIntegrity = () => useQuery({ queryKey: ['integrity'], queryFn: () => request<IntegrityReport>('/integrity') })
export const useSearch = (q: string) =>
  useQuery({ queryKey: ['search', q], queryFn: () => request<SearchHit[]>(`/search${qs({ q })}`), enabled: q.trim().length > 0, placeholderData: (prev) => prev })

export type ReviewResult = { decision: Decision; events: StateEvent[]; review_events: ReviewEvent[] }

export function useReviewAction() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { decisionId: string; action: ReviewActionName | 'acknowledge_evidence'; actor: string; reason: string; evidenceIds?: string[] }) =>
      v.action === 'acknowledge_evidence'
        ? request<ReviewResult>(`/decisions/${v.decisionId}/evidence/${v.evidenceIds![0]}/acknowledge`, {
          method: 'POST', body: JSON.stringify({ actor: v.actor, reason: v.reason }),
        })
        : request<ReviewResult>(`/decisions/${v.decisionId}/review`, {
          method: 'POST', body: JSON.stringify({ action: v.action, actor: v.actor, reason: v.reason, acknowledge_evidence: v.evidenceIds ?? [] }),
        }),
    onSuccess: () => qc.invalidateQueries(),
  })
}

export interface ReplacementCandidate {
  id: string; excerpt?: string; observed_at?: string | null; source: SourceRef; same_source: boolean; shared_claims: string[]
}
export const useReplacementCandidates = (evidenceId: string) =>
  useQuery({ queryKey: ['replacement-candidates', evidenceId], queryFn: () => request<ReplacementCandidate[]>(`/evidence/${evidenceId}/replacement-candidates`) })

export function useRetractSupersession() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { evidenceId: string; actor: string; reason: string }) =>
      request<{ evidence: Record<string, unknown>; review_events: ReviewEvent[] }>(`/evidence/${v.evidenceId}/retract-supersession`, {
        method: 'POST', body: JSON.stringify({ actor: v.actor, reason: v.reason }),
      }),
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useStewardship() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { decisionId: string; actor: string; reason?: string; owner?: string; next_review_at?: string | null }) => {
      const { decisionId, ...body } = v
      return request<ReviewResult>(`/decisions/${decisionId}/stewardship`, { method: 'POST', body: JSON.stringify(body) })
    },
    onSuccess: () => qc.invalidateQueries(),
  })
}

export function useSupersedeEvidence() {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { evidenceId: string; actor: string; reason: string; replacement_id?: string }) =>
      request<{ evidence: Record<string, unknown>; review_events: ReviewEvent[] }>(`/evidence/${v.evidenceId}/supersede`, {
        method: 'POST', body: JSON.stringify({ actor: v.actor, reason: v.reason, replacement_id: v.replacement_id || undefined }),
      }),
    onSuccess: () => qc.invalidateQueries(),
  })
}
