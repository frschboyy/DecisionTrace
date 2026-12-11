import { ArrowLeft, ArrowRight, CornerUpLeft, ExternalLink, Network, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { useNode, type GraphNode, type NodeDetail, type Relation } from '../api'
import {
  Button, Confidence, EntityLink, ErrorState, Loading, Mono, RelationTag, ReviewStatus, StatusBadge, TYPE, TypeIcon, WorkStatus, fmtDateTime,
} from './ui'
import { sourceHref, useInspector } from './inspector-context'
import { RetractSupersessionDialog, SupersedeEvidenceDialog, SupersededTag } from './Maintenance'

const HIDDEN = new Set(['id', 'title', 'name', 'text', 'excerpt', 'status', 'review_status', 'char_start', 'char_end', 'content_hash', 'path'])

export function PropertyList({ props }: { props: Record<string, unknown> }) {
  const entries = Object.entries(props).filter(([k, v]) => !HIDDEN.has(k) && v !== null && v !== '')
  if (!entries.length) return null
  return (
    <dl className="grid grid-cols-[110px_1fr] gap-x-3 gap-y-1.5 text-xs">
      {entries.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="font-mono text-2xs text-fg-4 pt-px">{k}</dt>
          <dd className="min-w-0 break-words text-fg-2">
            {typeof v === 'string' && /^\d{4}-\d{2}-\d{2}T/.test(v) ? <Mono className="text-fg-2">{fmtDateTime(v)}</Mono>
              : typeof v === 'number' ? <Mono className="text-fg-2">{String(v)}</Mono> : String(v)}
          </dd>
        </div>
      ))}
    </dl>
  )
}

export function NodeSummary({ node }: { node: GraphNode }) {
  const p = node.props
  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        <TypeIcon label={node.label} size={14} />
        <span className="text-2xs font-semibold uppercase tracking-[0.08em]" style={{ color: TYPE[node.label].color }}>{TYPE[node.label].name}</span>
        <Mono>{node.id}</Mono>
      </div>
      {node.label === 'Evidence' ? (
        <blockquote className="border-l-2 border-t-evidence/60 pl-3 text-sm leading-relaxed text-fg">“{String(p.excerpt)}”</blockquote>
      ) : (
        <div className="text-md font-medium leading-snug text-fg">{node.title}</div>
      )}
      <div className="flex flex-wrap items-center gap-3">
        {node.label === 'Decision' && <StatusBadge status={node.status} />}
        {(node.label === 'Issue' || node.label === 'PullRequest') && node.status && <WorkStatus status={node.status} />}
        {node.review_status && <ReviewStatus value={node.review_status} />}
        {typeof p.confidence === 'number' && <Confidence value={p.confidence} />}
      </div>
    </div>
  )
}

export function RelationshipList({ detail }: { detail: NodeDetail }) {
  if (!detail.relationships.length) return <div className="text-xs text-fg-3">No relationships.</div>
  const groups = new Map<string, NodeDetail['relationships']>()
  for (const r of detail.relationships) {
    const key = `${r.direction}:${r.type}`
    groups.set(key, [...(groups.get(key) ?? []), r])
  }
  return (
    <div className="space-y-3">
      {[...groups.entries()].map(([key, rels]) => {
        const [dir, type] = key.split(':')
        const isRel = type === 'SUPPORTS' || type === 'CONTRADICTS' || type === 'QUALIFIES'
        return (
          <div key={key}>
            <div className="mb-1 flex items-center gap-1.5 text-2xs text-fg-3">
              {dir === 'out' ? <ArrowRight size={11} /> : <ArrowLeft size={11} />}
              {isRel ? <RelationTag relation={type as Relation} /> : <span className="font-mono font-semibold tracking-wide text-fg-2">{type}</span>}
              <span>{dir === 'out' ? 'outgoing' : 'incoming'}</span>
            </div>
            <ul className="space-y-1">
              {rels.map((r) => (
                <li key={r.other.id} className="rounded-md border border-line bg-s2 px-2 py-1.5">
                  <EntityLink id={r.other.id} label={r.other.label} showTitle={false} className="text-xs" />
                  <div className="mt-0.5 pl-5 text-xs leading-snug text-fg-2">{r.other.title}</div>
                  {typeof r.props.rationale === 'string' && <div className="mt-1 pl-5 text-2xs text-fg-3">{r.props.rationale}</div>}
                  {typeof r.props.state === 'string' && <div className="mt-1 pl-5 font-mono text-2xs text-warn">state: {r.props.state}</div>}
                </li>
              ))}
            </ul>
          </div>
        )
      })}
    </div>
  )
}

/** Global right-hand drawer for inspecting any non-page entity. */
export function EntityInspector() {
  const { inspected, inspect, originDecision } = useInspector()
  const { data, isLoading, error } = useNode(inspected)
  const [superseding, setSuperseding] = useState(false)
  const [retracting, setRetracting] = useState(false)

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') inspect(null) }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [inspect])

  if (!inspected) return null
  const sourceRel = data?.relationships.find((r) => r.type === 'FROM_SOURCE')
  return (
    <aside className="slide-in isolate fixed top-12 right-0 bottom-0 z-40 flex w-[440px] max-w-[45vw] min-w-[380px] flex-col border-l border-line-strong bg-s1 shadow-[-16px_0_40px_-8px_#000c]" aria-label="Entity inspector">
      <div className="flex h-11 shrink-0 items-center justify-between gap-3 border-b border-line bg-s1 px-4">
        <span className="text-xs font-semibold uppercase tracking-[0.08em] text-fg-3">Inspector</span>
        {originDecision && (
          <span className="ml-auto inline-flex min-w-0 items-center gap-1.5 text-2xs text-fg-3">
            <CornerUpLeft size={11} /> investigating <EntityLink id={originDecision} label="Decision" showTitle={false} />
          </span>
        )}
        <button onClick={() => inspect(null)} className="rounded p-1 text-fg-3 hover:bg-s3 hover:text-fg" aria-label="Close inspector"><X size={15} /></button>
      </div>
      <div className="flex-1 space-y-5 overflow-y-auto p-4">
        {isLoading && <Loading />}
        {error && <ErrorState error={error} className="m-0" />}
        {data && (
          <>
            <NodeSummary node={data.node} />
            {data.node.label === 'Evidence' && sourceRel && (
              <Link to={sourceHref(sourceRel.other.id, data.node.id, originDecision)}
                className="flex items-center justify-between rounded-md border border-line bg-s2 px-3 py-2 text-xs hover:border-line-strong hover:bg-s3">
                <span className="min-w-0">
                  <span className="block truncate text-fg-2">{sourceRel.other.title}</span>
                  <span className="font-mono text-2xs text-accent">{String(data.node.props.anchor)}</span>
                  <span className="mt-0.5 block text-2xs text-fg-4">Open the source at the highlighted lines</span>
                </span>
                <ExternalLink size={13} className="shrink-0 text-fg-3" />
              </Link>
            )}
            {data.node.label === 'Evidence' && (
              <section className="space-y-1.5 rounded-md border border-line bg-s2 px-3 py-2 text-xs">
                <h3 className="text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Age and replacement</h3>
                {data.node.freshness && <p className={data.node.freshness.state === 'stale' ? 'text-warn' : 'text-fg-2'}>
                  <span className="font-mono text-2xs">{data.node.freshness.state.replace('_', ' ')}</span> · {data.node.freshness.explanation}</p>}
                {data.node.supersession ? <>
                    <p className="text-fg-2"><SupersededTag supersession={data.node.supersession} /> by {data.node.supersession.superseded_by} on {fmtDateTime(data.node.supersession.superseded_at)}: {data.node.supersession.reason}</p>
                    <Button size="sm" variant="ghost" onClick={() => setRetracting(true)}>Retract supersession…</Button>
                  </>
                  : <Button size="sm" onClick={() => setSuperseding(true)}>Mark as superseded…</Button>}
              </section>
            )}
            <section>
              <h3 className="mb-2 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Properties</h3>
              <PropertyList props={data.node.props} />
            </section>
            <section>
              <h3 className="mb-2 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Relationships · {data.relationships.length}</h3>
              <RelationshipList detail={data} />
            </section>
          </>
        )}
      </div>
      {data && (
        <div className="flex shrink-0 gap-2 border-t border-line p-3">
          {data.relationships.filter((r) => r.other.label === 'Decision').sort((a, b) => Number(b.other.id === originDecision) - Number(a.other.id === originDecision)).slice(0, 1).map((r) => (
            <Link key={r.other.id} to={`/graph/${r.other.id}?focus=${data.node.id}`}>
              <Button size="sm"><Network size={13} /> Show in graph</Button>
            </Link>
          ))}
        </div>
      )}
      {retracting && data?.node.supersession && <RetractSupersessionDialog evidenceId={data.node.id} supersession={data.node.supersession} onClose={() => setRetracting(false)} />}
      {superseding && data && <SupersedeEvidenceDialog evidenceId={data.node.id} excerpt={String(data.node.props.excerpt)} onClose={() => setSuperseding(false)} />}
    </aside>
  )
}
