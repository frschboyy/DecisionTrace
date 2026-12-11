import { ArrowRight, GitCompareArrows, Inbox, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useOverview, useReassessment, type Activity, type Overview } from '../api'
import { ReassessmentList } from '../components/Reassessment'
import {
  Button, EntityLink, ErrorState, Mono, PageHeader, RELATION, RelationTag, SectionHeader, Skeleton, STATUS, StatusBadge, cx, fmtDate, fmtRelative,
} from '../components/ui'

function Metric({ label, value, hint, to, tone }: { label: string; value: number; hint: string; to: string; tone?: string }) {
  return (
    <Link to={to} className="group flex-1 px-5 py-4 transition-colors hover:bg-s2">
      <div className="flex items-baseline gap-2">
        <span className="text-[26px] font-semibold leading-none tracking-tight tabular" style={{ color: value ? tone ?? 'var(--color-fg)' : 'var(--color-fg-4)' }}>{value}</span>
        <ArrowRight size={12} className="text-fg-4 opacity-0 transition-opacity group-hover:opacity-100" />
      </div>
      <div className="mt-2 text-sm font-medium text-fg-2">{label}</div>
      <div className="text-2xs text-fg-4">{hint}</div>
    </Link>
  )
}

function ActivityRow({ a }: { a: Activity }) {
  if (a.kind === 'state_event' && a.event) {
    const e = a.event
    const color = STATUS[e.to_state].color
    return (
      <li className="relative grid grid-cols-[92px_20px_1fr] gap-x-3 py-2.5">
        <div className="pt-0.5 text-right"><Mono className="text-fg-3">{fmtDate(a.at)}</Mono></div>
        <div className="relative flex justify-center">
          <span className="z-10 mt-1.5 size-2 rounded-full ring-4 ring-ink" style={{ background: color }} />
        </div>
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
            <EntityLink id={a.decision.id} label="Decision" title={a.decision.title} className="max-w-[340px]" />
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-fg-3">
            {e.from_state ? <><StatusBadge status={e.from_state} size="xs" /><ArrowRight size={11} /></> : <span>created as</span>}
            <StatusBadge status={e.to_state} size="xs" />
            <span className="ml-1">by <span className="text-fg-2">{e.actor}</span></span>
            {e.origin === 'review' && <span className="rounded bg-accent-dim px-1 font-mono text-2xs text-accent">review action</span>}
          </div>
          <p className="mt-1 text-xs text-fg-3">{e.reason}</p>
        </div>
      </li>
    )
  }
  const rel = a.relation!
  return (
    <li className="relative grid grid-cols-[92px_20px_1fr] gap-x-3 py-2.5">
      <div className="pt-0.5 text-right"><Mono className="text-fg-3">{fmtDate(a.at)}</Mono></div>
      <div className="relative flex justify-center">
        <span className="z-10 mt-1.5 size-2 rotate-45 ring-4 ring-ink" style={{ background: RELATION[rel].color }} />
      </div>
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-fg-3">Evidence recorded</span>
          <RelationTag relation={rel} />
          <EntityLink id={a.claim!.id} label="Claim" showTitle={false} />
          <span className="text-fg-4">→</span>
          <EntityLink id={a.decision.id} label="Decision" showTitle={false} />
        </div>
        <p className="mt-1 line-clamp-2 text-sm text-fg-2">“{a.evidence!.excerpt}”</p>
        <Link to={`/sources/${a.source!.id}?ev=${a.evidence!.id}`} className="mt-0.5 inline-block font-mono text-2xs text-fg-3 hover:text-accent">
          {a.source!.title} · {a.evidence!.anchor}
        </Link>
      </div>
    </li>
  )
}

const KIND_LABEL: Record<string, string> = {
  proposal_review: 'Replacement proposed', reconsideration: 'Existing decision · reconsideration', orphaned_proposal: 'Orphaned proposal',
}
const REASON_LABEL: Record<string, string> = {
  competing_proposal: 'Competing proposal',
  contradicting_evidence: 'Unacknowledged evidence',
  orphaned_proposal: 'Orphaned proposal',
  status_contested: 'Marked contested',
  status_under_review: 'Under review',
  review_overdue: 'Review overdue',
  review_due_today: 'Review due today',
  review_due_soon: 'Review due soon',
  evidence_freshness: 'Evidence needs re-check',
  proposal_evidence: "Proposal's evidence needs re-check",
  proposal_review_overdue: "Proposal's review overdue",
  proposal_review_due_today: "Proposal's review due today",
  proposal_review_due_soon: "Proposal's review due soon",
  proposal_contradiction: 'Evidence contradicts the proposal',
}

function Attention({ data }: { data: Overview }) {
  if (!data.reviews.length) {
    return <div className="rounded-lg border border-line bg-s2 px-4 py-8 text-center text-sm text-fg-3">No decisions need review. Every accepted decision is consistent with the evidence recorded since it was last reviewed.</div>
  }
  return (
    <ul className="space-y-2">
      {data.reviews.map((r) => (
        <li key={r.id}>
          <Link to={`/reviews/${r.decision.id}`} className="group block rounded-lg border border-line bg-s2 p-3.5 transition-colors hover:border-line-strong hover:bg-s3">
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2"><Mono>{r.decision.id}</Mono><StatusBadge status={r.decision.status} size="xs" /><span className="text-2xs uppercase tracking-[0.06em] text-fg-4">{KIND_LABEL[r.kind]}{r.kind === 'proposal_review' && r.target_in_force ? ` · ${r.decision.id} in force` : ''}</span></div>
                <div className="mt-1 text-sm font-medium leading-snug text-fg">{r.decision.title}</div>
              </div>
              <ArrowRight size={14} className="mt-1 shrink-0 text-fg-4 group-hover:text-accent" />
            </div>
            <div className="mt-2.5 flex flex-wrap gap-1.5">
              {[...(r.lead_reason ? [r.lead_reason] : []), ...r.reasons.filter((x) => x !== r.lead_reason)].map((reason) => (
                <span key={reason} className={cx('inline-flex items-center gap-1 rounded border px-1.5 py-px text-2xs font-medium',
                  reason === 'contradicting_evidence' || reason === 'orphaned_proposal' || reason === 'review_overdue' ? 'border-[color-mix(in_srgb,var(--color-bad)_35%,transparent)] text-bad' : 'border-[color-mix(in_srgb,var(--color-warn)_35%,transparent)] text-warn')}>
                  {reason === 'competing_proposal' ? <GitCompareArrows size={11} /> : <TriangleAlert size={11} />}
                  {REASON_LABEL[reason] ?? reason}
                </span>
              ))}
            </div>
            <div className="mt-2.5 flex flex-wrap gap-x-4 gap-y-1 border-t border-line pt-2 text-2xs text-fg-3">
              {r.proposals.map((p) => <span key={p.id}>proposal <span className="font-mono text-warn">{p.id}</span></span>)}
              <span><span className="text-fg-2 tabular">{r.challenge_count}</span> contradicting</span>
              <span><span className="text-fg-2 tabular">{r.open_issue_count}</span> open dependent issues</span>
              <span className="ml-auto">opened {fmtRelative(r.opened_at)}</span>
            </div>
          </Link>
        </li>
      ))}
    </ul>
  )
}

function Reassess() {
  const { data } = useReassessment()
  if (!data) return null
  return (
    <section aria-labelledby="reassess">
      <SectionHeader id="reassess" title="Work requiring reassessment" count={data.items.length + (data.rejected?.length ?? 0)}>
        <span className="text-2xs text-fg-4">open issues and PRs still built on a superseded decision</span>
      </SectionHeader>
      <p className="mb-2 max-w-3xl text-xs text-fg-3">Found by following approved <span className="font-mono text-fg-2">SUPERSEDES</span> chains of any length back from the decision now in force to the old decision an issue still <span className="font-mono text-fg-2">DEPENDS_ON</span>. Proposed or rejected supersessions never count as replacements; open work built on a rejected proposal is listed separately.</p>
      <ReassessmentList data={data} />
    </section>
  )
}

export default function OverviewPage() {
  const { data, isLoading, error } = useOverview()
  if (error) return <ErrorState error={error} />
  return (
    <div className="h-full overflow-y-auto">
      <PageHeader eyebrow="Command centre" title={data?.project.name ?? 'Overview'}
        description="Why each engineering decision exists, whether its evidence still holds, and which work still depends on decisions that have changed — all derived from the decision graph.">
        <Link to="/reviews"><Button variant="primary"><Inbox size={14} /> Open review queue</Button></Link>
      </PageHeader>
      {isLoading || !data ? <Skeleton rows={6} /> : (
        <div className="space-y-8 px-8 py-6">
          <section aria-label="Decision state summary" className="flex divide-x divide-line overflow-hidden rounded-lg border border-line bg-s1">
            <Metric label="Accepted decisions" value={data.metrics.accepted} hint="currently in force" to="/decisions?status=accepted" tone="var(--color-ok)" />
            <Metric label="Awaiting decision" value={data.metrics.awaiting_review} hint="proposed or under review" to="/decisions?status=proposed,under_review" tone="var(--color-warn)" />
            <Metric label="Contested" value={data.metrics.contested} hint="disputed, pending resolution" to="/decisions?status=contested" tone="var(--color-contest)" />
            <Metric label="Open reviews" value={data.metrics.open_reviews} hint="challenges and proposals" to="/reviews" tone="var(--color-warn)" />
            <Metric label="State changes" value={data.metrics.state_events} hint={`recorded · ${data.metrics.superseded} superseded`} to="/history" />
          </section>

          <Reassess />

          <div className="grid grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)] gap-8">
            <section aria-labelledby="activity">
              <SectionHeader id="activity" title="Decision activity">
                <Link to="/history" className="text-xs text-fg-3 hover:text-accent">Full history →</Link>
              </SectionHeader>
              <ol className="relative mt-2 before:absolute before:top-3 before:bottom-3 before:left-[114px] before:w-px before:bg-line">
                {data.activity.map((a, i) => <ActivityRow key={i} a={a} />)}
              </ol>
            </section>
            <section aria-labelledby="attention">
              <SectionHeader id="attention" title="Needs attention" count={data.reviews.length} />
              <div className="mt-2"><Attention data={data} /></div>
            </section>
          </div>

          <section aria-labelledby="components">
            <SectionHeader id="components" title="Components" count={data.components.length}>
              <Link to="/impact" className="text-xs text-fg-3 hover:text-accent">Impact analysis →</Link>
            </SectionHeader>
            <div className="mt-2 overflow-hidden rounded-lg border border-line">
              <table className="w-full text-sm">
                <thead className="bg-s1 text-left text-2xs uppercase tracking-[0.08em] text-fg-4">
                  <tr>
                    <th className="px-4 py-2 font-medium">Component</th>
                    <th className="px-4 py-2 font-medium">Governing decisions</th>
                    <th className="px-4 py-2 text-right font-medium">Open issues</th>
                    <th className="px-4 py-2 text-right font-medium">Open PRs</th>
                    <th className="px-4 py-2 font-medium">Last decision change</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {data.components.map((c) => (
                    <tr key={c.id} className="bg-s2/40 hover:bg-s2">
                      <td className="px-4 py-2.5">
                        <EntityLink id={c.id} label="Component" title={c.name} />
                        {c.needs_review && <span className="ml-2 font-mono text-2xs text-warn">● review pending</span>}
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="flex flex-wrap gap-x-3 gap-y-1">
                          {c.decisions.map((d) => (
                            <span key={d.id} className="inline-flex items-center gap-1.5">
                              <EntityLink id={d.id} label="Decision" showTitle={false} />
                              <StatusBadge status={d.status} size="xs" />
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular text-fg-2">{c.open_issues}</td>
                      <td className="px-4 py-2.5 text-right font-mono text-xs tabular text-fg-2">{c.open_pull_requests}</td>
                      <td className="px-4 py-2.5"><Mono>{fmtDate(c.last_change)}</Mono> <span className="text-2xs text-fg-4">{fmtRelative(c.last_change)}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
