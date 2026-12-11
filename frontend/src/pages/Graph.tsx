import {
  Background, BaseEdge, EdgeLabelRenderer, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, getBezierPath, useNodesInitialized, useReactFlow,
  type Edge, type EdgeProps, type Node, type NodeProps,
} from '@xyflow/react'
import '@xyflow/react/dist/base.css'
import { Crosshair, ExternalLink, Maximize2, Plus, Undo2, X, ZoomIn, ZoomOut } from 'lucide-react'
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { fetchNode, useDecisions, useNeighbourhood, useNode, type GraphEdge, type GraphNode, type Label } from '../api'
import { NodeSummary, PropertyList, RelationshipList } from '../components/EntityInspector'
import { Button, ErrorState, Loading, Mono, StatusBadge, TYPE, cx } from '../components/ui'

const COLUMN: Record<Label, number> = { Source: 0, Evidence: 1, Claim: 2, Decision: 3, Component: 4, Issue: 5, PullRequest: 6 }
const COL_W = 248
const NODE_W = 186
const EDGE_COLOR: Record<string, string> = {
  SUPPORTS: 'var(--color-ok)', CONTRADICTS: 'var(--color-bad)', QUALIFIES: 'var(--color-info)', SUPERSEDES: 'var(--color-warn)',
}

type EntityData = { node: GraphNode; isRoot: boolean; dim: boolean; selected: boolean }
type RelData = { type: string; props: Record<string, unknown>; dim: boolean; active: boolean; onSelect: (id: string) => void }
/** Relationships that carry meaning get permanent labels; structural ones are labelled on hover or selection. */
const SEMANTIC = new Set(['SUPPORTS', 'CONTRADICTS', 'QUALIFIES', 'SUPERSEDES'])
const STRUCTURAL: { type: string; meaning: string }[] = [
  { type: 'FROM_SOURCE', meaning: 'evidence → source document' }, { type: 'INFORMS', meaning: 'claim → decision' },
  { type: 'AFFECTS', meaning: 'decision → component' }, { type: 'DEPENDS_ON', meaning: 'issue → decision' },
  { type: 'IN_COMPONENT', meaning: 'issue → component (location only)' }, { type: 'IMPLEMENTS', meaning: 'pull request → issue' },
]

// ---------------------------------------------------------------- layout
/** Age and replacement signals on an Evidence node (the same states the inspector and decision page show). */
function evidenceTags(n: GraphNode): { text: string; tone: string; title: string }[] {
  if (n.label !== 'Evidence') return []
  const tags = []
  if (n.supersession) tags.push({ text: `superseded${n.supersession.replacement_id ? ` by ${n.supersession.replacement_id}` : ''}`, tone: 'text-contest', title: n.supersession.reason ?? '' })
  if (n.freshness?.state === 'stale') tags.push({ text: 'stale', tone: 'text-warn', title: n.freshness.explanation })
  if (n.freshness?.state === 'due_soon') tags.push({ text: 're-check due', tone: 'text-fg-3', title: n.freshness.explanation })
  if (n.freshness?.state === 'unknown') tags.push({ text: 'age unknown', tone: 'text-fg-3', title: n.freshness.explanation })
  return tags
}

function nodeHeight(n: GraphNode) {
  return n.label === 'Evidence' ? (evidenceTags(n).length ? 106 : 92) : n.label === 'Decision' ? 86 : n.label === 'Issue' || n.label === 'PullRequest' ? 82 : 70
}

/** Deterministic layered layout: one column per entity type, rows ordered by
 *  the barycentre of already-placed neighbours to reduce crossings. */
function layout(nodes: GraphNode[], edges: GraphEdge[], rootId: string) {
  const adj = new Map<string, string[]>()
  edges.forEach((e) => {
    adj.set(e.source, [...(adj.get(e.source) ?? []), e.target])
    adj.set(e.target, [...(adj.get(e.target) ?? []), e.source])
  })
  const cols = new Map<number, GraphNode[]>()
  nodes.forEach((n) => cols.set(COLUMN[n.label], [...(cols.get(COLUMN[n.label]) ?? []), n]))
  const order = new Map<string, number>()
  const place = (col: number, ref: (n: GraphNode) => number) => {
    const list = (cols.get(col) ?? []).slice().sort((a, b) => ref(a) - ref(b) || a.id.localeCompare(b.id))
    list.forEach((n, i) => order.set(n.id, i))
    cols.set(col, list)
  }
  const bary = (n: GraphNode) => {
    const idx = (adj.get(n.id) ?? []).map((m) => order.get(m)).filter((v): v is number => v !== undefined)
    return idx.length ? idx.reduce((a, b) => a + b, 0) / idx.length : 999
  }
  place(3, (n) => (n.id === rootId ? -1 : 0))
  place(2, () => 0)
  place(1, bary); place(0, bary); place(4, () => 0); place(5, bary); place(6, bary)
  place(2, bary); place(4, bary)

  const pos = new Map<string, { x: number; y: number }>()
  for (const [col, list] of cols) {
    const gap = 22
    const total = list.reduce((h, n) => h + nodeHeight(n) + gap, -gap)
    let y = -total / 2
    for (const n of list) {
      pos.set(n.id, { x: col * COL_W, y })
      y += nodeHeight(n) + gap
    }
  }
  return pos
}

function handlesFor(a: GraphNode, b: GraphNode, ya = 0, yb = 0) {
  const ca = COLUMN[a.label], cb = COLUMN[b.label]
  if (ca === cb) return ya > yb ? { sourceHandle: 't-s', targetHandle: 'b-t' } : { sourceHandle: 'b-s', targetHandle: 't-t' }
  return ca < cb ? { sourceHandle: 'r-s', targetHandle: 'l-t' } : { sourceHandle: 'l-s', targetHandle: 'r-t' }
}

// ---------------------------------------------------------------- renderers
const EntityNode = memo(function EntityNode({ data }: NodeProps<Node<EntityData>>) {
  const { node, isRoot, dim, selected } = data
  const t = TYPE[node.label]
  const Icon = t.icon
  const relTone = node.label === 'Evidence' && node.review_status === 'needs_review'
  return (
    <div
      className={cx('rounded-md border bg-s2 px-2.5 py-2 transition-opacity', dim && 'opacity-30',
        selected ? 'border-accent shadow-[0_0_0_3px_#4fc1b026]' : isRoot ? 'border-accent/60' : 'border-line-strong')}
      style={{ width: NODE_W, height: nodeHeight(node), borderLeft: `3px solid ${t.color}` }}
    >
      {(['l', 'r', 't', 'b'] as const).flatMap((side) => (['s', 't'] as const).map((kind) => (
        <Handle key={`${side}-${kind}`} id={`${side}-${kind}`} type={kind === 's' ? 'source' : 'target'}
          position={{ l: Position.Left, r: Position.Right, t: Position.Top, b: Position.Bottom }[side]} isConnectable={false} />
      )))}
      <div className="flex items-center gap-1.5">
        <Icon size={12} style={{ color: t.color }} />
        <span className="text-[10.5px] font-semibold uppercase tracking-[0.06em]" style={{ color: t.color }}>{t.name}</span>
        <span className="ml-auto font-mono text-[11px] text-fg-2">{node.id}</span>
      </div>
      <div className={cx('mt-1 text-[13px] leading-[1.35] text-fg', node.label === 'Evidence' ? 'line-clamp-3 italic text-fg-2' : 'line-clamp-2')}>
        {node.label === 'Evidence' ? `“${node.title}”` : node.title}
      </div>
      {node.label === 'Decision' && <div className="mt-1.5"><StatusBadge status={node.status} size="xs" /></div>}
      {(node.label === 'Issue' || node.label === 'PullRequest') && node.status && (
        <div className={cx('absolute right-2 bottom-1.5 font-mono text-[9px] uppercase', (node.status as string) === 'open' ? 'text-accent' : 'text-fg-3')}>● {node.status}</div>
      )}
      {relTone && <div className="absolute right-2 bottom-1.5 font-mono text-[9px] text-warn">● unreviewed</div>}
      {evidenceTags(node).length > 0 && (
        <div className="absolute bottom-1.5 left-2.5 flex gap-2 font-mono text-[9px]">
          {evidenceTags(node).map((t) => <span key={t.text} className={t.tone} title={t.title}>● {t.text}</span>)}
        </div>
      )}
    </div>
  )
})

function RelationEdge({ id, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, data, markerEnd, selected }: EdgeProps<Edge<RelData>>) {
  const [path, lx, ly] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, curvature: 0.3 })
  const type = data?.type ?? ''
  const color = EDGE_COLOR[type] ?? 'var(--color-fg-4)'
  const proposed = type === 'SUPERSEDES' && data?.props.state === 'proposed'
  const dim = data?.dim
  return (
    <>
      <BaseEdge id={id} path={path} markerEnd={markerEnd}
        style={{ stroke: color, strokeWidth: data?.active ? 2 : 1.3, opacity: dim ? 0.15 : EDGE_COLOR[type] ? 0.85 : 0.55, strokeDasharray: proposed || type === 'QUALIFIES' ? '5 4' : undefined }} />
      {(SEMANTIC.has(type) || data?.active || selected) && (
        <EdgeLabelRenderer>
          {/* Clicking a label selects this relationship, never the node underneath it. */}
          <button type="button" onClick={(e) => { e.stopPropagation(); data?.onSelect(id) }}
            className="nodrag nopan pointer-events-auto absolute cursor-pointer rounded border bg-ink px-1.5 py-px font-mono text-[10.5px] font-semibold tracking-wide hover:border-line-strong"
            style={{ transform: `translate(-50%, -50%) translate(${lx}px, ${ly}px)`, color: EDGE_COLOR[type] ?? 'var(--color-fg-2)',
              borderColor: selected ? 'var(--color-accent)' : 'var(--color-line)', opacity: dim ? 0.2 : 1, zIndex: data?.active || selected ? 2 : 1 }}>
            {type}{proposed ? ' · proposed' : type === 'SUPERSEDES' && data?.props.state ? ` · ${String(data.props.state)}` : ''}
          </button>
        </EdgeLabelRenderer>
      )}
    </>
  )
}

const nodeTypes = { entity: EntityNode }
const edgeTypes = { rel: RelationEdge }

// ---------------------------------------------------------------- canvas
function Canvas({ rootId }: { rootId: string }) {
  const { data, isLoading, error } = useNeighbourhood(rootId)
  const [params, setParams] = useSearchParams()
  const focusParam = params.get('focus')
  const [extraNodes, setExtraNodes] = useState<GraphNode[]>([])
  const [extraEdges, setExtraEdges] = useState<GraphEdge[]>([])
  const [selected, setSelected] = useState<string | null>(focusParam)
  const [selectedEdge, setSelectedEdge] = useState<GraphEdge | null>(null)
  const [hoverEdge, setHoverEdge] = useState<string | null>(null)
  const [expanding, setExpanding] = useState(false)
  const rf = useReactFlow()

  const allNodes = useMemo(() => {
    const m = new Map<string, GraphNode>()
    ;[...(data?.nodes ?? []), ...extraNodes].forEach((n) => m.set(n.id, n))
    return [...m.values()]
  }, [data, extraNodes])
  const allEdges = useMemo(() => {
    const m = new Map<string, GraphEdge>()
    ;[...(data?.edges ?? []), ...extraEdges].forEach((e) => m.set(e.id, e))
    return [...m.values()].filter((e) => allNodes.some((n) => n.id === e.source) && allNodes.some((n) => n.id === e.target))
  }, [data, extraEdges, allNodes])

  const neighbours = useMemo(() => {
    if (!selected) return null
    const s = new Set([selected])
    allEdges.forEach((e) => { if (e.source === selected) s.add(e.target); if (e.target === selected) s.add(e.source) })
    return s
  }, [selected, allEdges])

  const positions = useMemo(() => layout(allNodes, allEdges, rootId), [allNodes, allEdges, rootId])
  const byId = useMemo(() => new Map(allNodes.map((n) => [n.id, n])), [allNodes])

  const rfNodes: Node<EntityData>[] = useMemo(() => allNodes.map((n) => ({
    id: n.id, type: 'entity', position: positions.get(n.id)!, draggable: true,
    data: { node: n, isRoot: n.id === rootId, selected: n.id === selected, dim: !!neighbours && !neighbours.has(n.id) },
  })), [allNodes, positions, rootId, selected, neighbours])

  const selectEdge = useCallback((id: string) => { setSelectedEdge(allEdges.find((x) => x.id === id) ?? null); setSelected(null) }, [allEdges])
  const rfEdges: Edge<RelData>[] = useMemo(() => allEdges.map((e) => {
    const active = (!!selected && (e.source === selected || e.target === selected)) || hoverEdge === e.id
    return {
      selected: selectedEdge?.id === e.id,
      id: e.id, source: e.source, target: e.target, type: 'rel', ...handlesFor(byId.get(e.source)!, byId.get(e.target)!, positions.get(e.source)?.y, positions.get(e.target)?.y),
      data: { type: e.type, props: e.props, active, dim: !!selected && !active, onSelect: selectEdge },
      markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color: EDGE_COLOR[e.type] ? `${getComputedStyle(document.documentElement).getPropertyValue(`--color-${{ SUPPORTS: 'ok', CONTRADICTS: 'bad', QUALIFIES: 'info', SUPERSEDES: 'warn' }[e.type]}`)}` : '#4c545e' },
      interactionWidth: 14,
    }
  }), [allEdges, byId, selected, positions, hoverEdge, selectedEdge, selectEdge])

  // Canvas is keyed by root id, so state resets whenever the root decision changes.
  const focus = useCallback((id: string) => {
    const p = positions.get(id); const n = byId.get(id)
    if (p && n) rf.setCenter(p.x + NODE_W / 2, p.y + nodeHeight(n) / 2, { zoom: 1.15, duration: 400 })
  }, [positions, byId, rf])

  useEffect(() => {
    if (!data) return
    if (!focusParam) return  // initial fit is handled by the fitView prop
    const t = setTimeout(() => focus(focusParam), 120)
    return () => clearTimeout(t)
  }, [data]) // eslint-disable-line react-hooks/exhaustive-deps

  // Fit once nodes are measured, and again whenever the canvas itself is resized (layout settling,
  // window or panel changes), so the first view always shows the whole neighbourhood.
  const nodesReady = useNodesInitialized()
  const wrap = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!nodesReady || focusParam || !wrap.current) return
    const ro = new ResizeObserver(() => rf.fitView({ padding: 0.06 }))
    ro.observe(wrap.current)
    return () => ro.disconnect()
  }, [nodesReady]) // eslint-disable-line react-hooks/exhaustive-deps

  const expand = async (id: string) => {
    setExpanding(true)
    try {
      const detail = await fetchNode(id)
      setExtraNodes((xs) => [...xs, ...detail.nodes])
      setExtraEdges((xs) => [...xs, ...detail.edges])
    } finally { setExpanding(false) }
  }
  const reset = () => {
    setExtraNodes([]); setExtraEdges([]); setSelected(null); setSelectedEdge(null)
    const p = new URLSearchParams(params); p.delete('focus'); setParams(p, { replace: true })
    setTimeout(() => rf.fitView({ padding: 0.06, duration: 300 }), 50)
  }

  if (isLoading) return <Loading label="Loading neighbourhood" />
  if (error) return <ErrorState error={error} />
  if (!data) return null

  const counts = allNodes.reduce<Record<string, number>>((acc, n) => ({ ...acc, [n.label]: (acc[n.label] ?? 0) + 1 }), {})
  return (
    <div className="flex min-h-0 flex-1">
      <div ref={wrap} className="relative min-w-0 flex-1">
        <ReactFlow nodes={rfNodes} edges={rfEdges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
          onNodeClick={(_, n) => { setSelected(n.id); setSelectedEdge(null) }}
          onEdgeClick={(_, e) => selectEdge(e.id)}
          onEdgeMouseEnter={(_, e) => setHoverEdge(e.id)} onEdgeMouseLeave={() => setHoverEdge(null)}
          onPaneClick={() => { setSelected(null); setSelectedEdge(null) }}
          fitView fitViewOptions={{ padding: 0.06 }} minZoom={0.25} maxZoom={2} proOptions={{ hideAttribution: true }} nodesConnectable={false}>
          <Background gap={22} size={1} color="#1d2228" />
        </ReactFlow>
        {/* column legend */}
        <div className="pointer-events-none absolute top-3 left-3 flex flex-wrap gap-1.5">
          {(Object.keys(COLUMN) as Label[]).filter((l) => counts[l]).map((l) => (
            <span key={l} className="inline-flex items-center gap-1.5 rounded border border-line bg-s1/90 px-1.5 py-0.5 text-2xs text-fg-2">
              <span className="size-2 rounded-sm" style={{ background: TYPE[l].color }} /> {TYPE[l].name} <span className="font-mono text-fg-4">{counts[l]}</span>
            </span>
          ))}
        </div>
        {/* controls */}
        <div className="absolute bottom-4 left-4 flex items-center gap-1 rounded-lg border border-line bg-s1/95 p-1 shadow-lg" role="toolbar" aria-label="Graph controls">
          <Button size="sm" variant="ghost" onClick={() => rf.zoomIn({ duration: 200 })} aria-label="Zoom in"><ZoomIn size={14} /></Button>
          <Button size="sm" variant="ghost" onClick={() => rf.zoomOut({ duration: 200 })} aria-label="Zoom out"><ZoomOut size={14} /></Button>
          <Button size="sm" variant="ghost" onClick={() => rf.fitView({ padding: 0.06, duration: 300 })}><Maximize2 size={13} /> Fit</Button>
          <span className="mx-0.5 h-4 w-px bg-line" />
          <Button size="sm" variant="ghost" disabled={!selected} onClick={() => selected && focus(selected)} title="Centre on the selected node"><Crosshair size={13} /> Focus</Button>
          <Button size="sm" variant="ghost" disabled={!selected || expanding} onClick={() => selected && expand(selected)} title="Add every relationship of the selected node"><Plus size={13} /> Expand</Button>
          <Button size="sm" variant="ghost" onClick={reset}><Undo2 size={13} /> Back to {rootId}</Button>
        </div>
        <div className="pointer-events-none absolute right-4 bottom-4 rounded border border-line bg-s1/90 px-2 py-1 font-mono text-2xs text-fg-3">
          {allNodes.length} nodes · {allEdges.length} relationships · read from Relate
        </div>
        {(selected || selectedEdge) ? (
          <GraphInspector selected={selected} edge={selectedEdge} byId={byId} visibleEdges={allEdges} onExpand={expand} onFocus={focus} expanding={expanding}
            onClose={() => { setSelected(null); setSelectedEdge(null) }} />
        ) : (
          <div className="pointer-events-none absolute top-3 right-3 rounded-md border border-line bg-s1/90 px-3 py-2 text-xs text-fg-3">Click a node or relationship to inspect it</div>
        )}
      </div>
    </div>
  )
}

function GraphInspector({ selected, edge, byId, visibleEdges, onExpand, onFocus, expanding, onClose }: {
  selected: string | null; edge: GraphEdge | null; byId: Map<string, GraphNode>; visibleEdges: GraphEdge[]; onExpand: (id: string) => void; onFocus: (id: string) => void; expanding: boolean; onClose: () => void
}) {
  const { data } = useNode(selected)
  // Only relationships (and entities) not already on the canvas count as expansion.
  const shown = new Set(visibleEdges.map((e) => e.id))
  const fresh = data ? data.edges.filter((e) => !shown.has(e.id)) : []
  const freshNodes = data ? data.nodes.filter((n) => !byId.has(n.id)).length : 0
  return (
    <aside className="slide-in absolute top-3 right-3 bottom-3 z-10 flex w-[340px] flex-col overflow-hidden rounded-lg border border-line-strong bg-s1 shadow-[0_12px_40px_-12px_#000c]" aria-label="Graph inspector">
      <div className="flex h-10 shrink-0 items-center justify-between border-b border-line px-4 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">
        {edge ? 'Relationship' : 'Selected entity'}
        <button onClick={onClose} className="rounded p-1 text-fg-3 hover:bg-s3 hover:text-fg" aria-label="Close inspector"><X size={14} /></button>
      </div>
      <div className="flex-1 space-y-5 overflow-y-auto p-4">
        {edge && (
          <div className="space-y-3">
            <div className="font-mono text-sm font-semibold" style={{ color: EDGE_COLOR[edge.type] ?? 'var(--color-fg)' }}>:{edge.type}</div>
            <div className="space-y-1.5 text-xs">
              {[edge.source, edge.target].map((nid, i) => {
                const n = byId.get(nid)!
                return (
                  <div key={nid} className="flex items-center gap-2 rounded-md border border-line bg-s2 px-2 py-1.5">
                    <span className="w-8 font-mono text-2xs text-fg-4">{i === 0 ? 'from' : 'to'}</span>
                    <span className="size-2 rounded-sm" style={{ background: TYPE[n.label].color }} />
                    <Mono className="text-fg-2">{n.id}</Mono><span className="truncate text-fg-3">{n.title}</span>
                  </div>
                )
              })}
            </div>
            <PropertyList props={edge.props} />
            {!Object.keys(edge.props).length && <p className="text-xs text-fg-3">This relationship carries no properties.</p>}
          </div>
        )}
        {!edge && selected && data && (
          <>
            <NodeSummary node={data.node} />
            <div className="flex flex-wrap gap-1.5">
              <Button size="sm" onClick={() => onFocus(selected)}><Crosshair size={12} /> Focus</Button>
              <Button size="sm" onClick={() => onExpand(selected)} disabled={expanding || fresh.length === 0}
                title={`${data.relationships.length} relationships in the store; ${data.relationships.length - fresh.length} already shown`}>
                <Plus size={12} /> {fresh.length ? `Expand ${fresh.length} new relationship${fresh.length > 1 ? 's' : ''}${freshNodes ? ` · ${freshNodes} new entit${freshNodes > 1 ? 'ies' : 'y'}` : ''}` : 'All relationships shown'}
              </Button>
              {data.node.label === 'Decision' && <Link to={`/decisions/${data.node.id}`}><Button size="sm"><ExternalLink size={12} /> Open</Button></Link>}
              {data.node.label === 'Source' && <Link to={`/sources/${data.node.id}`}><Button size="sm"><ExternalLink size={12} /> Read source</Button></Link>}
              {data.node.label === 'Evidence' && data.relationships.filter((r) => r.type === 'FROM_SOURCE').map((r) => (
                <Link key={r.other.id} to={`/sources/${r.other.id}?ev=${data.node.id}&from=${data.relationships.find((x) => x.other.label === 'Decision')?.other.id ?? ''}`}><Button size="sm"><ExternalLink size={12} /> {String(data.node.props.anchor)}</Button></Link>
              ))}
            </div>
            <section><h3 className="mb-2 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Properties</h3><PropertyList props={data.node.props} /></section>
            <section><h3 className="mb-2 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">All relationships in store · {data.relationships.length}</h3><RelationshipList detail={data} /></section>
          </>
        )}
      </div>
    </aside>
  )
}

function Legend() {
  const items: { label: string; color: string; dash?: boolean; title: string }[] = [
    { label: 'SUPPORTS', color: EDGE_COLOR.SUPPORTS, title: 'Evidence supports a claim' },
    { label: 'CONTRADICTS', color: EDGE_COLOR.CONTRADICTS, title: 'Evidence contradicts a claim' },
    { label: 'QUALIFIES', color: EDGE_COLOR.QUALIFIES, dash: true, title: 'Evidence limits when a claim holds' },
    { label: 'SUPERSEDES', color: EDGE_COLOR.SUPERSEDES, title: 'Approved replacement' },
    { label: 'proposed', color: EDGE_COLOR.SUPERSEDES, dash: true, title: 'SUPERSEDES {state: proposed}: not approved' },
  ]
  return (
    <div className="ml-auto flex flex-wrap items-center justify-end gap-x-3 gap-y-1 text-2xs text-fg-3">
      {items.map((r) => (
        <span key={r.label} className="inline-flex items-center gap-1.5 font-mono" title={r.title}>
          <svg width="18" height="6" aria-hidden><line x1="0" y1="3" x2="18" y2="3" stroke={r.color} strokeWidth="1.6" strokeDasharray={r.dash ? '4 3' : undefined} /></svg>{r.label}
        </span>
      ))}
      <span className="group relative inline-flex items-center gap-1.5 font-mono" tabIndex={0}>
        <svg width="18" height="6" aria-hidden><line x1="0" y1="3" x2="18" y2="3" stroke="#4c545e" strokeWidth="1.6" /></svg>structural
        <span className="pointer-events-none absolute top-full right-0 z-20 mt-2 hidden w-[300px] rounded-md border border-line-strong bg-s2 p-2.5 font-sans shadow-xl group-hover:block group-focus:block">
          <span className="mb-1 block text-fg-2">Grey edges; labelled on hover or when an end is selected.</span>
          {STRUCTURAL.map((x) => <span key={x.type} className="flex justify-between gap-2"><span className="font-mono text-fg-2">{x.type}</span><span>{x.meaning}</span></span>)}
        </span>
      </span>
    </div>
  )
}

export default function GraphPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const { data: decisions } = useDecisions()
  if (!id) return <Navigate to="/graph/DEC-014" replace />
  const current = decisions?.find((d) => d.id === id)
  return (
    <div className="flex h-full flex-col">
      <div className="flex min-h-14 shrink-0 items-center gap-3 border-b border-line px-6 py-2">
        <h1 className="text-md font-semibold whitespace-nowrap text-fg" title="Neighbourhood of one decision: lineage to the left, downstream work to the right.">Evidence graph</h1>
        <span className="h-5 w-px bg-line" />
        <label className="flex items-center gap-2 text-xs whitespace-nowrap text-fg-3">
          Root
          <select value={id} onChange={(e) => navigate(`/graph/${e.target.value}`)} aria-label="Root decision"
            className="h-8 max-w-[340px] rounded-md border border-line-strong bg-s2 px-2 text-sm text-fg outline-none focus:border-accent">
            {decisions?.map((d) => <option key={d.id} value={d.id}>{d.id} · {d.title}</option>)}
          </select>
        </label>
        {current && <StatusBadge status={current.status} />}
        <span className="ml-3 hidden text-2xs text-fg-4 2xl:inline">← lineage · impact →</span>
        <Legend />
      </div>
      <ReactFlowProvider>
        <Canvas key={id} rootId={id} />
      </ReactFlowProvider>
    </div>
  )
}
