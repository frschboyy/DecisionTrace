import { Network } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useDecisions, useImpact, useOverview, useReassessment, type Impact } from '../api'
import { ReassessmentList, RejectedList } from '../components/Reassessment'
import {
  Button, Empty, EntityLink, ErrorState, Mono, PathTrail, Skeleton, StatusBadge, TYPE, WorkStatus, cx,
} from '../components/ui'

function Lane({ title, pattern, count, children }: { title: string; pattern: string; count: number; children: ReactNode }) {
  return (
    <section className="flex min-w-0 flex-col rounded-lg border border-line bg-s1">
      <header className="border-b border-line px-4 py-3">
        <div className="flex items-center justify-between">
          <h2 className="text-sm font-semibold text-fg">{title}</h2>
          <span className="rounded bg-s3 px-1.5 font-mono text-2xs text-fg-2 tabular">{count}</span>
        </div>
        <code className="mt-1 block font-mono text-2xs text-fg-3">{pattern}</code>
      </header>
      <div className="flex-1 space-y-2 p-3">{children}</div>
    </section>
  )
}

function ItemCard({ done, highlight, children }: { done?: boolean; highlight?: boolean; children: ReactNode }) {
  return <div className={cx('rounded-md border bg-s2 p-3', highlight ? 'border-accent/60' : 'border-line', done && 'opacity-60')}>{children}</div>
}

function Flow({ data, highlight }: { data: Impact; highlight: string | null }) {
  const issues = [...data.issues].sort((a, b) => Number(b.open) - Number(a.open))
  const prs = [...data.pull_requests].sort((a, b) => Number(b.open) - Number(a.open))
  return (
    <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
      <Lane title="Affected components" pattern="(Decision)-[:AFFECTS]->(Component)" count={data.components.length}>
        {data.components.length === 0 && <Empty title="No components">This decision has no AFFECTS relationships.</Empty>}
        {data.components.map((c) => (
          <ItemCard key={c.id}>
            <div className="flex items-center justify-between gap-2"><EntityLink id={c.id} label="Component" title={c.name} /><span className="font-mono text-2xs text-fg-4">{c.kind}</span></div>
            <p className="mt-1 text-xs text-fg-3">{c.description}</p>
            <div className="mt-2 flex items-center justify-between"><PathTrail path={c.path} /><span className="text-2xs text-fg-4">{c.issue_ids.length} dependent issue{c.issue_ids.length === 1 ? '' : 's'}</span></div>
          </ItemCard>
        ))}
      </Lane>
      <Lane title="Dependent issues" pattern="(Issue)-[:DEPENDS_ON]->(Decision)" count={data.issues.length}>
        {issues.length === 0 && <Empty title="No dependent issues">No issue declares a DEPENDS_ON relationship to this decision.</Empty>}
        {issues.map((i) => (
          <ItemCard key={i.id} done={!i.open} highlight={highlight === i.id}>
            <div className="flex items-center justify-between gap-2"><EntityLink id={i.id} label="Issue" showTitle={false} /><WorkStatus status={i.status} /></div>
            <div className="mt-1 text-sm text-fg">{i.title}</div>
            <div className="mt-1 text-2xs text-fg-3">{i.assignee} · in <span className="text-fg-2">{i.component?.name}</span>{i.component_affected && <span className="text-fg-4"> (affected component)</span>}</div>
            <div className="mt-2"><PathTrail path={i.path} /></div>
          </ItemCard>
        ))}
      </Lane>
      <Lane title="Related pull requests" pattern="(PullRequest)-[:IMPLEMENTS]->(Issue)" count={data.pull_requests.length}>
        {prs.length === 0 && <Empty title="No pull requests">No pull request implements a dependent issue.</Empty>}
        {prs.map((p) => (
          <ItemCard key={p.id} done={!p.open}>
            <div className="flex items-center justify-between gap-2"><EntityLink id={p.id} label="PullRequest" showTitle={false} /><WorkStatus status={p.status} /></div>
            <div className="mt-1 text-sm text-fg">{p.title}</div>
            <div className="mt-1 text-2xs text-fg-3">{p.author} · implements <span className="font-mono text-fg-2">{p.issue.id}</span></div>
            <div className="mt-2"><PathTrail path={p.path} /></div>
          </ItemCard>
        ))}
      </Lane>
    </div>
  )
}

export default function ImpactPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { data: decisions } = useDecisions()
  const { data, isLoading, error } = useImpact(id)
  const { data: overview } = useOverview()
  const [params] = useSearchParams()
  const highlight = params.get('issue')
  const { data: reassessment } = useReassessment(id)
  if (!id) return <Navigate to="/impact/DEC-014" replace />
  const c = overview?.counts ?? {}
  const s = data?.summary
  return (
    <div className="h-full overflow-y-auto">
      <header className="border-b border-line px-8 pt-6 pb-5">
        <div className="mb-1.5 text-xs text-fg-3">Impact analysis</div>
        <div className="flex items-end justify-between gap-6">
          <div className="min-w-0">
            <h1 className="text-xl font-semibold tracking-[-0.01em] text-fg">If this decision changes, what might be affected?</h1>
            <p className="mt-1 text-sm text-fg-3">Follows <span className="font-mono text-fg-2">Decision → Component → Issue → Pull request</span> through stored relationships only. Every result shows the path that put it here.</p>
          </div>
          <label className="flex shrink-0 items-center gap-2 text-xs text-fg-3">Decision
            <select value={id} onChange={(e) => navigate(`/impact/${e.target.value}`)} aria-label="Decision to analyse"
              className="h-8 max-w-[360px] rounded-md border border-line-strong bg-s2 px-2 text-sm text-fg outline-none focus:border-accent">
              {decisions?.map((d) => <option key={d.id} value={d.id}>{d.id} · {d.title}</option>)}
            </select>
          </label>
        </div>
      </header>
      {isLoading && <Skeleton rows={5} />}
      {error && <ErrorState error={error} />}
      {data && s && (
        <div className="space-y-6 px-8 py-6">
          <section className="flex items-stretch overflow-hidden rounded-lg border border-line bg-s1">
            <div className="min-w-0 flex-1 border-r border-line p-4" style={{ borderLeft: `3px solid ${TYPE.Decision.color}` }}>
              <div className="flex items-center gap-2"><Mono>{data.decision.id}</Mono><StatusBadge status={data.decision.status} size="xs" /></div>
              <div className="mt-1 text-md font-medium text-fg">{data.decision.title}</div>
              <div className="mt-0.5 text-xs text-fg-3">{data.decision.summary}</div>
              <div className="mt-3 flex gap-2">
                <Link to={`/decisions/${data.decision.id}`}><Button size="sm">Open decision</Button></Link>
                <Link to={`/graph/${data.decision.id}`}><Button size="sm"><Network size={12} /> View as graph</Button></Link>
              </div>
            </div>
            {[
              { n: s.components, label: 'components', sub: 'affected' },
              { n: s.issues_open, label: 'open issues', sub: `${s.issues_closed} closed` },
              { n: s.pull_requests_open, label: 'open PRs', sub: `${s.pull_requests_done} merged` },
            ].map((m) => (
              <div key={m.label} className="w-[150px] border-r border-line p-4 last:border-r-0">
                <div className="text-[26px] font-semibold leading-none tabular text-fg">{m.n}</div>
                <div className="mt-2 text-sm text-fg-2">{m.label}</div>
                <div className="text-2xs text-fg-4">{m.sub}</div>
              </div>
            ))}
          </section>

          {data.decision.status === 'superseded' && reassessment && (
            <section className="rounded-lg border border-bad/30 bg-s1 p-4">
              <h2 className="text-sm font-semibold text-fg">Work requiring reassessment <span className="font-normal text-fg-3">· {data.decision.id} is superseded, but open work still depends on it</span></h2>
              <code className="mt-1 mb-3 block font-mono text-2xs text-fg-3">(Issue)-[:DEPENDS_ON]-&gt;(old)&lt;-[:SUPERSEDES*1..6 {'{'}state:'approved'{'}'}]-(in force)</code>
              <ReassessmentList data={reassessment} highlight={highlight} />
            </section>
          )}
          {data.decision.status === 'rejected' && reassessment && reassessment.rejected.length > 0 && (
            <section className="rounded-lg border border-warn/40 bg-s1 p-4">
              <h2 className="text-sm font-semibold text-fg">Work requiring reassessment <span className="font-normal text-fg-3">· {data.decision.id} was rejected, but open work still depends on it</span></h2>
              <div className="mt-3"><RejectedList items={reassessment.rejected} highlight={highlight} /></div>
            </section>
          )}
          <Flow data={data} highlight={highlight} />

          <section className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
            <div className="rounded-lg border border-line bg-s1">
              <header className="border-b border-line px-4 py-3">
                <h2 className="text-sm font-semibold text-fg">Adjacent work <span className="font-normal text-fg-3">· shares an affected component, but depends on a different decision</span></h2>
                <code className="mt-1 block font-mono text-2xs text-fg-3">(Decision)-[:AFFECTS]-&gt;(Component)&lt;-[:IN_COMPONENT]-(Issue)-[:DEPENDS_ON]-&gt;(other Decision)</code>
              </header>
              <div className="p-3">
                {data.adjacent.length === 0 ? <div className="px-1 py-3 text-xs text-fg-3">No other work touches the affected components.</div> : (
                  <ul className="space-y-2">
                    {data.adjacent.map((a) => (
                      <li key={a.id} className="flex items-center justify-between gap-4 rounded-md border border-dashed border-line-strong px-3 py-2.5">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2"><EntityLink id={a.id} label="Issue" title={a.title} /><WorkStatus status={a.status} /></div>
                          <div className="mt-1.5"><PathTrail path={a.path} /></div>
                        </div>
                        <div className="shrink-0 text-right text-2xs text-fg-3">depends on<div className="mt-0.5 flex items-center gap-1.5"><EntityLink id={a.via_decision.id} label="Decision" showTitle={false} /><StatusBadge status={a.via_decision.status} size="xs" /></div></div>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>
            <div className="rounded-lg border border-line bg-s1 p-4">
              <h2 className="text-sm font-semibold text-fg">Selectivity</h2>
              <p className="mt-1 text-xs text-fg-3">Only entities reachable through the relationships above are included. Everything else in the graph is excluded.</p>
              <dl className="mt-3 space-y-2 text-xs">
                {[
                  { label: 'Components', inc: s.components, total: c.Component },
                  { label: 'Issues', inc: data.issues.length, total: c.Issue },
                  { label: 'Pull requests', inc: data.pull_requests.length, total: c.PullRequest },
                ].map((r) => (
                  <div key={r.label} className="flex items-center gap-3">
                    <dt className="w-24 text-fg-2">{r.label}</dt>
                    <dd className="flex flex-1 items-center gap-2">
                      <span className="relative h-1.5 flex-1 overflow-hidden rounded-full bg-s4">
                        <span className="absolute inset-y-0 left-0 rounded-full bg-accent" style={{ width: `${r.total ? (r.inc / r.total) * 100 : 0}%` }} />
                      </span>
                      <span className="w-12 text-right font-mono text-2xs tabular text-fg-3">{r.inc} / {r.total ?? '–'}</span>
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          </section>
        </div>
      )}
    </div>
  )
}
