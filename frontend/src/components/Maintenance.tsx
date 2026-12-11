import { ArrowDown, Clock, History, LoaderCircle, Replace } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import {
  useStewardship, useSupersedeEvidence, type DecisionDetail, type EvidenceConcern, type EvidenceSupersession, type Freshness,
  type Lineage, type ReviewEvent, type Stewardship,
} from '../api'
import { useReviewer } from './reviewer'
import { useToast } from './toast'
import { Button, EntityLink, Mono, SectionHeader, StatusBadge, cx, fmtDate } from './ui'

// ---------------------------------------------------------------- badges
/** Age only. Shown when a policy says the evidence is due for, or past, a re-check. */
export function FreshnessBadge({ freshness }: { freshness?: Freshness | null }) {
  if (!freshness || (freshness.state !== 'stale' && freshness.state !== 'due_soon')) return null
  const stale = freshness.state === 'stale'
  return (
    <span className={cx('inline-flex shrink-0 items-center gap-1 whitespace-nowrap font-mono text-2xs', stale ? 'text-warn' : 'text-fg-3')} title={freshness.explanation}>
      <Clock size={10} /> {stale ? `stale · ${freshness.age_days}d old` : `re-check due ${fmtDate(freshness.due_at)}`}
    </span>
  )
}

/** Explicitly replaced by newer evidence. Distinct from stale (age) and from contradicted (challenged). */
export function SupersededTag({ supersession }: { supersession?: EvidenceSupersession | null }) {
  if (!supersession) return null
  return (
    <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap font-mono text-2xs text-contest"
      title={`Marked superseded by ${supersession.superseded_by} on ${fmtDate(supersession.superseded_at)}: ${supersession.reason}`}>
      <Replace size={10} /> superseded{supersession.replacement_id ? ` by ${supersession.replacement_id}` : ''}
    </span>
  )
}

const SCHEDULE: Record<NonNullable<Stewardship['schedule']>, { label: string; tone: string }> = {
  scheduled: { label: 'scheduled', tone: 'text-fg-3' },
  due_soon: { label: 'due soon', tone: 'text-warn' },
  overdue: { label: 'overdue', tone: 'text-bad' },
  done: { label: 'assessed since', tone: 'text-ok' },
}

// ---------------------------------------------------------------- decision header
export function StewardshipFields({ detail }: { detail: DecisionDetail }) {
  const s = detail.stewardship
  const terminal = detail.decision.status === 'superseded' || detail.decision.status === 'rejected'
  return (
    <>
      <div><dt className="text-fg-4">Owner <span className="text-fg-4/70">· accountable</span></dt><dd className="mt-0.5 text-fg-2">{s.owner ?? <span className="text-fg-4">No owner</span>}</dd></div>
      <div><dt className="text-fg-4" title="Actor on the decision's first recorded event">Created by</dt><dd className="mt-0.5 text-fg-2">{s.created_by ?? <span className="text-fg-4" title="The original author is not reliably recorded">Unknown</span>}</dd></div>
      <div><dt className="text-fg-4" title="Latest status change or reaffirmation by a person">Last assessed</dt>
        <dd className="mt-0.5 text-fg-2">{s.last_assessed ? <><span className="font-mono">{fmtDate(s.last_assessed.effective_at)}</span> <span className="text-fg-3">· {s.last_assessed.actor}</span></> : <span className="text-fg-4">Not since creation</span>}</dd></div>
      {!terminal && (
        <div><dt className="text-fg-4">Next review</dt>
          <dd className="mt-0.5 text-fg-2">{s.next_review_at ? <><span className="font-mono">{fmtDate(s.next_review_at)}</span> {s.schedule && <span className={cx('font-mono text-2xs', SCHEDULE[s.schedule].tone)}>· {SCHEDULE[s.schedule].label}</span>}</> : <span className="text-fg-4">Not scheduled</span>}</dd></div>
      )}
    </>
  )
}

// ---------------------------------------------------------------- concerns
const CONCERN_LABEL: Record<EvidenceConcern['kind'], string> = {
  stale: 'Stale', due_soon: 'Re-check due soon', superseded: 'Superseded', unverified: 'Unverified',
}

/** Decision-level roll-up: which supporting evidence is responsible, and why. Never changes the status. */
export function EvidenceConcerns({ concerns, compact }: { concerns: EvidenceConcern[]; compact?: boolean }) {
  const shown = concerns.filter((c) => c.kind !== 'unverified')
  const unverified = concerns.filter((c) => c.kind === 'unverified')
  if (!shown.length && (compact || !unverified.length)) return null
  return (
    <div className={cx('rounded-md border px-4 py-3', shown.some((c) => c.needs_review) ? 'border-warn/40 bg-warn/5' : 'border-line bg-s2')}>
      {shown.length > 0 && (
        <>
          <div className="flex items-center gap-2 text-sm text-fg"><Clock size={14} className="text-warn" /> Supporting evidence may need a re-check</div>
          <ul className="mt-2 space-y-1.5">
            {shown.map((c) => (
              <li key={`${c.evidence_id}-${c.kind}`} className="flex flex-wrap items-baseline gap-x-2 text-xs">
                <EntityLink id={c.evidence_id} label="Evidence" showTitle={false} />
                <span className={cx('font-mono text-2xs', c.kind === 'superseded' ? 'text-contest' : 'text-warn')}>{CONCERN_LABEL[c.kind]}</span>
                {!c.needs_review && <span className="font-mono text-2xs text-fg-4" title="The decision was assessed after this concern arose">· considered at last assessment</span>}
                <span className="basis-full pl-5 text-fg-3">{c.explanation}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-2xs text-fg-4">Age is not reliability: old evidence can still hold. The decision's status does not change; re-check the evidence, then reaffirm or reconsider.</p>
        </>
      )}
      {!compact && unverified.length > 0 && (
        <p className={cx('text-2xs text-fg-3', shown.length > 0 && 'mt-2 border-t border-line pt-2')}>
          Not yet verified against its source: <span className="font-mono text-fg-2">{unverified.map((c) => c.evidence_id).join(', ')}</span>.
        </p>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- lineage
export function LineageView({ lineage, current }: { lineage: Lineage; current: string }) {
  if (lineage.decisions.length < 2 && !lineage.pending.length) return null
  const byOlder = new Map(lineage.transitions.map((t) => [t.to, t]))
  return (
    <section aria-labelledby="lineage-chain">
      <SectionHeader id="lineage-chain" title="Decision lineage" count={lineage.decisions.length} />
      <p className="mb-2 text-2xs text-fg-4">Oldest first. Only approved supersessions form the chain; pending proposals are listed below it and replace nothing yet.</p>
      <ol className="space-y-0">
        {lineage.decisions.map((d) => {
          const next = byOlder.get(d.id)
          const support = d.evidence.filter((e) => e.relation === 'SUPPORTS').length
          return (
            <li key={d.id}>
              <div className={cx('rounded-md border px-4 py-2.5', d.id === current ? 'border-accent/50 bg-s2' : 'border-line bg-s1')}>
                <div className="flex flex-wrap items-center gap-2">
                  <EntityLink id={d.id} label="Decision" title={d.title} className="text-sm" />
                  <StatusBadge status={d.status} size="xs" />
                  {d.id === current && <span className="text-2xs text-accent">this decision</span>}
                </div>
                <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-2xs text-fg-3">
                  <span>created {fmtDate(d.created_at)}</span>
                  {d.components.length > 0 && <span>affects {d.components.map((c) => c.name).join(', ')}</span>}
                  <span title={d.evidence.map((e) => `${e.id} ${e.relation}`).join('\n')}>evidence: {support} supporting, {d.evidence.length - support} challenging</span>
                  {d.open_issues.length > 0 && <span className={d.status === 'superseded' ? 'text-bad' : undefined}>open work: <span className="font-mono">{d.open_issues.join(', ')}</span></span>}
                </div>
              </div>
              {next && (
                <div className="ml-4 flex gap-3 border-l border-line py-2 pl-4 text-xs">
                  <ArrowDown size={13} className="mt-0.5 shrink-0 text-fg-4" />
                  <div className="min-w-0">
                    <div className="text-fg-2">Superseded by <Mono>{next.from}</Mono> on <Mono>{fmtDate(next.decided_at)}</Mono>{next.decided_by && <span className="text-fg-3"> · approved by {next.decided_by}</span>}</div>
                    {next.rationale && <div className="text-fg-3"><span className="text-fg-4">Why proposed:</span> {next.rationale}</div>}
                    {next.decision_reason && <div className="text-fg-3"><span className="text-fg-4">Why approved:</span> {next.decision_reason}</div>}
                  </div>
                </div>
              )}
            </li>
          )
        })}
      </ol>
      {lineage.pending.map((p) => (
        <div key={`${p.from}-${p.to}`} className="mt-2 rounded-md border border-dashed border-warn/45 px-4 py-2 text-xs text-fg-2">
          <EntityLink id={p.from} label="Decision" showTitle={false} /> proposes to supersede <EntityLink id={p.to} label="Decision" showTitle={false} /> (proposed {fmtDate(p.proposed_at)}, <span className="text-warn">not approved</span>). {p.rationale && <span className="text-fg-3">{p.rationale}</span>}
        </div>
      ))}
    </section>
  )
}

// ---------------------------------------------------------------- review events
/** One-line description of a review event of any kind, for history lists. */
export function reviewEventSummary(e: ReviewEvent): { tag: string; body: ReactNode } {
  if (e.kind === 'supersession') return { tag: `${e.from_state ? `${e.from_state} → ` : ''}${e.to_state}`, body: <><EntityLink id={e.edge_from!} label="Decision" showTitle={false} /><span className="font-mono text-2xs text-fg-3">─SUPERSEDES→</span><EntityLink id={e.edge_to!} label="Decision" showTitle={false} /></> }
  if (e.kind === 'metadata_change') return { tag: `${e.field} changed`, body: <span className="text-fg-3"><span className="font-mono text-2xs">{e.field}</span>: {fmtValue(e.previous_value)} → <span className="text-fg-2">{fmtValue(e.new_value)}</span></span> }
  if (e.kind === 'evidence_supersession') return { tag: 'evidence superseded', body: <><EntityLink id={e.evidence_id!} label="Evidence" showTitle={false} />{e.replacement_id && <><span className="text-fg-3">replaced by</span><EntityLink id={e.replacement_id} label="Evidence" showTitle={false} /></>}</> }
  return { tag: 'acknowledged', body: <EntityLink id={e.evidence_id!} label="Evidence" showTitle={false} /> }
}
const fmtValue = (v?: string | null) => (!v ? 'none' : /^\d{4}-\d{2}-\d{2}T/.test(v) ? fmtDate(v) : v)

// ---------------------------------------------------------------- dialogs
function Dialog({ title, subtitle, children, footer, onClose, busy }: { title: string; subtitle: string; children: ReactNode; footer: ReactNode; onClose: () => void; busy: boolean }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !busy) onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, busy])
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60" onMouseDown={() => !busy && onClose()}>
      <div role="dialog" aria-modal="true" aria-label={title} onMouseDown={(e) => e.stopPropagation()}
        className="fade-in max-h-[90vh] w-[520px] overflow-y-auto rounded-lg border border-line-strong bg-s2 shadow-2xl">
        <div className="border-b border-line px-5 pt-4 pb-3">
          <h2 className="text-md font-semibold text-fg">{title}</h2>
          <p className="mt-0.5 text-xs text-fg-3">{subtitle}</p>
        </div>
        <div className="space-y-4 px-5 py-4">{children}</div>
        <div className="flex justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>
      </div>
    </div>
  )
}

const input = 'mt-1 h-8 w-full rounded-md border border-line-strong bg-ink px-2 text-sm text-fg outline-none focus:border-accent'

export function StewardshipDialog({ detail, onClose }: { detail: DecisionDetail; onClose: () => void }) {
  const d = detail.decision
  const s = detail.stewardship
  const terminal = d.status === 'superseded' || d.status === 'rejected'
  const [reviewer] = useReviewer()
  const [actor, setActor] = useState(reviewer)
  const [owner, setOwner] = useState(s.owner ?? '')
  const [date, setDate] = useState(s.next_review_at?.slice(0, 10) ?? '')
  const [reason, setReason] = useState('')
  const m = useStewardship()
  const toast = useToast()
  const ownerChanged = owner.trim() !== (s.owner ?? '') && owner.trim().length >= 2
  const dateChanged = !terminal && date !== (s.next_review_at?.slice(0, 10) ?? '')
  const valid = actor.trim().length >= 2 && (ownerChanged || dateChanged)
  const submit = async () => {
    try {
      const res = await m.mutateAsync({ decisionId: d.id, actor: actor.trim(), reason: reason.trim() || undefined,
        ...(ownerChanged ? { owner: owner.trim() } : {}), ...(dateChanged ? { next_review_at: date || null } : {}) })
      toast({ tone: 'ok', title: `Updated ${d.id}`, body: `${res.review_events.length} change${res.review_events.length > 1 ? 's' : ''} recorded (${res.review_events.map((e) => e.id).join(', ')}).` })
      onClose()
    } catch { /* rendered below */ }
  }
  return (
    <Dialog title={`Owner and review date · ${d.id}`} subtitle={d.title} onClose={onClose} busy={m.isPending}
      footer={<><Button variant="ghost" onClick={onClose} disabled={m.isPending}>Cancel</Button>
        <Button variant="primary" onClick={submit} disabled={!valid || m.isPending}>{m.isPending && <LoaderCircle size={13} className="animate-spin" />} Save</Button></>}>
      <p className="text-xs leading-relaxed text-fg-2">The owner is accountable for keeping this decision current; this is separate from who created it ({s.created_by ?? 'unknown'}). A review date only puts the decision in the review queue when it comes due. Neither changes the decision's status.</p>
      <div className="grid grid-cols-2 gap-3">
        <label className="text-xs text-fg-2">Owner<input value={owner} onChange={(e) => setOwner(e.target.value)} placeholder="Person or role" className={input} /></label>
        <label className="text-xs text-fg-2">Next review {terminal && <span className="text-fg-4">(not in force)</span>}
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} disabled={terminal} className={cx(input, 'disabled:opacity-40')} />
        </label>
      </div>
      <div className="grid grid-cols-[1fr_2fr] gap-3">
        <label className="text-xs text-fg-2">Changed by<input value={actor} onChange={(e) => setActor(e.target.value)} className={input} /></label>
        <label className="text-xs text-fg-2">Reason <span className="text-fg-4">(optional)</span><input value={reason} onChange={(e) => setReason(e.target.value)} placeholder="e.g. handover after re-org" className={input} /></label>
      </div>
      <p className="flex items-center gap-1.5 text-2xs text-fg-3"><History size={11} /> Each changed field is recorded with its previous and new value.</p>
      {m.error && <div role="alert" className="rounded-md border border-bad/40 px-3 py-2 text-xs text-bad">{m.error.message}</div>}
    </Dialog>
  )
}

export function SupersedeEvidenceDialog({ evidenceId, excerpt, onClose }: { evidenceId: string; excerpt: string; onClose: () => void }) {
  const [reviewer] = useReviewer()
  const [actor, setActor] = useState(reviewer)
  const [replacement, setReplacement] = useState('')
  const [reason, setReason] = useState('')
  const m = useSupersedeEvidence()
  const toast = useToast()
  const valid = actor.trim().length >= 2 && reason.trim().length >= 5
  const submit = async () => {
    try {
      const res = await m.mutateAsync({ evidenceId, actor: actor.trim(), reason: reason.trim(), replacement_id: replacement.trim() || undefined })
      toast({ tone: 'ok', title: `${evidenceId} marked superseded`, body: `Recorded as ${res.review_events.map((e) => e.id).join(', ')}.` })
      onClose()
    } catch { /* rendered below */ }
  }
  return (
    <Dialog title={`Mark ${evidenceId} as superseded`} subtitle={`“${excerpt.slice(0, 140)}${excerpt.length > 140 ? '…' : ''}”`} onClose={onClose} busy={m.isPending}
      footer={<><Button variant="ghost" onClick={onClose} disabled={m.isPending}>Cancel</Button>
        <Button variant="primary" onClick={submit} disabled={!valid || m.isPending}>{m.isPending && <LoaderCircle size={13} className="animate-spin" />} Mark superseded</Button></>}>
      <p className="text-xs leading-relaxed text-fg-2"><span className="font-semibold text-fg">Superseded</span> means newer evidence explicitly replaces this one. It is not the same as stale (old), contradicted (challenged by other evidence) or unverified. The evidence and its links stay on record; decisions it supports are flagged for re-check, and their status does not change.</p>
      <div className="grid grid-cols-2 gap-3">
        <label className="text-xs text-fg-2">Recorded by<input value={actor} onChange={(e) => setActor(e.target.value)} className={input} /></label>
        <label className="text-xs text-fg-2">Replacement evidence <span className="text-fg-4">(optional ID)</span><input value={replacement} onChange={(e) => setReplacement(e.target.value)} placeholder="e.g. EV-06" className={cx(input, 'font-mono')} /></label>
      </div>
      <label className="block text-xs text-fg-2">Reason <span className="text-fg-4">(required)</span>
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="What replaced it, and why?"
          className="mt-1 w-full resize-none rounded-md border border-line-strong bg-ink px-2 py-1.5 text-sm text-fg outline-none placeholder:text-fg-4 focus:border-accent" />
      </label>
      {m.error && <div role="alert" className="rounded-md border border-bad/40 px-3 py-2 text-xs text-bad">{m.error.message}</div>}
    </Dialog>
  )
}

