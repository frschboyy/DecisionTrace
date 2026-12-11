import { CalendarClock, ChevronLeft, ChevronRight, Info, RotateCcw } from 'lucide-react'
import { useMemo } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useTimeline, type Status, type Timeline } from '../api'
import {
  Button, EntityLink, ErrorState, Mono, SectionHeader, Skeleton, STATUS, StateText, StatusBadge, cx, fmtDate, fmtDateTime,
} from '../components/ui'
import { ActorName, reviewEventSummary } from '../components/Maintenance'

const DAY = 86_400_000
const toDay = (iso?: string | null) => (iso ?? '').slice(0, 10)

/** Swimlanes: one row per decision, state segments drawn from its events. */
function Lanes({ data, asOf, onPick, highlight }: { data: Timeline; asOf: string | null; onPick: (day: string) => void; highlight: string | null }) {
  const { start, end, lanes } = useMemo(() => {
    const dated = data.events.filter((e): e is typeof e & { effective_at: string } => !!e.effective_at)  // undatable events cannot be placed on a timeline
    const times = dated.map((e) => Date.parse(e.effective_at))
    const start = Math.min(...times) - 20 * DAY
    const end = Math.max(Date.now(), ...times) + 10 * DAY
    const byDec = new Map<string, Timeline['events']>()
    dated.forEach((e) => byDec.set(e.decision_id, [...(byDec.get(e.decision_id) ?? []), e]))
    const lanes = data.decisions.map((d) => {
      const evs = byDec.get(d.decision_id) ?? []
      const segs = evs.map((e, i) => ({ from: Date.parse(e.effective_at!), to: i + 1 < evs.length ? Date.parse(evs[i + 1].effective_at!) : end, state: e.to_state, ev: e }))
      return { d, segs }
    })
    return { start, end, lanes }
  }, [data])
  const pct = (t: number) => ((t - start) / (end - start)) * 100
  const months: number[] = []
  const m = new Date(start); m.setUTCDate(1); m.setUTCHours(0, 0, 0, 0); m.setUTCMonth(m.getUTCMonth() + 1)
  for (; m.getTime() < end; m.setUTCMonth(m.getUTCMonth() + 1)) months.push(m.getTime())
  const asOfT = asOf ? Date.parse(asOf) : null
  const pick = (e: React.MouseEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const t = start + ((e.clientX - r.left) / r.width) * (end - start)
    onPick(new Date(t).toISOString().slice(0, 10))
  }
  return (
    <div className="rounded-lg border border-line bg-s1">
      <div className="grid grid-cols-[260px_1fr]">
        <div className="border-r border-b border-line px-4 py-2 text-2xs uppercase tracking-[0.08em] text-fg-4">Decision</div>
        <div className="relative h-8 border-b border-line">
          {months.map((t) => {
            const d = new Date(t)
            return (
              <span key={t} className="absolute top-0 bottom-0 border-l border-line/70 pl-1 pt-2 font-mono text-[9.5px] text-fg-4" style={{ left: `${pct(t)}%` }}>
                {d.getUTCMonth() === 0 ? d.getUTCFullYear() : ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'][d.getUTCMonth()]}
              </span>
            )
          })}
        </div>
        {lanes.map(({ d, segs }) => (
          <div key={d.decision_id} className="contents">
            <div className={cx('flex h-11 items-center gap-2 border-r border-b border-line px-4 last:border-b-0', highlight === d.decision_id && 'bg-s3')}>
              <EntityLink id={d.decision_id} label="Decision" title={d.title} className="min-w-0 text-xs" />
            </div>
            <div className={cx('relative h-11 cursor-crosshair border-b border-line', highlight === d.decision_id && 'bg-s3')} onClick={pick} title="Click to see decision status as of this date">
              {months.map((t) => <span key={t} className="absolute top-0 bottom-0 border-l border-line/40" style={{ left: `${pct(t)}%` }} />)}
              {segs.map((s) => {
                const color = STATUS[s.state as Status].color
                return (
                  <div key={s.ev.id} className={cx('absolute top-3 h-5 rounded-[3px] border', s.state === 'contested' && 'hatch', s.state === 'proposed' && 'border-dashed')}
                    style={{ left: `${pct(s.from)}%`, width: `${Math.max(pct(s.to) - pct(s.from), 0.4)}%`, borderColor: `color-mix(in srgb, ${color} 55%, transparent)`, background: s.state === 'contested' ? undefined : `color-mix(in srgb, ${color} ${s.state === 'superseded' ? 10 : 18}%, transparent)` }}
                    title={`${STATUS[s.state as Status].label} from ${fmtDate(s.ev.effective_at)} — ${s.ev.actor}: ${s.ev.reason}`}>
                    <span className="absolute top-1/2 left-0 size-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full" style={{ background: color }} />
                  </div>
                )
              })}
            </div>
          </div>
        ))}
      </div>
      {asOfT && (
        <div className="pointer-events-none relative ml-[260px]">
          <span className="absolute bottom-0 w-px bg-accent" style={{ left: `${pct(asOfT)}%`, height: `${lanes.length * 44 + 32}px` }} />
          <span className="absolute -translate-x-1/2 rounded bg-accent px-1.5 py-px font-mono text-[10px] font-semibold text-ink" style={{ left: `${pct(asOfT)}%`, bottom: `${lanes.length * 44 + 30}px` }}>{fmtDate(asOf)}</span>
        </div>
      )}
    </div>
  )
}

export default function HistoryPage() {
  const [params, setParams] = useSearchParams()
  const asOfParam = params.get('as_of') ?? undefined
  const highlight = params.get('decision')
  const { data, isLoading, error, isFetching } = useTimeline(asOfParam)
  const setAsOf = (v: string | null) => { const p = new URLSearchParams(params); if (v) p.set('as_of', v); else p.delete('as_of'); setParams(p, { replace: true }) }
  // Every date with a recorded change (status or supersession), oldest first: nothing older is hidden.
  const keyDates = useMemo(() => [...new Set([...(data?.events ?? []), ...(data?.review_events ?? [])].map((e) => toDay(e.effective_at)).filter(Boolean))].sort(), [data])
  const current = asOfParam ? keyDates.findIndex((d) => d >= asOfParam) : keyDates.length
  const step = (dir: -1 | 1) => {
    const i = dir < 0 ? (asOfParam ? keyDates.filter((d) => d < asOfParam).length - 1 : keyDates.length - 1) : (asOfParam ? keyDates.findIndex((d) => d > asOfParam) : -1)
    if (i >= 0 && i < keyDates.length) setAsOf(keyDates[i]); else if (dir > 0) setAsOf(null)
  }

  return (
    <div className="h-full overflow-y-auto">
      <header className="border-b border-line px-8 pt-6 pb-5">
        <div className="mb-1.5 text-xs text-fg-3">History</div>
        <div className="flex items-end justify-between gap-6">
          <div>
            <h1 className="text-xl font-semibold tracking-[-0.01em] text-fg">Decision status over time</h1>
            <p className="mt-1 max-w-2xl text-sm text-fg-3">Decision status as of a date is reconstructed from append-only state events: the latest event effective on or before that date. Current status is never used.</p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <label className="flex items-center gap-2 text-xs text-fg-3"><CalendarClock size={14} /> As of
              <input type="date" value={asOfParam ?? ''} onChange={(e) => setAsOf(e.target.value || null)} aria-label="As-of date"
                className="h-8 rounded-md border border-line-strong bg-s2 px-2 font-mono text-sm text-fg outline-none [color-scheme:dark] focus:border-accent" />
            </label>
            <Button size="sm" variant="ghost" onClick={() => step(-1)} disabled={current === 0} aria-label="Previous recorded change"><ChevronLeft size={13} /></Button>
            <Button size="sm" variant="ghost" onClick={() => step(1)} disabled={!asOfParam} aria-label="Next recorded change"><ChevronRight size={13} /></Button>
            <Button size="sm" variant="ghost" onClick={() => setAsOf(null)} disabled={!asOfParam}><RotateCcw size={12} /> Now</Button>
          </div>
        </div>
        {keyDates.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-1.5 text-2xs">
            <span className="text-fg-4">Jump to a recorded change ({keyDates.length}):</span>
            {keyDates.map((d) => (
              <button key={d} onClick={() => setAsOf(d)} aria-pressed={asOfParam === d}
                className={cx('rounded border px-1.5 py-0.5 font-mono', asOfParam === d ? 'border-accent text-accent' : 'border-line text-fg-3 hover:border-line-strong hover:text-fg-2')}>{fmtDate(d)}</button>
            ))}
          </div>
        )}
        <p className="mt-3 flex max-w-4xl items-start gap-2 rounded-md border border-line bg-s2 px-3 py-2 text-2xs leading-relaxed text-fg-3">
          <Info size={12} className="mt-px shrink-0 text-fg-4" />
          <span><span className="text-fg-2">What this view reconstructs:</span> each decision's status, and which challenging evidence the team had, as of the chosen date. Evidence counts use its <span className="font-mono">recorded_at</span> (when the team had it), not <span className="font-mono">observed_at</span> (when it happened). <span className="text-fg-2">What it does not:</span> claims, relationships, issues and PRs are not versioned, so other screens always show the current graph. This is not a full historical snapshot.</span>
        </p>
      </header>
      {isLoading && <Skeleton rows={6} />}
      {error && <ErrorState error={error} />}
      {data && (
        <div className={cx('space-y-7 px-8 py-6 transition-opacity', isFetching && 'opacity-70')}>
          <Lanes data={data} asOf={data.as_of} onPick={setAsOf} highlight={highlight} />
          <div className="space-y-7">
            <section aria-labelledby="state">
              <SectionHeader id="state" title={data.as_of ? `Decision status as of ${fmtDate(data.as_of)}` : 'Current decision status'} />
              <div className="mt-1 overflow-hidden rounded-lg border border-line">
                <table className="w-full text-sm">
                  <thead className="bg-s1 text-left text-2xs uppercase tracking-[0.08em] text-fg-4">
                    <tr><th className="px-3 py-2 font-medium">Decision</th><th className="px-3 py-2 font-medium">State then</th><th className="px-3 py-2 font-medium">Since</th><th className="px-3 py-2 font-medium">Now</th></tr>
                  </thead>
                  <tbody className="divide-y divide-line">
                    {data.decisions.map((d) => {
                      const changed = data.as_of && d.state !== d.current_status
                      return (
                        <tr key={d.decision_id} className={cx(highlight === d.decision_id ? 'bg-s3' : 'bg-s2/40')}>
                          <td className="px-3 py-2.5"><EntityLink id={d.decision_id} label="Decision" showTitle={false} /><div className="mt-0.5 max-w-[200px] truncate text-xs text-fg-3">{d.title}</div></td>
                          <td className="px-3 py-2.5">{d.state ? <StatusBadge status={d.state} size="xs" /> : <span className="text-xs text-fg-4">did not exist yet</span>}
                            {d.contradictions_known > 0 && <div className="mt-1 font-mono text-2xs whitespace-nowrap text-bad" title={`Challenging evidence recorded by then: ${d.challenges_known.join(', ')}`}>{d.contradictions_known} contradiction{d.contradictions_known > 1 ? 's' : ''} known then</div>}</td>
                          <td className="px-3 py-2.5 whitespace-nowrap"><Mono className="text-2xs">{d.since ? fmtDate(d.since) : '—'}</Mono></td>
                          <td className="px-3 py-2.5">{changed ? <span className="text-xs"><StateText status={d.current_status} /><div className="text-2xs text-fg-4">changed since</div></span> : <span className="text-2xs text-fg-4">{data.as_of ? 'unchanged' : <StatusBadge status={d.current_status} size="xs" />}</span>}</td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            </section>
            <section aria-labelledby="log">
              <SectionHeader id="log" title="Status events" count={data.events.length}>
                <span className="font-mono text-2xs text-fg-4">append-only</span>
              </SectionHeader>
              <div className="mt-1 overflow-hidden rounded-lg border border-line">
              <div className="grid grid-cols-[72px_170px_minmax(0,1.3fr)_minmax(0,1.2fr)_164px] gap-4 bg-s1 px-3 py-2 text-left text-2xs uppercase tracking-[0.08em] text-fg-4">
                <span>Event</span><span>Status</span><span>What changed</span><span>Who and why</span><span>When</span>
              </div>
              <ol className="divide-y divide-line">
                {[...data.events].reverse().map((e, i, arr) => {
                  const marker = data.as_of && !e.after_as_of && (i === 0 || arr[i - 1].after_as_of)
                  return (
                    <li key={e.id}>
                      {marker && (
                        <div className="flex items-center gap-2 bg-s1 px-3 py-1 font-mono text-2xs text-accent"><span className="h-px flex-1 bg-accent/50" />as of {fmtDate(data.as_of)}<span className="h-px flex-1 bg-accent/50" /></div>
                      )}
                      <div className={cx('grid grid-cols-[72px_170px_minmax(0,1.3fr)_minmax(0,1.2fr)_164px] items-start gap-4 px-3 py-2.5', e.after_as_of ? 'opacity-35' : 'hover:bg-s2', highlight === e.decision_id && !e.after_as_of && 'bg-s2')}>
                        <Mono className="pt-0.5 text-2xs">{e.id}</Mono>
                        <div><StatusBadge status={e.to_state} size="xs" /></div>
                        <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs"><EntityLink id={e.decision_id} label="Decision" showTitle={false} />
                          <span className="text-fg-3">{e.from_state ? `${STATUS[e.from_state].label} → ${STATUS[e.to_state].label}` : 'created'}</span>
                        </div>
                        <div className="min-w-0 text-xs text-fg-2"><ActorName e={e} />{e.origin === 'review' && <span className="text-accent"> · review action</span>}{e.reason && <div className="text-fg-3">{e.reason}</div>}</div>
                        <span className="font-mono text-2xs whitespace-nowrap text-fg-4">{fmtDateTime(e.effective_at)}</span>
                      </div>
                    </li>
                  )
                })}
              </ol>
              </div>
            </section>
          </div>
          {data.review_events.length > 0 && (
            <section aria-labelledby="review-log">
              <SectionHeader id="review-log" title="Review events" count={data.review_events.length}>
                <span className="text-2xs text-fg-4">supersessions, acknowledgements, evidence and ownership changes · append-only</span>
              </SectionHeader>
              <div className="mt-1 overflow-hidden rounded-lg border border-line">
                <div className="grid grid-cols-[72px_170px_minmax(0,1.3fr)_minmax(0,1.2fr)_164px] gap-4 bg-s1 px-3 py-2 text-left text-2xs uppercase tracking-[0.08em] text-fg-4">
                  <span>Event</span><span>Kind</span><span>What changed</span><span>Who and why</span><span>When</span>
                </div>
                <ol className="divide-y divide-line">
                  {[...data.review_events].reverse().map((e) => (
                    <li key={e.id} className={cx('grid grid-cols-[72px_170px_minmax(0,1.3fr)_minmax(0,1.2fr)_164px] items-start gap-4 px-3 py-2.5', e.after_as_of ? 'opacity-35' : 'hover:bg-s2')}>
                      <Mono className="pt-0.5 text-2xs">{e.id}</Mono>
                      <span className="font-mono text-2xs text-warn">{reviewEventSummary(e).tag}</span>
                      <div className="flex min-w-0 flex-wrap items-center gap-2 text-xs">
                        {reviewEventSummary(e).body}
                        {e.kind !== 'supersession' && e.decision_ids.length > 0 && <><span className="text-fg-3">for</span>{e.decision_ids.map((id) => <EntityLink key={id} id={id} label="Decision" showTitle={false} />)}</>}
                      </div>
                      <div className="min-w-0 text-xs text-fg-2"><ActorName e={e} />{e.reason && <div className="text-fg-3">{e.reason}</div>}</div>
                      <span className="font-mono text-2xs whitespace-nowrap text-fg-4">{fmtDateTime(e.effective_at)}</span>
                    </li>
                  ))}
                </ol>
              </div>
            </section>
          )}
        </div>
      )}
    </div>
  )
}
