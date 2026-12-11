import { ArrowRight, GitBranch } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { Reassessment } from '../api'
import { EntityLink, PathTrail, StatusBadge, WorkStatus, cx } from './ui'

/** Open work that still depends on a decision which has since been superseded. */
export function ReassessmentList({ data, compact, highlight }: { data: Reassessment; compact?: boolean; highlight?: string | null }) {
  if (!data.items.length) {
    return (
      <div className="rounded-lg border border-line bg-s2 px-4 py-6 text-center text-sm text-fg-3">
        No open work depends on a superseded decision.
        {data.summary.historical > 0 && <span className="block text-2xs text-fg-4">{data.summary.historical} closed item{data.summary.historical > 1 ? 's' : ''} depended on one; that work is history, not a problem.</span>}
      </div>
    )
  }
  return (
    <div className="space-y-2">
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
    </div>
  )
}
