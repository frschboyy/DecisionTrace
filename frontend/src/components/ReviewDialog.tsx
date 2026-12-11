import { ArrowRight, History, LoaderCircle, TriangleAlert } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useReviewAction, type Challenge, type DecisionDetail, type Ref, type ReviewActionName, type Status } from '../api'
import { useReviewer } from './reviewer'
import { useToast } from './toast'
import { Button, StatusBadge } from './ui'

type DialogAction = ReviewActionName | 'acknowledge_evidence'

export const ACTION_META: Record<DialogAction, { label: string; verb: string; to?: Status; variant: 'primary' | 'danger' | 'secondary' | 'ok'; means: string }> = {
  accept_proposal: { label: 'Accept proposal', verb: 'Accept', to: 'accepted', variant: 'ok',
    means: 'The proposal becomes the decision in force. The decision it replaces becomes superseded and its SUPERSEDES edge is approved. Work that still depends on the old decision is flagged for reassessment.' },
  reject_proposal: { label: 'Reject proposal', verb: 'Reject', to: 'rejected', variant: 'danger',
    means: 'The proposal is not adopted. The decision it targeted stays in force, unchanged. The SUPERSEDES edge is marked rejected; its original rationale is kept.' },
  keep_under_review: { label: 'Keep under review', verb: 'Keep under review', to: 'under_review', variant: 'secondary',
    means: 'Records that the question is still open. It does not acknowledge any evidence: unreviewed evidence stays flagged until someone acknowledges it explicitly.' },
  mark_contested: { label: 'Mark as contested', verb: 'Mark contested', to: 'contested', variant: 'secondary',
    means: 'Flags the decision as disputed. It stays on record but teams should not build new work on it until it is reaffirmed or replaced. Evidence is not acknowledged by this.' },
  reaffirm: { label: 'Reaffirm decision', verb: 'Reaffirm', to: 'accepted', variant: 'secondary',
    means: 'Confirms the decision still holds given the evidence. Requires every contradicting item recorded since acceptance to be acknowledged, which is recorded with your reason.' },
  acknowledge_evidence: { label: 'Acknowledge evidence', verb: 'Acknowledge', variant: 'secondary',
    means: 'Records that you have read and considered this evidence. The decision status does not change; if the decision stays under review the evidence is shown as considered but unresolved.' },
}

export interface PendingAction {
  action: DialogAction
  decision: { id: string; title: string; status: Status }
  /** decisions this proposal would supersede (for accept/reject) */
  targets?: Ref[]
  /** evidence to acknowledge (acknowledge_evidence) or that must be acknowledged (reaffirm) */
  evidence?: { id: string; relation: string; claimId: string; excerpt: string }[]
  /** other proposals for the same target, which would be orphaned on accept */
  competitors?: Ref[]
  /** open work that would need reassessment if this proposal is accepted */
  reassess?: { id: string }[]
  /** why the evidence is in tension, from the review item */
  tension?: string
}

/** Unacknowledged CONTRADICTS evidence that blocks reaffirming. */
export const blockingEvidence = (challenges: Challenge[]) =>
  challenges.filter((c) => c.relation === 'CONTRADICTS' && c.acknowledgement.state === 'unreviewed')
    .map((c) => ({ id: c.evidence.id, relation: c.relation, claimId: c.claim.id, excerpt: c.evidence.excerpt }))

/** Everything the dialog needs to explain a review action on this decision. */
export function pendingFor(detail: DecisionDetail, action: ReviewActionName): PendingAction {
  const d = detail.decision
  const review = detail.review
  const own = review?.decision.id === d.id ? review : null
  const targets = detail.supersessions.outgoing.filter((s) => s.edge.state === 'proposed').map((s) => s.decision)
  const asProposal = review && review.decision.id !== d.id ? review : null
  return {
    action, decision: d, targets,
    evidence: action === 'reaffirm' && own ? blockingEvidence(own.challenges) : [],
    competitors: asProposal ? asProposal.proposals.filter((p) => p.decision.id !== d.id).map((p) => p.decision) : [],
    reassess: asProposal ? [...asProposal.impact.open_issues, ...asProposal.impact.open_pull_requests] : [],
    tension: own?.explanation,
  }
}

export function ReviewDialog({ pending, onClose }: { pending: PendingAction; onClose: () => void }) {
  const [reviewer] = useReviewer()
  const [actor, setActor] = useState(reviewer)
  const [reason, setReason] = useState('')
  const [confirmed, setConfirmed] = useState(false)
  const mutation = useReviewAction()
  const toast = useToast()
  const textRef = useRef<HTMLTextAreaElement>(null)
  const meta = ACTION_META[pending.action]
  const { decision, targets = [], evidence = [], competitors = [], reassess = [] } = pending
  const needsAck = pending.action === 'reaffirm' && evidence.length > 0

  useEffect(() => {
    textRef.current?.focus()
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !mutation.isPending) onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, mutation.isPending])

  const consequences: { id: string; from: Status; to: Status; note?: string }[] = meta.to ? [{ id: decision.id, from: decision.status, to: meta.to }] : []
  if (pending.action === 'accept_proposal') {
    targets.forEach((t) => consequences.push({ id: t.id, from: (t.status ?? 'accepted') as Status, to: 'superseded', note: 'SUPERSEDES edge → approved' }))
  }
  const unchanged = pending.action === 'reject_proposal' ? targets : []

  const submit = async () => {
    try {
      // mutateAsync resolves even if this dialog unmounts while queries refetch
      const res = await mutation.mutateAsync({ decisionId: decision.id, action: pending.action, actor: actor.trim(), reason: reason.trim(),
        evidenceIds: pending.action === 'acknowledge_evidence' || needsAck ? evidence.map((e) => e.id) : [] })
      const ids = [...res.events, ...res.review_events].map((e) => e.id)
      toast({ tone: 'ok', title: `${meta.label}: ${decision.id}`, body: `${ids.length} event${ids.length > 1 ? 's' : ''} appended (${ids.join(', ')}).` })
      onClose()
    } catch { /* error is rendered from mutation.error */ }
  }
  const valid = actor.trim().length >= 2 && reason.trim().length >= 5 && (!needsAck || confirmed)

  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-black/60" onMouseDown={() => !mutation.isPending && onClose()}>
      <div role="dialog" aria-modal="true" aria-labelledby="rd-title" onMouseDown={(e) => e.stopPropagation()}
        className="fade-in max-h-[90vh] w-[560px] overflow-y-auto rounded-lg border border-line-strong bg-s2 shadow-2xl">
        <div className="border-b border-line px-5 pt-4 pb-3">
          <div className="text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">Confirm review action</div>
          <h2 id="rd-title" className="mt-1 text-md font-semibold text-fg">{meta.label} · <span className="font-mono">{decision.id}</span></h2>
          <p className="mt-0.5 text-xs text-fg-3">{decision.title}</p>
        </div>
        <div className="space-y-4 px-5 py-4">
          <p className="text-xs leading-relaxed text-fg-2"><span className="font-semibold text-fg">What this means. </span>{meta.means}</p>
          {pending.tension && pending.action !== 'accept_proposal' && pending.action !== 'reject_proposal' && (
            <p className="rounded-md border border-info/30 bg-info/5 px-3 py-2 text-xs leading-relaxed text-fg-2">{pending.tension}</p>
          )}
          {consequences.length + unchanged.length > 0 && (
            <div>
              <div className="mb-1.5 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">What will change</div>
              <ul className="space-y-1.5 rounded-md border border-line bg-ink p-3">
                {consequences.map((c) => (
                  <li key={c.id} className="flex flex-wrap items-center gap-2 text-xs">
                    <span className="w-[68px] font-mono text-fg-2">{c.id}</span>
                    <StatusBadge status={c.from} size="xs" /><ArrowRight size={11} className="text-fg-4" /><StatusBadge status={c.to} size="xs" />
                    {c.from === c.to && <span className="text-2xs text-fg-3">(review noted, state unchanged)</span>}
                    {c.note && <span className="font-mono text-2xs text-fg-3">{c.note}</span>}
                  </li>
                ))}
                {unchanged.map((t) => (
                  <li key={t.id} className="flex items-center gap-2 text-xs text-fg-3">
                    <span className="w-[68px] font-mono text-fg-2">{t.id}</span> stays <StatusBadge status={t.status} size="xs" />
                    <span className="font-mono text-2xs">SUPERSEDES edge → rejected</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {pending.action === 'accept_proposal' && (reassess.length > 0 || competitors.length > 0) && (
            <div className="space-y-1.5 rounded-md border border-warn/35 bg-warn/5 px-3 py-2 text-xs text-fg-2">
              {reassess.length > 0 && <p><TriangleAlert size={11} className="mr-1 inline text-warn" />Open work still depending on {targets.map((t) => t.id).join(', ')} will be flagged for reassessment: <span className="font-mono text-fg">{reassess.map((r) => r.id).join(', ')}</span>.</p>}
              {competitors.length > 0 && <p><TriangleAlert size={11} className="mr-1 inline text-warn" />Competing proposal{competitors.length > 1 ? 's' : ''} <span className="font-mono text-fg">{competitors.map((c) => c.id).join(', ')}</span> will become orphaned: {targets[0]?.id} can no longer be superseded, so they must be rejected or re-scoped.</p>}
            </div>
          )}
          {evidence.length > 0 && (
            <div>
              <div className="mb-1.5 text-2xs font-semibold uppercase tracking-[0.08em] text-fg-3">{pending.action === 'acknowledge_evidence' ? 'Evidence' : 'Unacknowledged contradicting evidence'}</div>
              <ul className="space-y-1.5">
                {evidence.map((e) => (
                  <li key={e.id} className="rounded-md border border-line bg-ink px-3 py-2 text-xs">
                    <span className="font-mono text-fg-2">{e.id}</span> <span className="font-mono text-2xs text-fg-3">{e.relation} {e.claimId}</span>
                    <p className="mt-1 line-clamp-2 text-fg-3">“{e.excerpt}”</p>
                  </li>
                ))}
              </ul>
              {needsAck && (
                <label className="mt-2 flex items-start gap-2 text-xs text-fg-2">
                  <input type="checkbox" checked={confirmed} onChange={(e) => setConfirmed(e.target.checked)} className="mt-0.5 accent-[var(--color-accent)]" />
                  I have considered this evidence. Record it as acknowledged with the reason below.
                </label>
              )}
            </div>
          )}
          <p className="flex items-center gap-1.5 text-2xs text-fg-3">
            <History size={11} /> Appends events. Earlier history is preserved and remains reconstructable.
          </p>
          <div className="grid grid-cols-[1fr_2fr] gap-3">
            <label className="text-xs text-fg-2">Reviewer
              <input value={actor} onChange={(e) => setActor(e.target.value)}
                className="mt-1 h-8 w-full rounded-md border border-line-strong bg-ink px-2 text-sm text-fg outline-none focus:border-accent" />
            </label>
            <label className="text-xs text-fg-2">Reason <span className="text-fg-4">(required, recorded on the event)</span>
              <textarea ref={textRef} value={reason} onChange={(e) => setReason(e.target.value)} rows={3}
                placeholder="Why is this the right call given the evidence?"
                className="mt-1 w-full resize-none rounded-md border border-line-strong bg-ink px-2 py-1.5 text-sm text-fg outline-none placeholder:text-fg-4 focus:border-accent" />
            </label>
          </div>
          {mutation.error && <div role="alert" className="rounded-md border border-[color-mix(in_srgb,var(--color-bad)_40%,transparent)] px-3 py-2 text-xs text-bad">{mutation.error.message}</div>}
        </div>
        <div className="flex justify-end gap-2 border-t border-line px-5 py-3">
          <Button variant="ghost" onClick={onClose} disabled={mutation.isPending}>Cancel</Button>
          <Button variant={meta.variant === 'ok' ? 'primary' : meta.variant} onClick={submit} disabled={!valid || mutation.isPending}>
            {mutation.isPending && <LoaderCircle size={13} className="animate-spin" />} {meta.verb}
          </Button>
        </div>
      </div>
    </div>
  )
}
