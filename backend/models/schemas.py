"""Request/response models. Entity property bags stay as dicts: they are the
exact properties stored in Relate and are rendered as-is by the inspector."""
from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

DecisionStatus = Literal["proposed", "under_review", "accepted", "contested", "superseded", "rejected"]
ReviewAction = Literal["accept_proposal", "reject_proposal", "keep_under_review", "mark_contested", "reaffirm"]


class Open(BaseModel):
    # a malformed stored value (e.g. a number where a date belongs) is shown as text, not a 500
    model_config = ConfigDict(extra="allow", coerce_numbers_to_str=True)


# ----------------------------------------------------------------- entities
class Ref(Open):
    id: str
    name: Optional[str] = None
    title: Optional[str] = None


class Decision(Open):
    id: str
    title: str
    summary: str
    rationale: str
    owner: Optional[str] = None  # stores from older versions may have none
    status: DecisionStatus
    status_changed_at: Optional[str] = None  # missing in malformed data: shown as unknown, reported by /api/integrity
    created_at: Optional[str] = None


class DecisionListItem(Decision):
    components: list[Ref]
    claim_count: int
    evidence_link_count: int
    issue_count: int
    needs_review: bool


class StateEvent(Open):
    id: str
    seq: int
    from_state: Optional[str] = None
    to_state: str
    effective_at: Optional[str] = None
    recorded_at: Optional[str] = None
    actor: str
    reason: str
    origin: str


class EvidenceLink(Open):
    id: str
    excerpt: str
    observed_at: Optional[str] = None  # when the event or measurement happened; may be missing in legacy data
    recorded_at: Optional[str] = None  # when the team had it (source published / evidence recorded)
    confidence: float
    review_status: str
    anchor: str
    line_start: int
    line_end: int
    relation: Literal["SUPPORTS", "CONTRADICTS", "QUALIFIES"]
    rationale: Optional[str] = None
    acknowledgement: Optional[dict[str, Any]] = None
    source: dict[str, Any]


class ClaimWithEvidence(Open):
    id: str
    text: str
    subject: str
    evidence: list[EvidenceLink]


class DecisionDetail(BaseModel):
    decision: Decision
    components: list[dict[str, Any]]
    claims: list[ClaimWithEvidence]
    stewardship: dict[str, Any]
    lineage: dict[str, Any]
    supersessions: dict[str, Any]
    history: list[StateEvent]
    impact: dict[str, Any]
    review: Optional[dict[str, Any]]
    review_role: Literal["proposal", "existing", "closed"]
    review_events: list[dict[str, Any]]
    available_actions: list[ReviewAction]
    unavailable_actions: dict[str, str]


class Impact(BaseModel):
    decision: Decision
    components: list[dict[str, Any]]
    issues: list[dict[str, Any]]
    pull_requests: list[dict[str, Any]]
    adjacent: list[dict[str, Any]]
    summary: dict[str, int]


class GraphNode(BaseModel):
    id: str
    label: str
    title: str
    status: Optional[str] = None
    review_status: Optional[str] = None
    props: dict[str, Any]
    freshness: Optional[dict[str, Any]] = None  # Evidence only
    supersession: Optional[dict[str, Any]] = None  # Evidence only


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    type: str
    props: dict[str, Any]


class Neighbourhood(BaseModel):
    root: str
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class NodeDetail(BaseModel):
    node: GraphNode
    relationships: list[dict[str, Any]]
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class SourceDetail(BaseModel):
    source: dict[str, Any]
    lines: list[str]
    integrity: Literal["verified", "modified", "missing"]
    evidence: list[dict[str, Any]]


class Timeline(BaseModel):
    as_of: Optional[str]
    decisions: list[dict[str, Any]]
    events: list[dict[str, Any]]
    review_events: list[dict[str, Any]]


class DecisionStateAsOf(BaseModel):
    decision_id: str
    as_of: str
    state: Optional[str]
    since: Optional[str]
    event: Optional[dict[str, Any]]
    events_considered: int
    evidence_known: list[dict[str, Any]]


class SearchHit(BaseModel):
    label: str
    id: str
    title: Optional[str]
    status: Optional[str] = None


# ------------------------------------------------------------------ requests
# Whitespace is stripped before the length checks, so "     " is rejected.
Actor = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=1000)]


class ReviewActionRequest(BaseModel):
    action: ReviewAction
    actor: Actor
    reason: Reason
    acknowledge_evidence: list[Annotated[str, StringConstraints(max_length=40)]] = Field(default_factory=list, max_length=50)


class AcknowledgeRequest(BaseModel):
    actor: Actor
    reason: Reason


OptionalReason = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class StewardshipRequest(BaseModel):
    """Only the fields sent are changed; send next_review_at: null to clear the schedule."""
    actor: Actor
    reason: Optional[OptionalReason] = None
    owner: Optional[Actor] = None
    next_review_at: Optional[date] = None


class SupersedeEvidenceRequest(BaseModel):
    actor: Actor
    reason: Reason
    replacement_id: Optional[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]] = None


class RetractSupersessionRequest(BaseModel):
    actor: Actor
    reason: Reason


class ResolveSupersessionRequest(BaseModel):
    """A person's decision on a supersession approved by a system: confirm it as their own approval,
    or revoke it (the edge becomes rejected and the replaced decision gets its status back)."""
    resolution: Literal["confirm", "revoke"]
    actor: Actor
    reason: Reason


class ReviewActionResult(BaseModel):
    decision: Decision
    events: list[StateEvent]
    review_events: list[dict[str, Any]] = []
