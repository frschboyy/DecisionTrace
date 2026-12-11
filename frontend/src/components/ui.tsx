import {
  Boxes, Check, CircleDashed, CircleDot, CircleSlash, CircleX, FileText, GitPullRequest, LoaderCircle,
  Minus, Quote, Scale, ScanText, TriangleAlert, X, type LucideIcon,
} from 'lucide-react'
import type { ButtonHTMLAttributes, ReactNode } from 'react'
import type { AckState, Label, PathStep, Relation, Status } from '../api'
import { useEntityNav } from './inspector-context'

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(' ')

// ---------------------------------------------------------------- dates
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']
export function fmtDate(iso?: string | null) {
  if (!iso) return '—'
  const d = new Date(iso)
  return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`
}
export function fmtDateTime(iso?: string | null) {
  if (!iso) return '—'
  const d = new Date(iso)
  return `${fmtDate(iso)} · ${String(d.getUTCHours()).padStart(2, '0')}:${String(d.getUTCMinutes()).padStart(2, '0')} UTC`
}
export function fmtRelative(iso?: string | null) {
  if (!iso) return ''
  const days = Math.round((Date.now() - new Date(iso).getTime()) / 86_400_000)
  if (days < 1) return 'today'
  if (days < 14) return `${days}d ago`
  if (days < 60) return `${Math.round(days / 7)}w ago`
  if (days < 365) return `${Math.round(days / 30)}mo ago`
  return `${(days / 365).toFixed(1)}y ago`
}

// ---------------------------------------------------------------- status
export const STATUS: Record<Status, { label: string; color: string; icon: LucideIcon; hint: string }> = {
  accepted: { label: 'Accepted', color: 'var(--color-ok)', icon: Check, hint: 'In force' },
  proposed: { label: 'Proposed', color: 'var(--color-warn)', icon: CircleDashed, hint: 'Not approved' },
  under_review: { label: 'Under review', color: 'var(--color-warn)', icon: CircleDot, hint: 'Not approved' },
  contested: { label: 'Contested', color: 'var(--color-contest)', icon: TriangleAlert, hint: 'Disputed' },
  superseded: { label: 'Superseded', color: 'var(--color-muted)', icon: CircleSlash, hint: 'Historical' },
  rejected: { label: 'Rejected', color: 'var(--color-bad)', icon: CircleX, hint: 'Not adopted' },
}

/** under_review means "not approved" only for a proposal: an accepted decision kept under review is still in force. */
export function statusHint(status: Status, role?: 'proposal' | 'existing' | 'closed'): string {
  return status === 'under_review' && role === 'existing' ? 'In force · under review' : STATUS[status].hint
}

export function StatusBadge({ status, size = 'sm' }: { status?: Status | null; size?: 'sm' | 'xs' }) {
  if (!status) return <span className="text-fg-4 text-xs">—</span>
  const s = STATUS[status]
  const Icon = s.icon
  return (
    <span
      className={cx('inline-flex items-center gap-1 rounded-[5px] border font-medium whitespace-nowrap',
        size === 'sm' ? 'h-[22px] px-1.5 text-xs' : 'h-[18px] px-1 text-2xs',
        status === 'contested' && 'hatch', status === 'proposed' && 'border-dashed')}
      style={{ color: s.color, borderColor: `color-mix(in srgb, ${s.color} 35%, transparent)`, background: status === 'contested' ? undefined : `color-mix(in srgb, ${s.color} 9%, transparent)` }}
    >
      <Icon size={size === 'sm' ? 12 : 10} strokeWidth={2.4} aria-hidden />
      {s.label}
    </span>
  )
}

export function StateText({ status }: { status?: Status | null }) {
  if (!status) return <span className="text-fg-4">not yet recorded</span>
  return <span style={{ color: STATUS[status].color }} className="font-medium">{STATUS[status].label}</span>
}

// ---------------------------------------------------------------- relations
export const RELATION: Record<Relation, { color: string; icon: LucideIcon; verb: string }> = {
  SUPPORTS: { color: 'var(--color-ok)', icon: Check, verb: 'supports' },
  CONTRADICTS: { color: 'var(--color-bad)', icon: X, verb: 'contradicts' },
  QUALIFIES: { color: 'var(--color-info)', icon: Minus, verb: 'qualifies' },
}

export function RelationTag({ relation }: { relation: Relation }) {
  const r = RELATION[relation]
  const Icon = r.icon
  return (
    <span className="inline-flex items-center gap-1 font-mono text-2xs font-semibold tracking-wide" style={{ color: r.color }}>
      <Icon size={11} strokeWidth={3} aria-hidden />
      {relation}
    </span>
  )
}

// ---------------------------------------------------------------- entity types
export const TYPE: Record<Label, { icon: LucideIcon; color: string; name: string }> = {
  Decision: { icon: Scale, color: 'var(--color-t-decision)', name: 'Decision' },
  Claim: { icon: Quote, color: 'var(--color-t-claim)', name: 'Claim' },
  Evidence: { icon: ScanText, color: 'var(--color-t-evidence)', name: 'Evidence' },
  Source: { icon: FileText, color: 'var(--color-t-source)', name: 'Source' },
  Component: { icon: Boxes, color: 'var(--color-t-component)', name: 'Component' },
  Issue: { icon: CircleDot, color: 'var(--color-t-issue)', name: 'Issue' },
  PullRequest: { icon: GitPullRequest, color: 'var(--color-t-pr)', name: 'Pull request' },
}

export function TypeIcon({ label, size = 14 }: { label: Label; size?: number }) {
  const t = TYPE[label]
  const Icon = t.icon
  return <Icon size={size} style={{ color: t.color }} strokeWidth={2} aria-label={t.name} />
}

export function Mono({ children, className }: { children: ReactNode; className?: string }) {
  return <span className={cx('font-mono text-xs text-fg-3 tabular', className)}>{children}</span>
}

/** A navigable reference to any graph entity. */
export function EntityLink({ id, label, title, className, showTitle = true, sourceId }: {
  id: string; label: Label; title?: string | null; className?: string; showTitle?: boolean; sourceId?: string
}) {
  const open = useEntityNav()
  return (
    <button
      type="button"
      onClick={(e) => { e.stopPropagation(); open({ id, label, sourceId }) }}
      className={cx('group inline-flex min-w-0 items-center gap-1.5 rounded text-left hover:text-fg', className)}
      title={`Open ${TYPE[label].name.toLowerCase()} ${id}`}
    >
      <TypeIcon label={label} size={13} />
      <span className="font-mono text-xs text-fg-2 group-hover:text-accent-strong shrink-0">{id}</span>
      {showTitle && title && <span className="truncate text-fg-2 group-hover:text-fg">{title}</span>}
    </button>
  )
}

export function WorkStatus({ status }: { status: string }) {
  const map: Record<string, string> = { open: 'var(--color-accent)', draft: 'var(--color-fg-3)', merged: 'var(--color-t-pr)', closed: 'var(--color-fg-3)' }
  return (
    <span className="inline-flex items-center gap-1 font-mono text-2xs uppercase tracking-wide" style={{ color: map[status] ?? 'var(--color-fg-3)' }}>
      <span className={cx('inline-block size-1.5 rounded-full', status === 'draft' && 'ring-1 ring-current bg-transparent')} style={{ background: status === 'draft' ? undefined : 'currentColor' }} />
      {status}
    </span>
  )
}

// ---------------------------------------------------------------- layout
export function SectionHeader({ title, count, children, id }: { title: string; count?: number; children?: ReactNode; id?: string }) {
  return (
    <div className="flex h-8 items-center justify-between gap-3">
      <h2 id={id} className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.08em] text-fg-3">
        {title}
        {count !== undefined && <span className="rounded bg-s3 px-1.5 font-mono text-2xs text-fg-2 tabular">{count}</span>}
      </h2>
      {children}
    </div>
  )
}

export function PageHeader({ eyebrow, title, description, children }: { eyebrow?: ReactNode; title: ReactNode; description?: ReactNode; children?: ReactNode }) {
  return (
    <header className="flex items-end justify-between gap-6 border-b border-line px-8 pt-6 pb-5">
      <div className="min-w-0">
        {eyebrow && <div className="mb-1.5 text-xs text-fg-3">{eyebrow}</div>}
        <h1 className="text-xl font-semibold tracking-[-0.01em] text-fg">{title}</h1>
        {description && <p className="mt-1 max-w-2xl text-sm text-fg-3">{description}</p>}
      </div>
      {children && <div className="flex shrink-0 items-center gap-2">{children}</div>}
    </header>
  )
}

type BtnVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'ok'
export function Button({ variant = 'secondary', size = 'md', className, children, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: BtnVariant; size?: 'sm' | 'md' }) {
  const styles: Record<BtnVariant, string> = {
    primary: 'bg-accent text-ink hover:bg-accent-strong border-transparent font-semibold',
    secondary: 'bg-s3 text-fg border-line-strong hover:bg-s4',
    ghost: 'bg-transparent text-fg-2 border-transparent hover:bg-s3 hover:text-fg',
    danger: 'bg-transparent text-bad border-[color-mix(in_srgb,var(--color-bad)_40%,transparent)] hover:bg-[color-mix(in_srgb,var(--color-bad)_10%,transparent)]',
    ok: 'bg-transparent text-ok border-[color-mix(in_srgb,var(--color-ok)_40%,transparent)] hover:bg-[color-mix(in_srgb,var(--color-ok)_10%,transparent)]',
  }
  return (
    <button
      type="button"
      className={cx('inline-flex items-center justify-center gap-1.5 rounded-md border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40',
        size === 'sm' ? 'h-7 px-2.5 text-xs' : 'h-8 px-3 text-sm', styles[variant], className)}
      {...rest}
    >
      {children}
    </button>
  )
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className="rounded border border-line-strong bg-s3 px-1 font-mono text-2xs text-fg-3">{children}</kbd>
}

// ---------------------------------------------------------------- states
export function Loading({ label = 'Loading', className }: { label?: string; className?: string }) {
  return (
    <div className={cx('flex items-center gap-2 p-6 text-sm text-fg-3', className)} role="status">
      <LoaderCircle size={14} className="animate-spin" aria-hidden /> {label}…
    </div>
  )
}

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="space-y-2 p-4" aria-hidden>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className="h-9 animate-pulse rounded-md bg-s2" style={{ opacity: 1 - i * 0.15 }} />
      ))}
    </div>
  )
}

export function Empty({ icon: Icon = CircleDashed, title, children, className }: { icon?: LucideIcon; title: string; children?: ReactNode; className?: string }) {
  return (
    <div className={cx('flex flex-col items-center justify-center gap-2 px-6 py-10 text-center', className)}>
      <Icon size={18} className="text-fg-4" aria-hidden />
      <div className="text-sm font-medium text-fg-2">{title}</div>
      {children && <div className="max-w-sm text-xs text-fg-3">{children}</div>}
    </div>
  )
}

export function ErrorState({ error, className }: { error: unknown; className?: string }) {
  const message = error instanceof Error ? error.message : 'Something went wrong.'
  const server = ((error as { status?: number })?.status ?? 0) >= 500
  return (
    <div role="alert" className={cx('m-6 flex items-start gap-3 rounded-lg border border-[color-mix(in_srgb,var(--color-bad)_35%,transparent)] bg-[color-mix(in_srgb,var(--color-bad)_6%,transparent)] p-4', className)}>
      <TriangleAlert size={16} className="mt-0.5 shrink-0 text-bad" aria-hidden />
      <div>
        <div className="text-sm font-medium text-fg">Could not load this view</div>
        <div className="mt-0.5 text-xs text-fg-2">{message}</div>
        {server && <div className="mt-1 text-xs text-fg-3">The stored data may be incomplete or malformed. <a href="/api/integrity" target="_blank" rel="noreferrer" className="underline">Open the integrity report</a></div>}
      </div>
    </div>
  )
}

export function Confidence({ value }: { value: number }) {
  return (
    <span className="inline-flex items-center gap-1.5" title={`Extraction confidence ${Math.round(value * 100)}%`}>
      <span className="relative h-1 w-10 overflow-hidden rounded-full bg-s4">
        <span className="absolute inset-y-0 left-0 rounded-full bg-fg-3" style={{ width: `${value * 100}%` }} />
      </span>
      <span className="font-mono text-2xs text-fg-3 tabular">{value.toFixed(2)}</span>
    </span>
  )
}

export function ReviewStatus({ value }: { value: string }) {
  const needs = value === 'needs_review'
  return (
    <span className={cx('font-mono text-2xs uppercase tracking-wide', needs ? 'text-warn' : 'text-fg-3')}>
      {needs ? '● unreviewed' : '✓ verified'}
    </span>
  )
}

const ACK: Record<AckState, { label: string; tone: string; hint: string }> = {
  unreviewed: { label: '● not acknowledged', tone: 'text-warn', hint: 'Nobody has explicitly acknowledged this evidence yet.' },
  acknowledged: { label: '✓ acknowledged', tone: 'text-fg-3', hint: 'Considered by a reviewer; no status change was needed.' },
  unresolved: { label: '◐ considered · unresolved', tone: 'text-info', hint: 'Acknowledged, but the decision is still under review or contested.' },
  resolved: { label: '✓ led to review outcome', tone: 'text-ok', hint: 'Acknowledged, and a later review action settled the decision.' },
}

/** Acknowledgement state of a challenging evidence link (explicit, never implied by a status change). */
export function AckBadge({ ack }: { ack: { state: AckState; outcome?: { action?: string; to_state: Status } } }) {
  const a = ACK[ack.state]
  const outcome = ack.outcome ? ` (${ack.outcome.action === 'reaffirm' ? 'reaffirmed' : ack.outcome.to_state})` : ''
  return <span className={cx('shrink-0 font-mono text-2xs', a.tone)} title={a.hint}>{a.label}{outcome}</span>
}

/** A stored relationship path. Each node is kept together with the arrow that
 *  follows it, so narrow cards wrap between steps rather than inside one. */
export function PathTrail({ path }: { path: PathStep[] }) {
  const steps: { node: Extract<PathStep, { id: string }>; rel?: Extract<PathStep, { rel: string }> }[] = []
  path.forEach((s) => { if ('rel' in s) { if (steps.length) steps[steps.length - 1].rel = s } else steps.push({ node: s }) })
  return (
    <div className="flex flex-wrap items-center gap-x-1 gap-y-0.5 font-mono text-[10.5px] leading-5" aria-label="Relationship path">
      {steps.map(({ node, rel }, i) => (
        <span key={i} className="inline-flex items-center gap-1 whitespace-nowrap">
          <span className="inline-flex items-center gap-1 rounded border border-line bg-ink px-1 text-fg-2" title={node.title}>
            <TypeIcon label={node.label} size={10} />{node.id}
          </span>
          {rel && <span className="text-fg-4">{rel.dir === 'out' ? `─${rel.rel}→` : `←${rel.rel}─`}</span>}
        </span>
      ))}
    </div>
  )
}

