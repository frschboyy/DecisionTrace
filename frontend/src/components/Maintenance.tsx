import { Clock, CornerDownRight, History, LoaderCircle, Replace, TriangleAlert } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import {
  useReplacementCandidates, useRetractSupersession, useStewardship, useSupersedeEvidence, type DecisionDetail, type EvidenceConcern, type EvidenceSupersession, type Freshness,
  type Approver, type Lineage, type LineageTransition, type ReviewEvent, type Stewardship,
} from '../api'
import { useInspector } from './inspector-context'
import { useReviewer } from './reviewer'
import { useToast } from './toast'
import { Button, EntityLink, Mono, SectionHeader, StatusBadge, cx, fmtDate } from './ui'

// ---------------------------------------------------------------- badges
/** Age only. Shown when a policy says the evidence is due for, or past, a re-check. */
export function FreshnessBadge({ freshness }: { freshness?: Freshness | null }) {
  if (freshness?.state === 'unknown') {
    return <span className="inline-flex shrink-0 items-center gap-1 whitespace-nowrap font-mono text-2xs text-fg-3" title={freshness.explanation}><Clock size={10} /> age unknown</span>
  }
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
  due_today: { label: 'due today', tone: 'text-warn' },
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
  stale: 'Stale', due_soon: 'Re-check due soon', superseded: 'Superseded', unverified: 'Unverified', unknown_age: 'Age unknown',
}
const INFO_ONLY = new Set<EvidenceConcern['kind']>(['unverified', 'unknown_age'])

/** Decision-level roll-up: which supporting evidence is responsible, why, and what to do about it.
 *  Never changes the status. Unverified and unknown-age evidence is listed, but is not a re-check request. */
export function EvidenceConcerns({ concerns, compact }: { concerns: EvidenceConcern[]; compact?: boolean }) {
  const { inspect } = useInspector()
  const [superseding, setSuperseding] = useState<string | null>(null)
  const shown = concerns.filter((c) => !INFO_ONLY.has(c.kind))
  const info = concerns.filter((c) => INFO_ONLY.has(c.kind))
  if (!shown.length && (compact || !info.length)) return null
  const byKind = (k: EvidenceConcern['kind']) => info.filter((c) => c.kind === k).map((c) => c.evidence_id).join(', ')
  return (
    <div id="evidence-concerns" className={cx('rounded-md border px-4 py-3', shown.some((c) => c.needs_review) ? 'border-warn/40 bg-warn/5' : 'border-line bg-s2')}>
      {shown.length > 0 && (
        <>
          <div className="flex items-center gap-2 text-sm text-fg"><Clock size={14} className="text-warn" /> Supporting evidence may need a re-check</div>
          <ul className="mt-2 space-y-1.5">
            {shown.map((c) => (
              <li key={`${c.evidence_id}-${c.kind}`} className="flex flex-wrap items-baseline gap-x-2 text-xs">
                <EntityLink id={c.evidence_id} label="Evidence" showTitle={false} />
                <span className={cx('font-mono text-2xs', c.kind === 'superseded' ? 'text-contest' : 'text-warn')}>{CONCERN_LABEL[c.kind]}</span>
                {c.also_stale && <span className="font-mono text-2xs text-warn" title="Also past its freshness interval; superseded and stale are separate facts">Stale</span>}
                {c.policy && <span className="font-mono text-2xs text-fg-4" title="Configured with DECISIONTRACE_FRESHNESS_POLICY">· {c.policy.source_kind} policy: re-check after {c.policy.review_after_days} days</span>}
                {!c.needs_review && <span className="font-mono text-2xs text-fg-4" title="The decision was assessed after this concern arose">· considered at last assessment</span>}
                {!compact && (
                  <span className="ml-auto flex gap-1.5">
                    <Button size="sm" variant="ghost" onClick={() => inspect(c.evidence_id)}>Open evidence</Button>
                    {c.kind !== 'superseded' && <Button size="sm" variant="ghost" onClick={() => setSuperseding(c.evidence_id)}>Mark as superseded…</Button>}
                  </span>
                )}
                <span className="basis-full pl-5 text-fg-3">{c.explanation}</span>
              </li>
            ))}
          </ul>
          <p className="mt-2 text-2xs text-fg-4">Age is not reliability: old evidence can still hold. The decision's status does not change; re-check the evidence, then reaffirm or reconsider.</p>
        </>
      )}
      {!compact && info.length > 0 && (
        <p className={cx('space-x-3 text-2xs text-fg-3', shown.length > 0 && 'mt-2 border-t border-line pt-2')}>
          {byKind('unverified') && <span>Not yet verified against its source: <span className="font-mono text-fg-2">{byKind('unverified')}</span>.</span>}
          {byKind('unknown_age') && <span title="The observation date is missing, unreadable or in the future">Age cannot be judged (no usable observation date): <span className="font-mono text-fg-2">{byKind('unknown_age')}</span>.</span>}
        </p>
      )}
      {superseding && <SupersedeEvidenceDialog evidenceId={superseding} onClose={() => setSuperseding(null)} />}
    </div>
  )
}

// ---------------------------------------------------------------- lineage
const APPROVER_BASIS: Record<Approver['basis'], string> = {
  edge: 'recorded on the supersession',
  review_event: 'from the review event that approved it',
  state_event: 'from the state event that recorded the replacement',
  unknown: 'no record names who approved it',
}

function ApprovedBy({ t }: { t: LineageTransition }) {
  const a = t.approved_by
  if (!a?.name) return <span className="text-fg-3" title={a ? APPROVER_BASIS[a.basis] : undefined}> · approved by <span className="italic">Unknown</span></span>
  return <span className="text-fg-3" title={`${APPROVER_BASIS[a.basis]}${a.event_id ? ` (${a.event_id})` : ''}`}> · approved by {a.name}</span>
}

export function LineageView({ lineage, current }: { lineage: Lineage; current: string }) {
  if (lineage.decisions.length < 2 && !lineage.pending.length && !lineage.rejected?.length && !lineage.integrity.length) return null
  const edge = new Map(lineage.transitions.map((t) => [`${t.from}|${t.to}`, t]))
  return (
    <section aria-labelledby="lineage-chain">
      <SectionHeader id="lineage-chain" title="Decision lineage" count={lineage.decisions.length} />
      <p className="mb-2 text-2xs text-fg-4">Each decision appears after everything it replaced, and names exactly what it replaced, so parallel lines and merges are never read as one chain. Only approved supersessions count; pending proposals are listed below and replace nothing yet.</p>
      {lineage.integrity.map((p) => p.kind === 'truncated' ? (
        <div key={p.kind} className="mb-2 rounded-md border border-line bg-s2 px-3 py-2 text-xs text-fg-3">{p.explanation}</div>
      ) : (
        <div key={p.kind + p.decisions.join()} role="alert" className="mb-2 flex gap-2 rounded-md border border-bad/40 bg-bad/5 px-3 py-2 text-xs text-fg-2">
          <TriangleAlert size={13} className="mt-0.5 shrink-0 text-bad" /><span><span className="font-semibold text-bad">Integrity problem.</span> {p.explanation}</span>
        </div>
      ))}
      <ol className="space-y-2">
        {lineage.decisions.map((d) => {
          const support = d.evidence.filter((e) => e.relation === 'SUPPORTS').length
          return (
            <li key={d.id} className={cx('rounded-md border px-4 py-2.5', d.id === current ? 'border-accent/50 bg-s2' : 'border-line bg-s1', !d.on_line && 'opacity-80')}>
              <div className="flex flex-wrap items-center gap-2">
                <EntityLink id={d.id} label="Decision" title={d.title} className="text-sm" />
                <StatusBadge status={d.status} size="xs" />
                {d.id === current && <span className="text-2xs text-accent">this decision</span>}
                {!d.on_line && <span className="text-2xs text-fg-4">parallel line, merged later</span>}
              </div>
              <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-2xs text-fg-3">
                <span>created {fmtDate(d.created_at)}</span>
                {d.components.length > 0 && <span>affects {d.components.map((c) => c.name).join(', ')}</span>}
                <span title={d.evidence.map((e) => `${e.id} ${e.relation}`).join('\n')}>evidence: {support} supporting, {d.evidence.length - support} challenging</span>
                {d.open_issues.length > 0 && <span className={d.status === 'superseded' ? 'text-bad' : undefined}>open work: <span className="font-mono">{d.open_issues.join(', ')}</span></span>}
              </div>
              {d.replaces.map((older) => {
                const t = edge.get(`${d.id}|${older}`)
                if (!t) return null
                return (
                  <div key={older} className="mt-2 flex gap-2 border-t border-line pt-2 text-xs">
                    <CornerDownRight size={13} className="mt-0.5 shrink-0 text-fg-4" />
                    <div className="min-w-0">
                      <div className="text-fg-2">Replaced <Mono>{older}</Mono> on <Mono>{fmtDate(t.decided_at)}</Mono><ApprovedBy t={t} /></div>
                      {t.rationale && <div className="text-fg-3"><span className="text-fg-4">Why proposed:</span> {t.rationale}</div>}
                      {t.decision_reason && <div className="text-fg-3"><span className="text-fg-4">Why approved:</span> {t.decision_reason}</div>}
                    </div>
                  </div>
                )
              })}
            </li>
          )
        })}
      </ol>
      {lineage.pending.map((p) => (
        <div key={`${p.from}-${p.to}`} className="mt-2 rounded-md border border-dashed border-warn/45 px-4 py-2 text-xs text-fg-2">
          {p.orphaned && <span className="mr-1.5 font-mono text-2xs text-bad">Orphaned proposal</span>}
          <EntityLink id={p.from} label="Decision" showTitle={false} /> proposes to supersede <EntityLink id={p.to} label="Decision" showTitle={false} /> (proposed {fmtDate(p.proposed_at)}, <span className="text-warn">not approved</span>){p.orphaned && <span className="text-bad">; {p.to} is no longer in force, so it cannot be accepted as written</span>}. {p.rationale && <span className="text-fg-3">{p.rationale}</span>}
        </div>
      ))}
      {lineage.rejected?.map((p) => (
        <div key={`rej-${p.from}-${p.to}`} className="mt-2 rounded-md border border-line px-4 py-2 text-xs text-fg-3 opacity-80">
          <span className="mr-1.5 font-mono text-2xs text-bad">Rejected proposal</span>
          <EntityLink id={p.from} label="Decision" showTitle={false} /> proposed to supersede <EntityLink id={p.to} label="Decision" showTitle={false} />; rejected {fmtDate(p.decided_at)}. It never replaced {p.to}.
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
  if (e.kind === 'evidence_supersession_retracted') return { tag: 'supersession retracted', body: <><EntityLink id={e.evidence_id!} label="Evidence" showTitle={false} /><span className="text-fg-3">is no longer marked superseded{e.retracted_superseded_at ? ` (marked ${fmtDate(e.retracted_superseded_at)} by ${e.retracted_actor ?? 'unknown'})` : ''}</span></> }
  if (e.kind === 'evidence_supersession') return { tag: 'evidence superseded', body: <><EntityLink id={e.evidence_id!} label="Evidence" showTitle={false} />{e.replacement_id && <><span className="text-fg-3">replaced by</span><EntityLink id={e.replacement_id} label="Evidence" showTitle={false} /></>}</> }
  return { tag: 'acknowledged', body: <EntityLink id={e.evidence_id!} label="Evidence" showTitle={false} /> }
}
/** An event's actor as people should read it: events reconstructed by a store upgrade have no real actor. */
export function ActorName({ e }: { e: { actor?: string | null; origin?: string | null } }) {
  if (e.origin === 'migration' || !e.actor) {
    return <span className="italic text-fg-3" title={e.origin === 'migration' ? 'Reconstructed when the store was upgraded; the original actor was not recorded' : 'No actor recorded'}>Unknown{e.origin === 'migration' ? ' (reconstructed)' : ''}</span>
  }
  return <>{e.actor}</>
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
  const [todayUtc] = useState(() => new Date().toISOString().slice(0, 10))  // backend dates are UTC days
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
          <input type="date" value={date} min={todayUtc} onChange={(e) => setDate(e.target.value)} disabled={terminal} className={cx(input, 'disabled:opacity-40')} title="Dates are UTC days; today or later" />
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

export function SupersedeEvidenceDialog({ evidenceId, excerpt, onClose }: { evidenceId: string; excerpt?: string; onClose: () => void }) {
  const [reviewer] = useReviewer()
  const [actor, setActor] = useState(reviewer)
  const [replacement, setReplacement] = useState('')
  const [reason, setReason] = useState('')
  const [confirming, setConfirming] = useState(false)
  const candidates = useReplacementCandidates(evidenceId)
  const m = useSupersedeEvidence()
  const toast = useToast()
  const valid = actor.trim().length >= 2 && reason.trim().length >= 5
  const picked = candidates.data?.find((c) => c.id === replacement)
  const submit = async () => {
    try {
      const res = await m.mutateAsync({ evidenceId, actor: actor.trim(), reason: reason.trim(), replacement_id: replacement || undefined })
      toast({ tone: 'ok', title: `${evidenceId} marked superseded`, body: `Recorded as ${res.review_events.map((e) => e.id).join(', ')}. It can be retracted later; both events stay in the history.` })
      onClose()
    } catch { setConfirming(false) }
  }
  const sub = excerpt ? `“${excerpt.slice(0, 140)}${excerpt.length > 140 ? '…' : ''}”` : `Evidence ${evidenceId}`
  return (
    <Dialog title={`Mark ${evidenceId} as superseded`} subtitle={sub} onClose={onClose} busy={m.isPending}
      footer={confirming
        ? <><Button variant="ghost" onClick={() => setConfirming(false)} disabled={m.isPending}>Back</Button>
            <Button variant="primary" onClick={submit} disabled={m.isPending}>{m.isPending && <LoaderCircle size={13} className="animate-spin" />} Confirm: mark superseded</Button></>
        : <><Button variant="ghost" onClick={onClose}>Cancel</Button>
            <Button variant="primary" onClick={() => setConfirming(true)} disabled={!valid}>Review…</Button></>}>
      {confirming ? (
        <div className="space-y-2 text-xs leading-relaxed text-fg-2">
          <p>You are about to record that <Mono>{evidenceId}</Mono> is superseded{picked ? <> by <Mono>{picked.id}</Mono> ({picked.source.title})</> : ' with no replacement named'}.</p>
          <p className="text-fg-3">Reason: “{reason.trim()}” · recorded by {actor.trim()}</p>
          <p>Every decision this evidence supports will be flagged for a re-check. No decision's status changes, and the evidence keeps its links. If this is a mistake it can be retracted; the retraction is recorded alongside this event.</p>
        </div>
      ) : (
        <>
          <p className="text-xs leading-relaxed text-fg-2"><span className="font-semibold text-fg">Superseded</span> means newer evidence explicitly replaces this one. It is not the same as stale (old), contradicted (challenged by other evidence) or unverified. The evidence and its links stay on record; decisions it supports are flagged for re-check, and their status does not change.</p>
          <label className="block text-xs text-fg-2">Replacement evidence <span className="text-fg-4">(optional; same source or same claim, not itself superseded)</span>
            <select value={replacement} onChange={(e) => setReplacement(e.target.value)} className={cx(input, 'font-mono')} disabled={candidates.isLoading}>
              <option value="">No replacement named</option>
              {candidates.data?.map((c) => (
                <option key={c.id} value={c.id}>{c.id} · {c.source.title}{c.shared_claims.length ? ` · same claim ${c.shared_claims.join(', ')}` : ' · same source'}</option>
              ))}
            </select>
            {candidates.data && !candidates.data.length && <span className="mt-1 block text-2xs text-fg-4">No eligible replacement: no current evidence shares this one's source or claims.</span>}
          </label>
          <label className="block text-xs text-fg-2">Recorded by<input value={actor} onChange={(e) => setActor(e.target.value)} className={input} /></label>
          <label className="block text-xs text-fg-2">Reason <span className="text-fg-4">(required)</span>
            <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="What replaced it, and why?"
              className="mt-1 w-full resize-none rounded-md border border-line-strong bg-ink px-2 py-1.5 text-sm text-fg outline-none placeholder:text-fg-4 focus:border-accent" />
          </label>
        </>
      )}
      {m.error && <div role="alert" className="rounded-md border border-bad/40 px-3 py-2 text-xs text-bad">{m.error.message}</div>}
    </Dialog>
  )
}

export function RetractSupersessionDialog({ evidenceId, supersession, onClose }: { evidenceId: string; supersession: EvidenceSupersession; onClose: () => void }) {
  const [reviewer] = useReviewer()
  const [actor, setActor] = useState(reviewer)
  const [reason, setReason] = useState('')
  const m = useRetractSupersession()
  const toast = useToast()
  const valid = actor.trim().length >= 2 && reason.trim().length >= 5
  const submit = async () => {
    try {
      const res = await m.mutateAsync({ evidenceId, actor: actor.trim(), reason: reason.trim() })
      toast({ tone: 'ok', title: `Supersession of ${evidenceId} retracted`, body: `Recorded as ${res.review_events.map((e) => e.id).join(', ')}.` })
      onClose()
    } catch { /* rendered below */ }
  }
  return (
    <Dialog title={`Retract the supersession of ${evidenceId}`} subtitle={`Marked superseded on ${fmtDate(supersession.superseded_at)} by ${supersession.superseded_by ?? 'unknown'}`} onClose={onClose} busy={m.isPending}
      footer={<><Button variant="ghost" onClick={onClose} disabled={m.isPending}>Cancel</Button>
        <Button variant="primary" onClick={submit} disabled={!valid || m.isPending}>{m.isPending && <LoaderCircle size={13} className="animate-spin" />} Retract supersession</Button></>}>
      <p className="text-xs leading-relaxed text-fg-2">Use this when the evidence was marked superseded by mistake. The original event is kept; a retraction event records who corrected it and why, and the evidence is treated as current (or stale, by age) again.</p>
      <p className="text-xs text-fg-3">Original reason: “{supersession.reason}”{supersession.replacement_id && <> · replacement <Mono>{supersession.replacement_id}</Mono></>}</p>
      <label className="block text-xs text-fg-2">Recorded by<input value={actor} onChange={(e) => setActor(e.target.value)} className={input} /></label>
      <label className="block text-xs text-fg-2">Reason <span className="text-fg-4">(required)</span>
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} placeholder="Why was it a mistake?"
          className="mt-1 w-full resize-none rounded-md border border-line-strong bg-ink px-2 py-1.5 text-sm text-fg outline-none placeholder:text-fg-4 focus:border-accent" />
      </label>
      {m.error && <div role="alert" className="rounded-md border border-bad/40 px-3 py-2 text-xs text-bad">{m.error.message}</div>}
    </Dialog>
  )
}
