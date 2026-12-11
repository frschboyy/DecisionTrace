import { ArrowRight, GitCompareArrows, Inbox, Network, Radar, Search, TriangleAlert, X } from 'lucide-react'
import { useIntegrity, useReassessment, type IntegrityReport, type ReviewEvent, type StateEvent } from '../api'
import { useMemo, useState } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useDecision, useDecisions, useOverview, type Claim, type DecisionDetail, type Relation } from '../api'
import { sourceHref, useInspector } from '../components/inspector-context'
import { ACTION_META, ReviewDialog, pendingFor, type PendingAction } from '../components/ReviewDialog'
import {
  ActorName, EvidenceConcerns, FreshnessBadge, LineageView, StewardshipDialog, StewardshipFields, SupersededTag, reviewEventSummary,
} from '../components/Maintenance'
import {
  AckBadge, Button, Confidence, EntityLink, Empty, ErrorState, Mono, RelationTag, ReviewStatus, SectionHeader, Skeleton, STATUS, StatusBadge,
  WorkStatus, statusHint, cx, fmtDate, fmtDateTime,
} from '../components/ui'

const STATUS_FILTERS = [
  { value: '', label: 'All' },
  { value: 'accepted', label: 'Accepted' },
  { value: 'proposed,under_review', label: 'Awaiting' },
  { value: 'contested', label: 'Contested' },
  { value: 'superseded,rejected', label: 'Historical' },
]

// ------------------------------------------------------------------ list
function DecisionList({ selected }: { selected?: string }) {
  const [params, setParams] = useSearchParams()
  const status = params.get('status') ?? ''
  const component = params.get('component') ?? ''
  const review = params.get('review') === '1'
  const [q, setQ] = useState('')
  const { data, isLoading, error } = useDecisions({ q: q || undefined, status: status || undefined, component: component || undefined, needs_review: review || undefined })
  const { data: overview } = useOverview()
  const set = (k: string, v: string) => { const p = new URLSearchParams(params); if (v) p.set(k, v); else p.delete(k); setParams(p, { replace: true }) }

  return (
    <aside className="flex w-[264px] shrink-0 flex-col border-r border-line bg-s1 2xl:w-[340px]" aria-label="Decision list">
      <div className="space-y-2.5 border-b border-line p-3">
        <div className="flex h-8 items-center gap-2 rounded-md border border-line bg-ink px-2 focus-within:border-accent">
          <Search size={13} className="text-fg-4" />
          <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter by ID, title or summary" aria-label="Filter decisions"
            className="flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-4" />
          {q && <button onClick={() => setQ('')} aria-label="Clear filter"><X size={13} className="text-fg-3" /></button>}
        </div>
        <div className="flex flex-wrap gap-1" role="group" aria-label="Status filter">
          {STATUS_FILTERS.map((f) => (
            <button key={f.label} onClick={() => set('status', f.value)} aria-pressed={status === f.value}
              className={cx('h-6 rounded px-2 text-xs transition-colors', status === f.value ? 'bg-s4 text-fg' : 'text-fg-3 hover:bg-s2 hover:text-fg-2')}>
              {f.label}
            </button>
          ))}
        </div>
        <div className="flex gap-2">
          <select value={component} onChange={(e) => set('component', e.target.value)} aria-label="Component filter"
            className="h-7 min-w-0 flex-1 rounded-md border border-line bg-ink px-1.5 text-xs text-fg-2 outline-none focus:border-accent">
            <option value="">All components</option>
            {overview?.components.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button onClick={() => set('review', review ? '' : '1')} aria-pressed={review}
            className={cx('inline-flex h-7 items-center gap-1 rounded-md border px-2 text-xs', review ? 'border-warn/50 text-warn' : 'border-line text-fg-3 hover:text-fg-2')}>
            <Inbox size={12} /> Needs review
          </button>
        </div>
      </div>
      <div className="flex-1 overflow-y-auto">
        {isLoading && <Skeleton rows={5} />}
        {error && <ErrorState error={error} className="m-3" />}
        {data && data.length === 0 && <Empty title="No matching decisions">Clear a filter or search term to see more of the decision record.</Empty>}
        <ul>
          {data?.map((d) => {
            const active = d.id === selected
            return (
              <li key={d.id}>
                <Link to={`/decisions/${d.id}${params.toString() ? `?${params}` : ''}`} aria-current={active ? 'page' : undefined}
                  className={cx('relative block border-b border-line px-4 py-3 transition-colors', active ? 'bg-s3' : 'hover:bg-s2')}>
                  {active && <span className="absolute inset-y-0 left-0 w-0.5 bg-accent" />}
                  <div className="flex items-center justify-between gap-2">
                    <Mono className={active ? 'text-accent' : undefined}>{d.id}</Mono>
                    <StatusBadge status={d.status} size="xs" />
                  </div>
                  <div className={cx('mt-1 text-sm leading-snug', active ? 'text-fg' : 'text-fg-2')}>{d.title}</div>
                  <div className="mt-1.5 flex items-center gap-2 text-2xs text-fg-3">
                    <span className="truncate">{d.components.map((c) => c.name).join(' · ')}</span>
                    <span className="ml-auto shrink-0 font-mono">{fmtDate(d.status_changed_at)}</span>
                  </div>
                  {d.needs_review && (
                    <div className="mt-1.5 inline-flex items-center gap-1 font-mono text-2xs text-warn"><TriangleAlert size={10} /> review required</div>
                  )}
                </Link>
              </li>
            )
          })}
        </ul>
      </div>
      <div className="border-t border-line px-4 py-2 font-mono text-2xs text-fg-4">{data ? `${data.length} decision${data.length === 1 ? '' : 's'}` : ''}</div>
    </aside>
  )
}

// ------------------------------------------------------------------ detail parts
type IntegrityProblems = IntegrityReport['problems']

/** Integrity errors that involve this decision: while they stand, the app must not give a confident answer. */
function IntegrityBanner({ problems }: { problems: IntegrityProblems }) {
  if (!problems.length) return null
  return (
    <div role="alert" className="flex gap-2 rounded-md border border-bad/40 bg-bad/5 px-4 py-2.5 text-xs text-fg-2">
      <TriangleAlert size={14} className="mt-0.5 shrink-0 text-bad" />
      <div><span className="font-semibold text-bad">Integrity problem.</span> The recorded supersessions involving this decision are inconsistent, so which decision is in force cannot be stated reliably until the data is corrected.
        <ul className="mt-1 list-disc pl-4">{problems.map((p) => <li key={p.kind + p.entities.join()}>{p.explanation}</li>)}</ul>
      </div>
    </div>
  )
}

function SupersessionBanner({ detail, problems }: { detail: DecisionDetail; problems: IntegrityProblems }) {
  const { data: reassessment } = useReassessment(detail.decision.status === 'superseded' ? detail.decision.id : '__none__')
  const reassess = detail.decision.status === 'superseded' ? reassessment?.items : undefined
  const { incoming, outgoing } = detail.supersessions
  const banners = []
  for (const s of incoming) {
    if (s.edge.state === 'proposed') banners.push(
      <div key={`in-${s.decision.id}`} className="flex flex-wrap items-start gap-3 rounded-md border border-dashed border-warn/45 bg-warn/5 px-4 py-3">
        <GitCompareArrows size={16} className="mt-0.5 shrink-0 text-warn" />
        <div className="min-w-[260px] flex-1 text-sm">
          <div className="text-fg"><EntityLink id={s.decision.id} label="Decision" title={s.decision.title} /> proposes to supersede this decision.</div>
          <div className="mt-0.5 text-xs text-fg-2">The proposal has <strong className="text-warn">not been approved</strong>. This decision remains <strong className="text-ok">in force</strong>{detail.decision.status !== 'accepted' && <> (currently <span style={{ color: STATUS[detail.decision.status].color }}>{STATUS[detail.decision.status].label.toLowerCase()}</span>)</>} until a reviewer accepts the replacement.</div>
        </div>
        <Link to={`/reviews/${detail.decision.id}`} className="ml-auto shrink-0"><Button size="sm">Compare <ArrowRight size={12} /></Button></Link>
      </div>)
    else if (s.edge.state === 'approved') banners.push(
      problems.length ? (
        <div key={`in-${s.decision.id}`} className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-bad/40 bg-s2 px-4 py-3 text-sm text-fg-2">
          <StatusBadge status="superseded" /> Recorded as superseded by <EntityLink id={s.decision.id} label="Decision" title={s.decision.title} />
          <span className="text-xs text-bad">(integrity problem: {problems.map((p) => p.kind.replaceAll('_', ' ')).join(', ')})</span>
        </div>
      ) :
      <div key={`in-${s.decision.id}`} className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-line bg-s2 px-4 py-3 text-sm text-fg-2">
        <StatusBadge status="superseded" /> Superseded by <EntityLink id={s.decision.id} label="Decision" title={s.decision.title} /> on <Mono>{fmtDate(s.edge.decided_at)}</Mono>
        {(() => {
          const a = detail.lineage.transitions.find((t) => t.from === s.decision.id && t.to === detail.decision.id)?.approved_by
          return <span className="text-xs text-fg-3">· approved by {a?.name ?? <span className="italic" title="No record names who approved this supersession">Unknown</span>}</span>
        })()}
        {detail.supersessions.in_force && detail.supersessions.in_force.head.id !== s.decision.id && (
          <span className="w-full text-xs text-fg-3">Now in force: <EntityLink id={detail.supersessions.in_force.head.id} label="Decision" title={detail.supersessions.in_force.head.title} /> <span className="font-mono text-fg-4">({[...detail.supersessions.in_force.chain].reverse().join(' → ')})</span></span>
        )}
      </div>)
    else if (s.edge.state === 'rejected') banners.push(
      <div key={`in-${s.decision.id}`} className="rounded-md border border-line bg-s2 px-4 py-3 text-sm text-fg-2">
        Proposal <EntityLink id={s.decision.id} label="Decision" showTitle={false} /> to supersede this decision was rejected on <Mono>{fmtDate(s.edge.decided_at)}</Mono>.
      </div>)
  }
  for (const s of outgoing) {
    if (s.edge.state === 'proposed') banners.push(
      <div key={`out-${s.decision.id}`} className="flex items-start gap-3 rounded-md border border-dashed border-warn/45 bg-warn/5 px-4 py-3">
        <GitCompareArrows size={16} className="mt-0.5 shrink-0 text-warn" />
        <div className="text-sm">
          <div className="text-fg">This is a <strong className="text-warn">proposal</strong> to supersede <EntityLink id={s.decision.id} label="Decision" title={s.decision.title} />.</div>
          <div className="mt-0.5 text-xs text-fg-2">Proposed {fmtDate(s.edge.proposed_at)}. It does not replace {s.decision.id} until a reviewer accepts it — {s.decision.id} is still <StatusBadge status={s.decision.status} size="xs" />.</div>
          {(s.decision.status === 'superseded' || s.decision.status === 'rejected') && <div className="mt-1 text-xs text-bad">{s.decision.id} is already {s.decision.status}, so this proposal is orphaned: it cannot be accepted as written. <Link to={`/reviews/${detail.decision.id}`} className="underline">Resolve it in the review queue</Link>.</div>}
        </div>
      </div>)
    else if (s.edge.state === 'approved') banners.push(
      <div key={`out-${s.decision.id}`} className="flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border border-line bg-s2 px-4 py-3 text-sm text-fg-2">
        Supersedes <EntityLink id={s.decision.id} label="Decision" title={s.decision.title} /> since <Mono>{fmtDate(s.edge.decided_at)}</Mono>
      </div>)
  }
  const contradicting = detail.review?.challenges.filter((c) => c.relation === 'CONTRADICTS' && c.unreviewed) ?? []
  if (reassess?.length) banners.push(
    <div key="reassess" className="flex flex-wrap items-start gap-3 rounded-md border border-bad/35 bg-bad/5 px-4 py-3">
      <TriangleAlert size={16} className="mt-0.5 shrink-0 text-bad" />
      <div className="min-w-[260px] flex-1 text-sm">
        <div className="text-fg">{reassess.length} open issue{reassess.length > 1 ? 's' : ''} still depend{reassess.length > 1 ? '' : 's'} on this superseded decision: <span className="font-mono">{reassess.map((r) => r.issue.id).join(', ')}</span>.</div>
        <div className="mt-0.5 text-xs text-fg-2">Closed work is not flagged; past work built on {detail.decision.id} was valid when it was done.</div>
      </div>
      <Link to={`/impact/${detail.decision.id}`} className="ml-auto shrink-0"><Button size="sm">Reassess <ArrowRight size={12} /></Button></Link>
    </div>)
  if (contradicting.length && detail.review?.decision.id === detail.decision.id) banners.push(
    <div key="contra" className="flex flex-wrap items-start gap-3 rounded-md border border-bad/35 bg-bad/5 px-4 py-3">
      <TriangleAlert size={16} className="mt-0.5 shrink-0 text-bad" />
      <div className="min-w-[260px] flex-1 text-sm">
        <div className="text-fg">{contradicting.length} piece{contradicting.length > 1 ? 's' : ''} of evidence recorded since acceptance contradict{contradicting.length > 1 ? '' : 's'} a claim behind this decision and {contradicting.length > 1 ? 'have' : 'has'} not been acknowledged.</div>
        <div className="mt-0.5 text-xs text-fg-2">Contradicting evidence does not invalidate a decision on its own. The status stays unchanged until a reviewer acts, and changing the status does not acknowledge the evidence.</div>
      </div>
      <Link to={`/reviews/${detail.decision.id}`} className="ml-auto shrink-0"><Button size="sm">Review <ArrowRight size={12} /></Button></Link>
    </div>)
  return banners.length ? <div className="space-y-2">{banners}</div> : null
}

function ClaimBlock({ claim, decisionId }: { claim: Claim; decisionId: string }) {
  const { inspect } = useInspector()
  const counts = claim.evidence.reduce<Record<string, number>>((acc, e) => ({ ...acc, [e.relation]: (acc[e.relation] ?? 0) + 1 }), {})
  return (
    <article className="rounded-lg border border-line bg-s1">
      <header className="flex items-start gap-3 border-b border-line px-4 py-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <EntityLink id={claim.id} label="Claim" showTitle={false} />
            <span className="rounded bg-s3 px-1.5 text-2xs text-fg-3">{claim.subject}</span>
          </div>
          <p className="mt-1 text-sm font-medium leading-snug text-fg">{claim.text}</p>
        </div>
        <div className="flex shrink-0 gap-2 pt-0.5 font-mono text-2xs">
          {(['SUPPORTS', 'CONTRADICTS', 'QUALIFIES'] as Relation[]).filter((r) => counts[r]).map((r) => (
            <span key={r} className="text-fg-3"><RelationTag relation={r} /> <span className="tabular">{counts[r]}</span></span>
          ))}
        </div>
      </header>
      {claim.evidence.length === 0 ? <div className="px-4 py-3 text-xs text-fg-3">No evidence linked to this claim yet.</div> : (
        <ul className="divide-y divide-line">
          {claim.evidence.map((e) => (
            <li key={`${e.id}-${e.relation}`}>
              <div role="button" tabIndex={0} onClick={() => inspect(e.id)} onKeyDown={(ev) => ev.key === 'Enter' && inspect(e.id)}
                className="grid cursor-pointer grid-cols-[104px_1fr] gap-3 px-4 py-3 transition-colors hover:bg-s2">
                <div className="pt-0.5"><RelationTag relation={e.relation} /><div className="mt-1"><Mono>{e.id}</Mono></div></div>
                <div className="min-w-0">
                  <p className="text-sm leading-relaxed text-fg-2">“{e.excerpt}”</p>
                  {e.rationale && <p className="mt-1 text-xs text-fg-3"><span className="text-fg-4">Why linked:</span> {e.rationale}</p>}
                  <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-2xs">
                    <Link to={sourceHref(e.source.id, e.id, decisionId)} onClick={(ev) => ev.stopPropagation()} className="inline-flex items-center gap-1.5 text-fg-3 hover:text-accent">
                      <span className="text-fg-2">{e.source.title}</span><span className="font-mono text-accent/80">{e.anchor}</span>
                    </Link>
                    <span className="font-mono text-fg-4" title="When it happened">observed {fmtDate(e.observed_at)}</span>
                    {e.recorded_at !== e.observed_at && <span className="font-mono text-fg-4" title="When the team had it; used for 'known as of'">recorded {fmtDate(e.recorded_at)}</span>}
                    <Confidence value={e.confidence} />
                    <ReviewStatus value={e.review_status} />
                    <FreshnessBadge freshness={e.freshness} />
                    <SupersededTag supersession={e.supersession} />
                    {e.relation !== 'SUPPORTS' && e.acknowledgement && <AckBadge ack={{ state: 'acknowledged' }} />}
                    {e.acknowledgement && <span className="text-fg-3">by {e.acknowledgement.reviewed_by} · {fmtDate(e.acknowledgement.reviewed_at)}</span>}
                  </div>
                </div>
              </div>
            </li>
          ))}
        </ul>
      )}
    </article>
  )
}

type Entry = { kind: 'state'; e: StateEvent } | { kind: 'review'; e: ReviewEvent }

function Rail({ detail, inline }: { detail: DecisionDetail; inline?: boolean }) {
  const imp = detail.impact
  const entries: Entry[] = [...detail.history.map((e) => ({ kind: 'state' as const, e })), ...detail.review_events.map((e) => ({ kind: 'review' as const, e }))]
    .sort((a, b) => (a.e.effective_at ?? '').localeCompare(b.e.effective_at ?? '') || a.e.seq - b.e.seq)
  return (
    <aside className={inline ? 'grid grid-cols-2 gap-6 border-t border-line px-8 py-6 2xl:hidden' : 'hidden w-[320px] shrink-0 space-y-6 overflow-y-auto border-l border-line bg-s1 px-4 py-5 2xl:block'} aria-label="Downstream and history">
      <section>
        <SectionHeader title="Downstream">
          <Link to={`/impact/${detail.decision.id}`} className="text-2xs text-fg-3 hover:text-accent">Full impact →</Link>
        </SectionHeader>
        <div className="mt-1 space-y-3">
          <div>
            <div className="mb-1 text-2xs text-fg-4">Affects components</div>
            <ul className="space-y-1">{imp.components.map((c) => <li key={c.id}><EntityLink id={c.id} label="Component" title={c.name} className="text-xs" /></li>)}</ul>
          </div>
          <div>
            <div className="mb-1 text-2xs text-fg-4">Dependent issues · {imp.summary.issues_open} open, {imp.summary.issues_closed} closed</div>
            {imp.issues.length === 0 && <div className="text-xs text-fg-3">No issues depend on this decision.</div>}
            <ul className="space-y-2">
              {imp.issues.map((i) => (
                <li key={i.id} className="rounded-md border border-line bg-s2 px-2.5 py-2">
                  <div className="flex items-center justify-between gap-2"><EntityLink id={i.id} label="Issue" showTitle={false} /><WorkStatus status={i.status} /></div>
                  <div className="mt-0.5 text-xs text-fg-2">{i.title}</div>
                  {imp.pull_requests.filter((p) => p.issue.id === i.id).map((p) => (
                    <div key={p.id} className="mt-1.5 flex items-center justify-between gap-2 border-t border-line pt-1.5">
                      <EntityLink id={p.id} label="PullRequest" title={p.title} className="min-w-0 text-2xs" /><WorkStatus status={p.status} />
                    </div>
                  ))}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </section>
      <section>
        <SectionHeader title="Decision history" count={entries.length}>
          <Link to={`/history?decision=${detail.decision.id}`} className="text-2xs text-fg-3 hover:text-accent">As-of view →</Link>
        </SectionHeader>
        <ol className="relative mt-1 space-y-3 before:absolute before:top-2 before:bottom-2 before:left-[5px] before:w-px before:bg-line">
          {[...entries].reverse().map(({ kind, e }) => kind === 'review' ? (
            <li key={e.id} className="relative pl-5">
              <span className="absolute top-1.5 left-0 size-[11px] rotate-45 border-2 border-s1 bg-fg-3" />
              <div className="flex flex-wrap items-center gap-1.5 text-2xs">
                <span className="font-mono text-warn">{reviewEventSummary(e).tag}</span>
                <Mono className="text-2xs">{e.id}</Mono>
              </div>
              <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-xs">{reviewEventSummary(e).body}</div>
              <div className="mt-0.5 font-mono text-2xs text-fg-3">{fmtDateTime(e.effective_at)}</div>
              <div className="mt-0.5 text-xs text-fg-2"><ActorName e={e} /></div>
              {e.reason && <div className="text-xs text-fg-3">{e.reason}</div>}
            </li>
          ) : (
            <li key={e.id} className="relative pl-5">
              <span className="absolute top-1.5 left-0 size-[11px] rounded-full border-2 border-s1" style={{ background: STATUS[e.to_state].color }} />
              <div className="flex items-center gap-1.5"><StatusBadge status={e.to_state} size="xs" /><Mono className="text-2xs">{e.id}</Mono></div>
              <div className="mt-0.5 font-mono text-2xs text-fg-3">{fmtDateTime(e.effective_at)}</div>
              <div className="mt-0.5 text-xs text-fg-2"><ActorName e={e} />{e.origin === 'review' && <span className="ml-1 text-accent">· review</span>}</div>
              <div className="text-xs text-fg-3">{e.reason}</div>
            </li>
          ))}
        </ol>
      </section>
    </aside>
  )
}

/** One line summarising everything that needs a person, each item jumping to its details further down,
 *  so the rationale and claims are not pushed below the fold by a stack of banners. */
function NeedsAttention({ detail, problems }: { detail: DecisionDetail; problems: IntegrityProblems }) {
  const { incoming, outgoing } = detail.supersessions
  const s = detail.stewardship
  const items: { key: string; text: string; tone: string; target: string }[] = []
  const proposed = incoming.filter((x) => x.edge.state === 'proposed').map((x) => x.decision.id)
  if (proposed.length) items.push({ key: 'proposed', text: `${proposed.join(', ')} proposed as replacement (not approved)`, tone: 'text-warn', target: 'attention' })
  const replaced = incoming.find((x) => x.edge.state === 'approved')
  if (replaced) items.push(problems.length
    ? { key: 'superseded', text: `Recorded as superseded by ${replaced.decision.id} (integrity problem)`, tone: 'text-bad', target: 'attention' }
    : { key: 'superseded', text: `Superseded by ${replaced.decision.id}`, tone: 'text-fg-2', target: 'attention' })
  if (outgoing.some((x) => x.edge.state === 'proposed')) items.push({ key: 'proposal', text: 'A proposal, not in force', tone: 'text-warn', target: 'attention' })
  const contra = detail.review?.decision.id === detail.decision.id ? detail.review.challenges.filter((c) => c.relation === 'CONTRADICTS' && c.unreviewed).length : 0
  if (contra) items.push({ key: 'contra', text: `${contra} unacknowledged contradicting evidence`, tone: 'text-bad', target: 'attention' })
  if (s.schedule === 'overdue' || s.schedule === 'due_today') items.push({ key: 'schedule', text: `Scheduled review ${s.schedule === 'overdue' ? 'overdue' : 'due today'}`, tone: s.schedule === 'overdue' ? 'text-bad' : 'text-warn', target: 'attention' })
  const recheck = [...new Map(s.evidence_concerns.filter((c) => c.needs_review).map((c) => [c.evidence_id,
    `${c.evidence_id} ${c.kind === 'due_soon' ? 're-check due' : c.kind}${c.also_stale ? ' + stale' : ''}${c.policy ? ` · ${c.policy.source_kind} ${c.policy.review_after_days} d` : ''}`])).values()]
  if (recheck.length) items.push({ key: 'evidence', text: `Supporting evidence to re-check: ${recheck.join('; ')}`, tone: 'text-warn', target: 'evidence-concerns' })
  const lineageProblems = detail.lineage.integrity.filter((p) => p.kind !== 'truncated')
  if (lineageProblems.length) items.push({ key: 'integrity', text: `${lineageProblems.length} lineage integrity problem${lineageProblems.length > 1 ? 's' : ''}`, tone: 'text-bad', target: 'lineage-chain' })
  if (!items.length) return null
  const jump = (id: string) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  return (
    <nav aria-label="Needs attention" className="flex flex-wrap items-center gap-x-4 gap-y-1.5 rounded-md border border-line-strong bg-s2 px-4 py-2.5 text-xs">
      <span className="flex items-center gap-1.5 font-semibold text-fg"><TriangleAlert size={13} className="text-warn" /> Needs attention</span>
      {items.map((i) => <button key={i.key} onClick={() => jump(i.target)} className={cx('underline-offset-2 hover:underline', i.tone)}>{i.text}</button>)}
    </nav>
  )
}

function DecisionDetailView({ id }: { id: string }) {
  const { data, isLoading, error } = useDecision(id)
  const { data: integrity } = useIntegrity()
  const [pending, setPending] = useState<PendingAction | null>(null)
  const [editing, setEditing] = useState(false)
  const navigate = useNavigate()
  const evidenceTotal = useMemo(() => data?.claims.reduce((n, c) => n + c.evidence.length, 0) ?? 0, [data])
  if (isLoading) return <div className="flex-1"><Skeleton rows={6} /></div>
  if (error) return <div className="flex-1"><ErrorState error={error} /></div>
  if (!data) return null
  const d = data.decision
  const problems = (integrity?.problems ?? []).filter((p) => p.severity === 'error' && p.entities.includes(d.id))
  const openIssues = data.impact.issues.filter((i) => i.open)
  const openPrs = data.impact.pull_requests.filter((p) => p.open)
  return (
    <div className="flex min-w-0 flex-1">
      <div className="min-w-0 flex-1 overflow-y-auto">
        <header className="border-b border-line px-8 pt-6 pb-5">
          <div className="flex items-center gap-2.5">
            <Mono className="text-sm text-fg-2">{d.id}</Mono>
            <StatusBadge status={d.status} />
            <span className="text-xs text-fg-3">{statusHint(d.status, data.review_role)}</span>
            {data.review_role !== 'closed' && <span className="rounded border border-line px-1.5 py-px text-2xs text-fg-3" title={data.review_role === 'proposal' ? 'Proposes a new or replacement decision; can be accepted or rejected.' : 'An accepted decision; it can be reconsidered, contested or reaffirmed, not accepted as a proposal.'}>{data.review_role === 'proposal' ? 'Proposal' : 'Existing decision'}</span>}
          </div>
          <h1 className="mt-2 text-xl font-semibold tracking-[-0.01em] text-fg">{d.title}</h1>
          <p className="mt-1.5 max-w-3xl text-sm text-fg-2">{d.summary}</p>
          <dl className="mt-4 flex flex-wrap gap-x-8 gap-y-2 text-xs">
            <StewardshipFields detail={data} />
            <div><dt className="text-fg-4">Created</dt><dd className="mt-0.5 font-mono text-fg-2">{fmtDate(d.created_at)}</dd></div>
            <div><dt className="text-fg-4">Status since</dt><dd className="mt-0.5 font-mono text-fg-2">{fmtDate(d.status_changed_at)}</dd></div>
            {(openIssues.length > 0 || openPrs.length > 0) && <div><dt className="text-fg-4">Open work depending on it</dt><dd className="mt-0.5 flex gap-3">{[...openIssues.map((i) => <EntityLink key={i.id} id={i.id} label="Issue" showTitle={false} className="text-xs" />), ...openPrs.map((p) => <EntityLink key={p.id} id={p.id} label="PullRequest" showTitle={false} className="text-xs" />)]}</dd></div>}
            <div><dt className="text-fg-4">Components</dt><dd className="mt-0.5 flex gap-3">{data.components.map((c) => <EntityLink key={c.id} id={c.id} label="Component" title={c.name} className="text-xs" />)}</dd></div>
          </dl>
          <div className="mt-5 flex flex-wrap items-center gap-x-6 gap-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={() => navigate(`/graph/${d.id}`)}><Network size={13} /> Evidence graph</Button>
              <Button size="sm" onClick={() => navigate(`/impact/${d.id}`)}><Radar size={13} /> Impact analysis</Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>Edit owner / review date</Button>
            </div>
            {data.available_actions.length > 0 && (
              <div role="group" aria-label="Review actions" className="flex flex-wrap items-center gap-2">
                <span className="text-2xs uppercase tracking-[0.08em] text-fg-4">Review</span>
                {data.available_actions.map((a) => (
                  <Button key={a} size="sm" variant={a === 'accept_proposal' ? 'ok' : a === 'reject_proposal' ? 'danger' : 'ghost'} title={ACTION_META[a].means}
                    onClick={() => setPending(pendingFor(data, a))}>{ACTION_META[a].label}</Button>
                ))}
              </div>
            )}
          </div>
        </header>
        <div className="space-y-7 px-8 py-6">
          <IntegrityBanner problems={problems} />
          <NeedsAttention detail={data} problems={problems} />
          <section aria-labelledby="rationale">
            <SectionHeader id="rationale" title="Rationale" />
            <p className="mt-1 max-w-3xl text-[14px] leading-relaxed text-fg">{d.rationale}</p>
          </section>
          <section aria-labelledby="lineage">
            <SectionHeader id="lineage" title="Claims and evidence" count={data.claims.length}>
              <span className="font-mono text-2xs text-fg-4">{evidenceTotal} evidence links · click an item to inspect</span>
            </SectionHeader>
            <div className="mt-2 space-y-3">
              {data.claims.length === 0 ? <Empty title="No claims recorded">This decision has no claims linked through INFORMS.</Empty>
                : data.claims.map((c) => <ClaimBlock key={c.id} claim={c} decisionId={d.id} />)}
            </div>
          </section>
          <div id="attention" className="scroll-mt-4 space-y-2">
            <SupersessionBanner detail={data} problems={problems} />
            <EvidenceConcerns concerns={data.stewardship.evidence_concerns} />
          </div>
          <LineageView lineage={data.lineage} current={d.id} />
        </div>
        <Rail detail={data} inline />
      </div>
      <Rail detail={data} />
      {pending && <ReviewDialog pending={pending} onClose={() => setPending(null)} />}
      {editing && <StewardshipDialog detail={data} onClose={() => setEditing(false)} />}
    </div>
  )
}

export default function DecisionsPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const { data } = useDecisions()
  if (!id && data?.length) {
    const first = data.find((d) => d.id === 'DEC-014') ?? data[0]
    return <Navigate to={`/decisions/${first.id}${params.toString() ? `?${params}` : ''}`} replace />
  }
  return (
    <div className="flex h-full">
      <DecisionList selected={id} />
      {id ? <DecisionDetailView key={id} id={id} /> : <div className="flex-1"><Skeleton rows={4} /></div>}
    </div>
  )
}
