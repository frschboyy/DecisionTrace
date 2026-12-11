import { CornerUpLeft, FileWarning, ShieldCheck } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { Link, Navigate, useParams, useSearchParams } from 'react-router-dom'
import { useSource, useSources, type SourceDetail, type SourceEvidence } from '../api'
import { sourceHref, useInspector } from '../components/inspector-context'
import {
  Confidence, Empty, EntityLink, ErrorState, Mono, RELATION, RelationTag, ReviewStatus, Skeleton, StatusBadge, cx, fmtDate, fmtDateTime,
} from '../components/ui'
import { FreshnessBadge, SupersededTag } from '../components/Maintenance'

const KIND_LABEL: Record<string, string> = { adr: 'ADR', benchmark: 'Benchmark', review: 'Review', rfc: 'RFC', postmortem: 'Postmortem' }

function renderInline(text: string) {
  // minimal Markdown emphasis for readability; content is our own local fixture text
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g)
  return parts.map((p, i) => p.startsWith('`') ? <code key={i} className="rounded bg-s3 px-1 font-mono text-[0.9em]">{p.slice(1, -1)}</code>
    : p.startsWith('**') ? <strong key={i}>{p.slice(2, -2)}</strong> : p)
}

function Line({ text }: { text: string }) {
  if (text.startsWith('# ')) return <span className="text-lg font-semibold text-fg">{text.slice(2)}</span>
  if (text.startsWith('## ')) return <span className="text-md font-semibold text-fg">{text.slice(3)}</span>
  if (text.startsWith('|')) return <span className="font-mono text-xs text-fg-2 whitespace-pre">{text}</span>
  if (text.startsWith('- ')) return <span className="text-fg-2"><span className="mr-2 text-fg-4">•</span>{renderInline(text.slice(2))}</span>
  return <span className="text-fg-2">{renderInline(text)}</span>
}

function Reader({ detail, focusId, from }: { detail: SourceDetail; focusId: string | null; from: string | null }) {
  const { inspect } = useInspector()
  const lineEvidence = useMemo(() => {
    const m = new Map<number, SourceEvidence[]>()
    detail.evidence.forEach((e) => { for (let l = e.line_start; l <= e.line_end; l++) m.set(l, [...(m.get(l) ?? []), e]) })
    return m
  }, [detail])
  const refs = useRef<Record<number, HTMLDivElement | null>>({})
  const focus = detail.evidence.find((e) => e.id === focusId)
  useEffect(() => {
    if (focus) refs.current[focus.line_start]?.scrollIntoView({ block: 'center', behavior: 'smooth' })
  }, [focus])

  return (
    <div className="mx-auto max-w-[820px] py-6 pr-8">
      {detail.lines.map((text, i) => {
        const n = i + 1
        const ev = lineEvidence.get(n)
        const rel = ev?.[0]?.links[0]?.relation
        return (
          <div key={n} ref={(el) => { refs.current[n] = el }} id={`L${n}`}
            className={cx('group grid grid-cols-[56px_1fr] gap-4 rounded-r py-[3px] text-[14px] leading-[1.65]', ev && `src-line-hit rel-${rel}`, ev?.some((e) => e.id === focusId) && 'is-focus')}>
            <a href={`#L${n}`} className="pr-1 text-right font-mono text-2xs leading-[1.65rem] text-fg-4 select-none group-hover:text-fg-3">{n}</a>
            <div className="min-w-0 pr-3">
              {text ? <Line text={text} /> : <span>&nbsp;</span>}
              {ev && (
                <div className="mt-0.5 flex flex-wrap gap-2 pb-0.5">
                  {ev.map((e) => (
                    <span key={e.id} className="inline-flex flex-wrap items-center gap-1.5 font-mono text-2xs">
                      <Link to={sourceHref(detail.source.id, e.id, from)} replace style={{ color: RELATION[e.links[0].relation].color }}>↳ {e.id}</Link>
                      {e.links.map((l) => (
                        <button key={l.claim.id} type="button" onClick={() => inspect(l.claim.id)} title={`Inspect claim ${l.claim.id}: ${l.claim.text}`}
                          className="rounded border border-line px-1 hover:border-line-strong hover:text-fg" style={{ color: RELATION[l.relation].color }}>{l.relation} {l.claim.id}</button>
                      ))}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}

function EvidencePanel({ detail, focusId, from }: { detail: SourceDetail; focusId: string | null; from: string | null }) {
  return (
    <aside className="w-[300px] shrink-0 overflow-y-auto border-l border-line bg-s1 p-4 2xl:w-[340px]" aria-label="Evidence anchored in this source">
      <div className="mb-3 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Evidence anchored here · {detail.evidence.length}</div>
      {detail.evidence.length === 0 && <div className="text-xs text-fg-3">No evidence records cite this source.</div>}
      <ul className="space-y-2">
        {detail.evidence.map((e) => (
          <li key={e.id}>
            <Link to={sourceHref(detail.source.id, e.id, from)} replace className={cx('block rounded-md border p-3 transition-colors', e.id === focusId ? 'border-accent/60 bg-s3' : 'border-line bg-s2 hover:border-line-strong')}>
              <div className="flex items-center justify-between"><Mono className="text-fg-2">{e.id}</Mono><span className="font-mono text-2xs text-accent">{e.anchor}</span></div>
              <p className="mt-1.5 line-clamp-3 text-xs text-fg-2">“{e.excerpt}”</p>
              <dl className="mt-2 grid grid-cols-[78px_1fr] gap-y-1 text-2xs">
                <dt className="text-fg-4" title="When it happened">observed</dt><dd className="font-mono text-fg-3">{fmtDateTime(e.observed_at)}</dd>
                <dt className="text-fg-4" title="When the team had it; used for 'known as of'">recorded</dt><dd className="font-mono text-fg-3">{fmtDateTime(e.recorded_at)}</dd>
                <dt className="text-fg-4">lines</dt><dd className="font-mono text-fg-3">L{e.line_start}{e.line_end !== e.line_start && `–L${e.line_end}`} · chars {e.char_start}–{e.char_end}</dd>
                <dt className="text-fg-4">confidence</dt><dd><Confidence value={e.confidence} /></dd>
                <dt className="text-fg-4">review</dt><dd><ReviewStatus value={e.review_status} /></dd>
                {e.freshness && e.freshness.state !== 'no_policy' && <><dt className="text-fg-4">freshness</dt><dd title={e.freshness.explanation} className="font-mono text-fg-3">{e.freshness.state === 'current' ? `current · re-check ${fmtDate(e.freshness.due_at)}` : <FreshnessBadge freshness={e.freshness} />}</dd></>}
                {e.supersession && <><dt className="text-fg-4">status</dt><dd><SupersededTag supersession={e.supersession} /></dd></>}
              </dl>
            </Link>
            {e.id === focusId && (
              <div className="fade-in mt-1 space-y-2 rounded-md border border-line bg-ink p-3">
                {e.links.map((l) => (
                  <div key={l.claim.id} className="text-xs">
                    <div className="flex items-center gap-2"><RelationTag relation={l.relation} /><EntityLink id={l.claim.id} label="Claim" showTitle={false} /></div>
                    <div className="mt-1 text-fg-2">{l.claim.text}</div>
                    <div className="mt-1 text-2xs text-fg-3">{l.rationale}</div>
                    <div className="mt-1.5 flex flex-wrap gap-2">{l.decisions.map((d) => (
                      <span key={d.id} className={cx('inline-flex items-center gap-1.5', d.id === from && 'rounded bg-accent-dim px-1')}><span className="text-2xs text-fg-4">informs</span><EntityLink id={d.id} label="Decision" showTitle={false} /><StatusBadge status={d.status} size="xs" /></span>
                    ))}</div>
                  </div>
                ))}
              </div>
            )}
          </li>
        ))}
      </ul>
    </aside>
  )
}

export default function SourcesPage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const focusId = params.get('ev')
  const from = params.get('from')
  const list = useSources()
  const { data, isLoading, error } = useSource(id)
  if (!id && list.data?.length) return <Navigate to={sourceHref(list.data[0].id, undefined, from)} replace />
  const focus = data?.evidence.find((e) => e.id === focusId)
  return (
    <div className="flex h-full">
      <aside className="flex w-[240px] shrink-0 flex-col border-r border-line bg-s1 2xl:w-[280px]" aria-label="Sources">
        <div className="border-b border-line px-4 py-3">
          <div className="text-sm font-semibold text-fg">Sources</div>
          <p className="mt-0.5 text-2xs text-fg-3">Original documents. Evidence excerpts are anchored to exact lines and verified by content hash.</p>
        </div>
        {list.error && <ErrorState error={list.error} className="m-3" />}
        <ul className="flex-1 overflow-y-auto">
          {list.data?.map((s) => (
            <li key={s.id}>
              <Link to={sourceHref(s.id, undefined, from)} aria-current={s.id === id ? 'page' : undefined}
                className={cx('relative block border-b border-line px-4 py-2.5', s.id === id ? 'bg-s3' : 'hover:bg-s2')}>
                {s.id === id && <span className="absolute inset-y-0 left-0 w-0.5 bg-accent" />}
                <div className="flex items-center justify-between"><span className="font-mono text-2xs uppercase text-fg-3">{KIND_LABEL[s.kind] ?? s.kind}</span><span className="font-mono text-2xs text-fg-4">{fmtDate(s.published_at)}</span></div>
                <div className={cx('mt-0.5 text-sm leading-snug', s.id === id ? 'text-fg' : 'text-fg-2')}>{s.title}</div>
                <div className="mt-1 text-2xs text-fg-4">{s.evidence_count} evidence · informs {s.decision_ids.join(', ') || '—'}</div>
                {s.freshness && (s.freshness.stale + s.freshness.due_soon + s.freshness.superseded + s.freshness.unknown) > 0 && (
                  <div className="mt-1 flex flex-wrap gap-x-2.5 font-mono text-2xs" title="Evidence from this source, by age policy and explicit replacement">
                    {s.freshness.stale > 0 && <span className="text-warn">{s.freshness.stale} stale</span>}
                    {s.freshness.due_soon > 0 && <span className="text-fg-3">{s.freshness.due_soon} re-check due</span>}
                    {s.freshness.superseded > 0 && <span className="text-contest">{s.freshness.superseded} superseded</span>}
                    {s.freshness.unknown > 0 && <span className="text-fg-3">{s.freshness.unknown} age unknown</span>}
                  </div>
                )}
              </Link>
            </li>
          ))}
        </ul>
      </aside>
      {isLoading && <div className="flex-1"><Skeleton rows={8} /></div>}
      {error && <div className="flex-1"><ErrorState error={error} /></div>}
      {data && (
        <>
          <div className="flex min-w-0 flex-1 flex-col">
            {from && (
              <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line bg-s2 px-6 py-2 text-xs text-fg-3">
                <Link to={`/decisions/${from}`} className="inline-flex items-center gap-1.5 text-fg-2 hover:text-accent"><CornerUpLeft size={12} /> Back to <span className="font-mono">{from}</span></Link>
                <span className="text-fg-4">/</span>
                {focus ? <>
                  <span>evidence <span className="font-mono text-fg-2">{focus.id}</span></span><span className="text-fg-4">/</span>
                  <span className="font-mono text-accent">{focus.anchor}</span>
                  <span className="min-w-0 flex-1 truncate text-fg-3" title={focus.excerpt}>“{focus.excerpt}”</span>
                </> : <span>{data.source.title}</span>}
              </nav>
            )}
            <header className="flex items-center gap-4 border-b border-line px-6 py-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2"><EntityLink id={data.source.id} label="Source" showTitle={false} /><span className="font-mono text-2xs uppercase text-fg-3">{KIND_LABEL[data.source.kind] ?? data.source.kind}</span></div>
                <div className="mt-0.5 truncate text-md font-medium text-fg">{data.source.title}</div>
                <div className="text-2xs text-fg-3">{data.source.author} · published {fmtDate(data.source.published_at)} · <span className="font-mono">{data.source.path}</span> · {data.source.line_count} lines</div>
              </div>
              <div className="ml-auto shrink-0 text-right">
                {data.integrity === 'verified' ? (
                  <span className="inline-flex items-center gap-1.5 text-xs text-ok"><ShieldCheck size={13} /> Content hash verified</span>
                ) : (
                  <span className="inline-flex items-center gap-1.5 text-xs text-bad"><FileWarning size={13} /> {data.integrity === 'missing' ? 'Source file missing' : 'File changed since ingestion'}</span>
                )}
                <div className="mt-0.5 font-mono text-2xs text-fg-4">sha256 {data.source.content_hash.slice(0, 16)}…</div>
              </div>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto">
              {data.lines.length ? <Reader detail={data} focusId={focusId} from={from} /> : <Empty title="Source content unavailable">The file referenced by this source could not be read from disk.</Empty>}
            </div>
          </div>
          <EvidencePanel detail={data} focusId={focusId} from={from} />
        </>
      )}
    </div>
  )
}
