import { ArrowRight, CircleCheck, GitCompareArrows, Link2Off, TriangleAlert } from 'lucide-react'
import { useState } from 'react'
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom'
import { useDecision, useReassessment, useReviews, type Challenge, type Claim, type Decision, type ReviewActionName, type ReviewItem } from '../api'
import { sourceHref, useInspector } from '../components/inspector-context'
import { ACTION_META, ReviewDialog, pendingFor, type PendingAction } from '../components/ReviewDialog'
import { EvidenceConcerns, FreshnessBadge, SupersededTag } from '../components/Maintenance'
import { IntegrityWarning, RejectedList } from '../components/Reassessment'
import {
  AckBadge, Button, Empty, EntityLink, ErrorState, Mono, RelationTag, ReviewStatus, SectionHeader, Skeleton, StatusBadge, WorkStatus, cx, fmtDate, fmtRelative,
} from '../components/ui'

const REASON: Record<string, { label: string; tone: string }> = {
  competing_proposal: { label: 'Competing proposal', tone: 'text-warn border-warn/40' },
  contradicting_evidence: { label: 'Unacknowledged evidence', tone: 'text-bad border-bad/40' },
  status_contested: { label: 'Marked contested', tone: 'text-contest border-contest/40' },
  status_under_review: { label: 'Under review', tone: 'text-warn border-warn/40' },
  orphaned_proposal: { label: 'Orphaned proposal', tone: 'text-bad border-bad/40' },
  review_overdue: { label: 'Review overdue', tone: 'text-bad border-bad/40' },
  review_due_today: { label: 'Review due today', tone: 'text-warn border-warn/40' },
  review_due_soon: { label: 'Review due soon', tone: 'text-warn border-warn/40' },
  evidence_freshness: { label: 'Evidence needs re-check', tone: 'text-warn border-warn/40' },
  proposal_evidence: { label: "Proposal's evidence needs re-check", tone: 'text-warn border-warn/40' },
  proposal_review_overdue: { label: "Proposal's review overdue", tone: 'text-bad border-bad/40' },
  proposal_review_due_today: { label: "Proposal's review due today", tone: 'text-warn border-warn/40' },
  proposal_review_due_soon: { label: "Proposal's review due soon", tone: 'text-warn border-warn/40' },
  proposal_contradiction: { label: 'Evidence contradicts the proposal', tone: 'text-bad border-bad/40' },
}

/** Open work built on a rejected proposal: not a queue item (nothing about a decision changes), but a
 *  reviewer working through the queue must see it. Kept apart from supersession reassessment. */
function RejectedWork() {
  const { data } = useReassessment()
  if (!data || (!data.rejected?.length && !data.integrity?.length)) return null
  return (
    <section aria-label="Open work depending on a rejected proposal" className="space-y-2 border-t border-line px-3 py-3">
      <IntegrityWarning data={data} />
      <RejectedList items={data.rejected ?? []} />
    </section>
  )
}

export const KIND: Record<ReviewItem['kind'], { label: string; question: (id: string) => string }> = {
  proposal_review: { label: 'Replacement proposed', question: (id) => `Should ${id} be replaced?` },
  reconsideration: { label: 'Existing decision · reconsideration', question: (id) => `Does ${id} still hold?` },
  orphaned_proposal: { label: 'Orphaned proposal', question: (id) => `What happens to ${id}?` },
}

/** "Replacement proposed · DEC-014 in force": the item is about the decision in force, not a proposal. */
export function kindLabel(item: Pick<ReviewItem, 'kind' | 'target_in_force' | 'decision'>) {
  return item.kind === 'proposal_review' && item.target_in_force ? `${KIND[item.kind].label} · ${item.decision.id} in force` : KIND[item.kind].label
}

/** The lead (most urgent) reason first and emphasised; it decides the item's place in the queue. */
function Reasons({ reasons, lead }: { reasons: string[]; lead?: string }) {
  const ordered = lead ? [lead, ...reasons.filter((r) => r !== lead)] : reasons
  return (
    <div className="flex flex-wrap gap-1.5">
      {ordered.map((r) => (
        <span key={r} title={r === lead ? 'Most urgent reason: decides the order of the queue' : undefined}
          className={cx('inline-flex items-center gap-1 rounded border px-1.5 py-px text-2xs', r === lead ? 'font-semibold bg-s3' : 'font-medium opacity-80', REASON[r]?.tone)}>
          {r === 'competing_proposal' ? <GitCompareArrows size={11} /> : r === 'orphaned_proposal' ? <Link2Off size={11} /> : <TriangleAlert size={11} />}{REASON[r]?.label ?? r}
        </span>
      ))}
    </div>
  )
}

function CompactClaims({ claims }: { claims: Claim[] }) {
  const { inspect } = useInspector()
  return (
    <ul className="space-y-2.5">
      {claims.map((c) => (
        <li key={c.id}>
          <div className="flex items-start gap-2">
            <EntityLink id={c.id} label="Claim" showTitle={false} className="mt-px shrink-0" />
            <span className="text-sm leading-snug text-fg">{c.text}</span>
          </div>
          <ul className="mt-1.5 space-y-1 pl-[22px]">
            {c.evidence.map((e) => (
              <li key={`${e.id}${e.relation}`}>
                <button onClick={() => inspect(e.id)} className="grid w-full grid-cols-[92px_1fr] gap-2 rounded px-1 py-0.5 text-left hover:bg-s3">
                  <RelationTag relation={e.relation} />
                  <span className="flex min-w-0 items-center gap-2 text-xs text-fg-3"><span className="truncate"><span className="font-mono text-fg-4">{e.id}</span> {e.excerpt}</span><FreshnessBadge freshness={e.freshness} /><SupersededTag supersession={e.supersession} /></span>
                </button>
              </li>
            ))}
            {c.evidence.length === 0 && <li className="text-2xs text-fg-4">No evidence linked.</li>}
          </ul>
        </li>
      ))}
    </ul>
  )
}

function DecisionColumn({ role, decision, claims }: { role: string; decision: Decision; claims: Claim[] }) {
  return (
    <div className="min-w-0 flex-1 p-5">
      <div className="text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">{role}</div>
      <div className="mt-2 flex items-center gap-2"><EntityLink id={decision.id} label="Decision" showTitle={false} /><StatusBadge status={decision.status} size="xs" /></div>
      <h3 className="mt-1 text-md font-medium leading-snug text-fg">{decision.title}</h3>
      <p className="mt-1.5 text-xs leading-relaxed text-fg-2">{decision.rationale}</p>
      <div className="mt-1.5 text-2xs text-fg-4">{decision.owner ? `Owner ${decision.owner}` : 'No owner'} · status since {fmtDate(decision.status_changed_at)}</div>
      <div className="mt-4"><CompactClaims claims={claims} /></div>
    </div>
  )
}

function ChallengeList({ challenges, decision, onAck }: { challenges: Challenge[]; decision: Decision; onAck: (p: PendingAction) => void }) {
  return (
    <ul className="space-y-2">
      {challenges.map((c) => (
        <li key={`${c.evidence.id}${c.relation}`} className={cx('rounded-md border bg-s2 p-3', c.relation === 'CONTRADICTS' && c.acknowledgement.state === 'unreviewed' ? 'border-bad/30' : 'border-line')}>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <RelationTag relation={c.relation} /><EntityLink id={c.claim.id} label="Claim" showTitle={false} />
            <span className="min-w-0 flex-1 truncate text-fg-3">{c.claim.text}</span>
            <AckBadge ack={c.acknowledgement} />
          </div>
          <p className="mt-1.5 text-sm leading-relaxed text-fg">“{c.evidence.excerpt}”</p>
          {c.rationale && <p className="mt-1 text-xs text-fg-3"><span className="text-fg-4">Why linked:</span> {c.rationale}</p>}
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs">
            <Link to={sourceHref(c.source.id, c.evidence.id, decision.id)} className="text-fg-2 hover:text-accent">{c.source.title} <span className="font-mono text-accent/80">{c.evidence.anchor}</span></Link>
            <span className="font-mono text-fg-4" title="When it happened">observed {fmtDate(c.evidence.observed_at)}</span>
            <span className="font-mono text-fg-4" title="When the team had it">recorded {fmtDate(c.evidence.recorded_at)}</span>
            <ReviewStatus value={c.evidence.review_status} />
            {c.acknowledgement.reviewed_by && <span className="text-fg-3">acknowledged by {c.acknowledgement.reviewed_by} · {fmtDate(c.acknowledgement.reviewed_at)}</span>}
            {c.acknowledgement.state === 'unreviewed' && (
              <Button size="sm" className="ml-auto" onClick={() => onAck({ action: 'acknowledge_evidence', decision,
                evidence: [{ id: c.evidence.id, relation: c.relation, claimId: c.claim.id, excerpt: c.evidence.excerpt }] })}>Acknowledge</Button>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}

function ActionGroup({ decisionId, label, onPick }: { decisionId: string; label: string; onPick: (p: PendingAction) => void }) {
  const { data } = useDecision(decisionId)
  if (!data || !data.available_actions.length) return null
  const variant = (a: ReviewActionName) => a === 'accept_proposal' ? 'ok' : a === 'reject_proposal' ? 'danger' : 'secondary'
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="text-xs text-fg-3">{label} <span className="font-mono text-fg-2">{decisionId}</span></span>
      {data.available_actions.map((a) => (
        <Button key={a} size="sm" variant={variant(a)} title={ACTION_META[a].means} onClick={() => onPick(pendingFor(data, a))}>{ACTION_META[a].label}</Button>
      ))}
    </div>
  )
}

function Comparison({ item, index, setIndex }: { item: ReviewItem; index: number; setIndex: (i: number) => void }) {
  const d = item.decision
  const proposal = item.proposals[index]
  return (
    <section aria-label="Comparison" className="space-y-2">
      {item.proposals.length > 1 && (
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-fg-3">{item.proposals.length} competing proposals:</span>
          {item.proposals.map((p, i) => (
            <button key={p.decision.id} onClick={() => setIndex(i)} aria-pressed={i === index}
              className={cx('rounded border px-2 py-0.5 font-mono', i === index ? 'border-accent text-accent' : 'border-line text-fg-3 hover:text-fg-2')}>{p.decision.id}</button>
          ))}
          <span className="text-2xs text-fg-4">Accepting one orphans the others.</span>
        </div>
      )}
      <div className="flex overflow-hidden rounded-lg border border-line bg-s1">
        <DecisionColumn role="Existing decision · in force" decision={d} claims={item.existing_claims} />
        <div className="flex w-[120px] shrink-0 flex-col items-center justify-center gap-2 border-x border-line bg-ink px-2 text-center">
          <span className="font-mono text-2xs text-warn">:SUPERSEDES</span>
          <ArrowRight size={16} className="rotate-180 text-warn" />
          <span className="rounded border border-dashed border-warn/50 px-1.5 py-0.5 font-mono text-2xs text-warn">state: {proposal.edge.state}</span>
          <span className="text-2xs text-fg-3">proposed {fmtDate(proposal.edge.proposed_at)}</span>
        </div>
        <DecisionColumn role="Proposal · not approved" decision={proposal.decision} claims={proposal.claims} />
      </div>
      <p className="text-xs text-fg-3"><span className="text-fg-4">Proposal rationale (on the edge):</span> {proposal.edge.rationale}</p>
      {proposal.evidence_concerns.some((c) => c.needs_review) && (
        <div className="pt-1">
          <div className="mb-1 text-2xs text-fg-4">Evidence behind the proposal <span className="font-mono">{proposal.decision.id}</span>: check it before accepting.</div>
          <EvidenceConcerns concerns={proposal.evidence_concerns} />
        </div>
      )}
    </section>
  )
}

function Workspace({ item }: { item: ReviewItem }) {
  const [pending, setPending] = useState<PendingAction | null>(null)
  const [index, setIndex] = useState(0)
  const d = item.decision
  const proposal = item.proposals[index]
  const orphan = item.kind === 'orphaned_proposal'
  return (
    <div className="flex min-w-0 flex-1 flex-col">
      <header className="border-b border-line px-8 pt-5 pb-4">
        <div className="flex flex-wrap items-center gap-3"><Mono>{item.id}</Mono><span className="text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">{kindLabel(item)}</span><Reasons reasons={item.reasons} lead={item.lead_reason} /><span className="ml-auto text-2xs text-fg-4">opened {fmtDate(item.opened_at)}</span></div>
        <h1 className="mt-2 text-lg font-semibold text-fg">{KIND[item.kind].question(d.id)}</h1>
        <p className="mt-0.5 max-w-4xl text-sm text-fg-3">{item.explanation} Nothing changes until a reviewer acts.</p>
      </header>
      <div className="min-h-0 flex-1 space-y-7 overflow-y-auto px-8 py-6">
        {orphan ? (
          <section aria-label="Orphaned proposal" className="space-y-3">
            {item.orphaned_targets?.map((t) => (
              <div key={t.decision.id} className="flex flex-wrap items-center gap-2 rounded-md border border-dashed border-bad/40 bg-bad/5 px-4 py-3 text-sm text-fg-2">
                <Link2Off size={15} className="text-bad" />
                <EntityLink id={d.id} label="Decision" showTitle={false} /> <span className="font-mono text-2xs text-warn">─SUPERSEDES {'{'}state: {t.edge.state}{'}'}→</span>
                <EntityLink id={t.decision.id} label="Decision" title={t.decision.title} /> <StatusBadge status={t.decision.status} size="xs" />
                {t.superseded_by.map((s) => <span key={s.decision.id} className="text-xs text-fg-3">superseded by <EntityLink id={s.decision.id} label="Decision" showTitle={false} /> on {fmtDate(s.decided_at)}</span>)}
              </div>
            ))}
            <div className="rounded-lg border border-line bg-s1"><DecisionColumn role="Orphaned proposal" decision={d} claims={item.existing_claims} /></div>
          </section>
        ) : proposal ? <Comparison item={item} index={index} setIndex={setIndex} /> : (
          <section aria-label="Decision under challenge" className="rounded-lg border border-line bg-s1">
            <DecisionColumn role="Existing decision under reconsideration" decision={d} claims={item.existing_claims} />
          </section>
        )}

        {proposal && (
          <section aria-labelledby="diff">
            <SectionHeader id="diff" title="What differs" />
            <div className="mt-1 overflow-hidden rounded-lg border border-line">
              <table className="w-full text-sm">
                <thead className="bg-s1 text-left text-2xs uppercase tracking-[0.08em] text-fg-4">
                  <tr><th className="w-40 px-4 py-2 font-medium">Concern</th><th className="px-4 py-2 font-medium">{d.id} claims</th><th className="px-4 py-2 font-medium">{proposal.decision.id} claims</th></tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {proposal.differences.map((row) => (
                    <tr key={row.subject} className="align-top">
                      <td className="px-4 py-2.5 text-xs font-medium text-fg-2">{row.subject}</td>
                      <td className="px-4 py-2.5 text-xs text-fg-2">{row.existing_claim ? <><EntityLink id={row.existing_claim.id} label="Claim" showTitle={false} className="mr-1.5" />{row.existing_claim.text}</> : <span className="text-fg-4">Not considered when {d.id} was accepted</span>}</td>
                      <td className="px-4 py-2.5 text-xs text-fg-2"><EntityLink id={row.proposal_claim.id} label="Claim" showTitle={false} className="mr-1.5" />{row.proposal_claim.text}</td>
                    </tr>
                  ))}
                  {item.existing_claims.filter((c) => !proposal.differences.some((x) => x.existing_claim?.id === c.id)).map((c) => (
                    <tr key={c.id} className="align-top">
                      <td className="px-4 py-2.5 text-xs font-medium text-fg-2">{c.subject}</td>
                      <td className="px-4 py-2.5 text-xs text-fg-2"><EntityLink id={c.id} label="Claim" showTitle={false} className="mr-1.5" />{c.text}</td>
                      <td className="px-4 py-2.5 text-xs text-fg-4">Not addressed by the proposal</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {item.stewardship && (item.stewardship.schedule === 'overdue' || item.stewardship.schedule === 'due_today' || item.stewardship.schedule === 'due_soon') && (
          <div className="rounded-md border border-line bg-s2 px-4 py-3 text-sm text-fg-2">
            Scheduled review: <span className="font-mono">{fmtDate(item.stewardship.next_review_at)}</span> ({item.stewardship.schedule === 'overdue' ? <span className="text-bad">overdue</span> : <span className="text-warn">{item.stewardship.schedule === 'due_today' ? 'due today' : 'due soon'}</span>}).
            {' '}Owner: <span className="text-fg">{item.stewardship.owner ?? 'none'}</span>. Last assessed {item.stewardship.last_assessed ? `${fmtDate(item.stewardship.last_assessed.effective_at)} by ${item.stewardship.last_assessed.actor}` : 'never'}.
            <div className="mt-0.5 text-xs text-fg-3">Reaffirming or contesting it counts as the review. Keeping it under review defers the decision and leaves the review open. Nothing changes automatically.</div>
          </div>
        )}
        {item.stewardship && <EvidenceConcerns concerns={item.stewardship.evidence_concerns} compact />}
        {item.proposals.filter((p) => ['overdue', 'due_today', 'due_soon'].includes(p.stewardship?.schedule ?? '') || p.open_contradictions?.length).map((p) => (
          <div key={`ps-${p.decision.id}`} className="rounded-md border border-dashed border-warn/45 px-4 py-2.5 text-xs text-fg-2">
            Proposal <Mono>{p.decision.id}</Mono>{['overdue', 'due_today', 'due_soon'].includes(p.stewardship?.schedule ?? '') && <>: its own scheduled review on <span className="font-mono">{fmtDate(p.stewardship?.next_review_at)}</span> is <span className={p.stewardship?.schedule === 'overdue' ? 'text-bad' : 'text-warn'}>{p.stewardship?.schedule?.replace('_', ' ')}</span></>}
            {p.open_contradictions?.length ? <>{'; '}unacknowledged contradicting evidence: <span className="font-mono text-bad">{p.open_contradictions.join(', ')}</span></> : null}. It is still a proposal, not in force.
          </div>
        ))}

        {!orphan && (
          <section aria-labelledby="challenges">
            <SectionHeader id="challenges" title={`Evidence recorded since ${d.id} was accepted`} count={item.challenges.length} />
            <p className="mb-2 text-2xs text-fg-4">Changing the decision status never acknowledges evidence. Acknowledge each item explicitly once you have read it.</p>
            <div className="mt-1">{item.challenges.length ? <ChallengeList challenges={item.challenges} decision={d} onAck={setPending} /> : <div className="text-xs text-fg-3">No contradicting or qualifying evidence.</div>}</div>
          </section>
        )}

        <section aria-labelledby="stake">
          <SectionHeader id="stake" title={orphan ? 'Work attached to this proposal' : 'Downstream work at stake'}>
            <Link to={`/impact/${d.id}`} className="text-xs text-fg-3 hover:text-accent">Full impact analysis →</Link>
          </SectionHeader>
          <div className="mt-1 grid grid-cols-3 gap-3">
            <div className="rounded-md border border-line bg-s1 p-3">
              <div className="mb-2 text-2xs text-fg-4">Components</div>
              <ul className="space-y-1">{item.impact.components.map((c) => <li key={c.id}><EntityLink id={c.id} label="Component" title={c.name} className="text-xs" /></li>)}</ul>
            </div>
            <div className="rounded-md border border-line bg-s1 p-3">
              <div className="mb-2 text-2xs text-fg-4">Open issues · {item.impact.open_issues.length} of {item.impact.issues_total}</div>
              <ul className="space-y-1">{item.impact.open_issues.map((i) => <li key={i.id} className="flex items-center justify-between gap-2"><EntityLink id={i.id} label="Issue" title={i.title} className="min-w-0 text-xs" /></li>)}</ul>
            </div>
            <div className="rounded-md border border-line bg-s1 p-3">
              <div className="mb-2 text-2xs text-fg-4">Open pull requests · {item.impact.open_pull_requests.length} of {item.impact.pull_requests_total}</div>
              <ul className="space-y-1">{item.impact.open_pull_requests.map((p) => <li key={p.id} className="flex items-center justify-between gap-2"><EntityLink id={p.id} label="PullRequest" title={p.title} className="min-w-0 text-xs" /><WorkStatus status={p.status} /></li>)}</ul>
              {!item.impact.open_pull_requests.length && <div className="text-xs text-fg-3">None open.</div>}
            </div>
          </div>
        </section>
      </div>
      <footer className="flex flex-wrap items-center gap-x-6 gap-y-2 border-t border-line bg-s1 px-8 py-3" aria-label="Review actions">
        {proposal && <ActionGroup decisionId={proposal.decision.id} label="Proposal" onPick={setPending} />}
        <ActionGroup decisionId={d.id} label={orphan ? 'Proposal' : 'Existing decision'} onPick={setPending} />
      </footer>
      {pending && <ReviewDialog pending={pending} onClose={() => setPending(null)} />}
    </div>
  )
}

export default function ReviewsPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const { data, isLoading, error } = useReviews()
  if (isLoading) return <Skeleton rows={4} />
  if (error) return <ErrorState error={error} />
  if (!data) return null
  if (!data.length) return (
    <div className="h-full overflow-y-auto">
      <Empty icon={CircleCheck} title="Review queue is clear">
        No accepted decision has unacknowledged contradicting evidence, no proposal is pending and none is orphaned. <Link className="text-accent" to="/history">See the history</Link> for past review actions.
      </Empty>
      <div className="mx-auto max-w-2xl"><RejectedWork /></div>
    </div>
  )
  const item = data.find((i) => i.decision.id === id || i.proposals.some((p) => p.decision.id === id))
  if (!item) return <Navigate to={`/reviews/${data[0].decision.id}${params.toString() ? `?${params}` : ''}`} replace />
  return (
    <div className="flex h-full">
      <aside className="flex w-[280px] shrink-0 flex-col border-r border-line bg-s1 2xl:w-[300px]" aria-label="Review queue">
        <div className="border-b border-line px-4 py-3">
          <div className="text-sm font-semibold text-fg">Review queue</div>
          <p className="mt-0.5 text-2xs text-fg-3">Derived from the graph: pending proposals, unacknowledged contradicting evidence, open reviews, orphaned proposals, due or overdue scheduled reviews, and supporting evidence that went stale or was superseded. Most urgent first: overdue reviews, then contradicting evidence, then reviews due today, then due soon, then evidence to re-check, then proposals, then decisions under review.</p>
        </div>
        <div className="flex-1 overflow-y-auto">
        <ul>
          {data.map((r) => {
            const active = r === item
            return (
              <li key={r.id}>
                <Link to={`/reviews/${r.decision.id}`} className={cx('relative block border-b border-line px-4 py-3', active ? 'bg-s3' : 'hover:bg-s2')} aria-current={active ? 'page' : undefined}>
                  {active && <span className="absolute inset-y-0 left-0 w-0.5 bg-accent" />}
                  <div className="flex items-center justify-between"><Mono className={active ? 'text-accent' : undefined}>{r.decision.id}</Mono><StatusBadge status={r.decision.status} size="xs" /></div>
                  <div className="mt-0.5 text-2xs font-semibold uppercase tracking-[0.06em] text-fg-4">{kindLabel(r)}</div>
                  <div className="mt-1 text-sm leading-snug text-fg-2">{r.decision.title}</div>
                  <div className="mt-2"><Reasons reasons={r.reasons} lead={r.lead_reason} /></div>
                  <div className="mt-1.5 text-2xs text-fg-4">opened {fmtRelative(r.opened_at)}</div>
                </Link>
              </li>
            )
          })}
        </ul>
        <RejectedWork />
        </div>
      </aside>
      <Workspace key={item.id} item={item} />
    </div>
  )
}
