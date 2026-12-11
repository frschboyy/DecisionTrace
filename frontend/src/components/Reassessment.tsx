import { ArrowRight, GitBranch, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { Reassessment } from '../api'
import { EntityLink, PathTrail, StatusBadge, WorkStatus, cx } from './ui'

/** Open work that still depends on a decision which has since been superseded. */
/** Structural problems that make the supersession queries return less than they should. */
export function IntegrityWarning({ data }: { data: Reassessment }) {
  if (!data.integrity?.length) return null
  return (
    <div role="alert" className="rounded-lg border border-bad/40 bg-bad/5 px-4 py-3 text-xs text-fg-2">
      <div className="flex items-center gap-1.5 font-semibold text-bad"><TriangleAlert size={13} /> This list may be incomplete: the graph has integrity problems</div>
      <ul className="mt-1.5 space-y-1">{data.integrity.map((p) => <li key={p.kind + p.entities.join()}>{p.explanation}</li>)}</ul>
      <p className="mt-1.5 text-2xs text-fg-4">Nothing was repaired automatically. Full report: <a className="text-accent" href="/api/integrity" target="_blank" rel="noreferrer">/api/integrity</a></p>
    </div>
  )
}

export function ReassessmentList({ data, compact, highlight }: { data: Reassessment; compact?: boolean; highlight?: string | null }) {
  const rejected = data.rejected ?? []
  if (!data.items.length) {
    return (
      <div className="space-y-2">
        <IntegrityWarning data={data} />
        <div className="rounded-lg border border-line bg-s2 px-4 py-6 text-center text-sm text-fg-3">
          No open work depends on a superseded decision.
          {data.summary.historical > 0 && <span className="block text-2xs text-fg-4">{data.summary.historical} closed item{data.summary.historical > 1 ? 's' : ''} depended on one; that work is history, not a problem.</span>}
        </div>
        <RejectedList items={rejected} highlight={highlight} />
      </div>
    )
  }
  return (
    <div className="space-y-2">
      <IntegrityWarning data={data} />
      <ul className="space-y-2">
        {data.items.map((x) => (
          <li key={x.id} className={cx('rounded-lg border bg-s2 p-3.5', highlight === x.issue.id ? 'border-accent/60' : 'border-bad/30')}>
            <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <EntityLink id={x.issue.id} label="Issue" title={x.issue.title} className="min-w-0 text-sm" />
                  <WorkStatus status={x.issue.status} />
                </div>
                <p className="mt-1 text-sm text-fg">
                  <span className="font-mono">{x.issue.id}</span> still depends on <span className="font-mono">{x.old_decision.id}</span>, which was superseded by <span className="font-mono">{x.successor.id}</span>
                  {x.depth > 1 && <span className="text-fg-3"> through {x.depth} approved replacements</span>}.
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1.5 text-2xs text-fg-3">
                <EntityLink id={x.old_decision.id} label="Decision" showTitle={false} /><StatusBadge status={x.old_decision.status} size="xs" />
                <ArrowRight size={11} className="text-fg-4" />
                <EntityLink id={x.successor.id} label="Decision" showTitle={false} /><StatusBadge status={x.successor.status} size="xs" />
              </div>
            </div>
            <div className="mt-2"><PathTrail path={x.path} /></div>
            {!compact && (
              <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-line pt-2 text-2xs text-fg-3">
                {x.component && <span>in <EntityLink id={x.component.id} label="Component" title={x.component.name} className="text-2xs" />{x.successor_affects_component && <span className="text-fg-4"> · {x.successor.id} also governs it</span>}</span>}
                {x.pull_requests.map((p) => (
                  <span key={p.id} className="inline-flex items-center gap-1.5"><GitBranch size={11} /><EntityLink id={p.id} label="PullRequest" title={p.title} className="text-2xs" /><WorkStatus status={p.status} /></span>
                ))}
                {!x.pull_requests.length && <span className="text-fg-4">no pull request yet</span>}
                <Link to={`/impact/${x.old_decision.id}?issue=${x.issue.id}`} className="ml-auto text-fg-3 hover:text-accent">Impact path →</Link>
              </div>
            )}
          </li>
        ))}
      </ul>
      {data.summary.historical > 0 && (
        <p className="text-2xs text-fg-4">Not flagged: {data.historical.map((h) => h.issue.id).join(', ')} {data.summary.historical > 1 ? 'are' : 'is'} closed. A superseded decision is not invalid for work already finished under it.</p>
      )}
      <RejectedList items={rejected} highlight={highlight} />
    </div>
  )
}

/** Kept apart from supersession: a rejected proposal replaced nothing, but work built on it needs a new basis. */
export function RejectedList({ items, highlight }: { items: Reassessment['rejected']; highlight?: string | null }) {
  if (!items.length) return null
  return (
    <div className="pt-1">
      <h3 className="mb-1.5 text-xs font-semibold text-fg-2">Depends on a rejected proposal <span className="font-normal text-fg-4">· {items.length}</span></h3>
      <ul className="space-y-2">
        {items.map((x) => (
          <li key={x.id} className={cx('rounded-lg border bg-s2 p-3.5', highlight === x.issue.id ? 'border-accent/60' : 'border-warn/40')}>
            <div className="flex flex-wrap items-center gap-2">
              <EntityLink id={x.issue.id} label="Issue" title={x.issue.title} className="min-w-0 text-sm" />
              <WorkStatus status={x.issue.status} />
              <span className="ml-auto flex items-center gap-1.5 text-2xs text-fg-3"><EntityLink id={x.decision.id} label="Decision" showTitle={false} /><StatusBadge status={x.decision.status} size="xs" /></span>
            </div>
            <p className="mt-1 text-sm text-fg">{x.explanation}</p>
            <div className="mt-2"><PathTrail path={x.path} /></div>
          </li>
        ))}
      </ul>
    </div>
  )
}
