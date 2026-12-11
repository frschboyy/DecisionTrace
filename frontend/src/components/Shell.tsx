import { useQuery } from '@tanstack/react-query'
import {
  Check, ChevronsUpDown, Database, History, Inbox, LayoutDashboard, Library, ListTree, Network, Radar, Search,
} from 'lucide-react'
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { NavLink, useLocation, useNavigate } from 'react-router-dom'
import { useOverview, useReviews, useSearch } from '../api'
import { EntityInspector } from './EntityInspector'
import { useInspector } from './inspector-context'
import { Kbd, StatusBadge, TypeIcon, cx } from './ui'
import { useReviewer } from './reviewer'

const NAV = [
  { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
  { to: '/decisions', label: 'Decisions', icon: ListTree },
  { to: '/graph', label: 'Evidence graph', icon: Network },
  { to: '/impact', label: 'Impact analysis', icon: Radar },
  { to: '/reviews', label: 'Review queue', icon: Inbox, badge: true },
  { to: '/sources', label: 'Sources', icon: Library },
  { to: '/history', label: 'History', icon: History },
]

function Wordmark() {
  return (
    <div className="flex items-center gap-2 px-1">
      <svg width="20" height="20" viewBox="0 0 32 32" aria-hidden>
        <circle cx="9" cy="16" r="3.2" fill="var(--color-accent)" />
        <circle cx="23" cy="8.5" r="2.6" fill="none" stroke="var(--color-accent)" strokeWidth="1.8" />
        <circle cx="23" cy="23.5" r="2.6" fill="none" stroke="var(--color-accent)" strokeWidth="1.8" />
        <path d="M12 14.8l8.6-5M12 17.2l8.6 5" stroke="var(--color-accent)" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
      <span className="text-[14px] font-semibold tracking-[-0.01em] text-fg">Decision<span className="text-fg-3">Trace</span></span>
    </div>
  )
}

function ProjectSelector() {
  const { data } = useOverview()
  const [open, setOpen] = useState(false)
  const ref = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const close = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false) }
    document.addEventListener('mousedown', close)
    return () => document.removeEventListener('mousedown', close)
  }, [])
  const name = data?.project.name ?? 'Loading…'
  return (
    <div ref={ref} className="relative">
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open}
        className="flex w-full items-center gap-2.5 rounded-md border border-line bg-s2 px-2 py-1.5 text-left hover:border-line-strong">
        <span className="grid size-6 place-items-center rounded bg-accent-dim font-mono text-2xs font-bold text-accent">LB</span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-fg">{name}</span>
          <span className="block font-mono text-2xs text-fg-4">project</span>
        </span>
        <ChevronsUpDown size={13} className="text-fg-3" />
      </button>
      {open && data && (
        <div className="fade-in absolute inset-x-0 top-full z-40 mt-1 rounded-md border border-line-strong bg-s2 p-1 shadow-xl">
          <div className="px-2 pt-1 pb-1.5 text-2xs uppercase tracking-[0.08em] text-fg-4">Projects in this store</div>
          <button onClick={() => setOpen(false)} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-sm text-fg hover:bg-s3">
            <Check size={13} className="text-accent" /> {data.project.name}
          </button>
          <div className="border-t border-line px-2 pt-1.5 pb-1 text-2xs text-fg-3">{data.project.description}</div>
        </div>
      )}
    </div>
  )
}

function Sidebar() {
  const { data: reviews } = useReviews()
  return (
    <nav className="flex w-[228px] shrink-0 flex-col border-r border-line bg-s1" aria-label="Primary">
      <div className="flex h-12 items-center px-4"><Wordmark /></div>
      <div className="px-3 pb-3"><ProjectSelector /></div>
      <ul className="space-y-px px-2">
        {NAV.map(({ to, label, icon: Icon, end, badge }) => (
          <li key={to}>
            <NavLink to={to} end={end}
              className={({ isActive }) => cx('group relative flex h-8 items-center gap-2.5 rounded-md px-2.5 text-sm transition-colors',
                isActive ? 'bg-s3 text-fg' : 'text-fg-2 hover:bg-s2 hover:text-fg')}>
              {({ isActive }) => (
                <>
                  {isActive && <span className="absolute top-1.5 bottom-1.5 left-0 w-0.5 rounded-full bg-accent" />}
                  <Icon size={15} className={isActive ? 'text-accent' : 'text-fg-3 group-hover:text-fg-2'} />
                  <span className="flex-1">{label}</span>
                  {badge && !!reviews?.length && (
                    <span className="rounded bg-[color-mix(in_srgb,var(--color-warn)_14%,transparent)] px-1.5 font-mono text-2xs font-semibold text-warn tabular">{reviews.length}</span>
                  )}
                </>
              )}
            </NavLink>
          </li>
        ))}
      </ul>
      <StoreStatus />
    </nav>
  )
}

function StoreStatus() {
  const { data, isError } = useQuery({
    queryKey: ['health'],
    queryFn: async () => (await fetch('/api/health')).json() as Promise<{ relate_version: string; store: string; counts: Record<string, number> }>,
    refetchInterval: 15000,
  })
  const total = data ? Object.values(data.counts).reduce((a, b) => a + b, 0) : 0
  const file = data?.store.split(/[\\/]/).pop()
  return (
    <div className="mt-auto border-t border-line px-4 py-3 text-2xs">
      <div className="flex items-center gap-1.5 text-fg-3">
        <Database size={11} />
        <span className="font-medium">Relate {data?.relate_version ?? ''}</span>
        <span className={cx('ml-auto size-1.5 rounded-full', isError ? 'bg-bad' : data ? 'bg-ok' : 'bg-fg-4')} aria-label={isError ? 'Store offline' : 'Store online'} />
      </div>
      <div className="mt-1 truncate font-mono text-fg-4" title={data?.store}>{isError ? 'API unreachable' : data ? `${file} · ${total} nodes` : '…'}</div>
    </div>
  )
}

function CommandPalette({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState('')
  const [idx, setIdx] = useState(0)
  const { data, isFetching } = useSearch(q)
  const { open } = useInspector()
  const hits = q.trim() ? data ?? [] : []
  const choose = (i: number) => {
    const h = hits[i]
    if (!h) return
    open({ id: h.id, label: h.label })
    onClose()
  }
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-black/50 pt-[12vh]" onMouseDown={onClose}>
      <div role="dialog" aria-label="Search the decision graph" onMouseDown={(e) => e.stopPropagation()}
        className="fade-in w-[560px] overflow-hidden rounded-lg border border-line-strong bg-s2 shadow-2xl">
        <div className="flex items-center gap-2 border-b border-line px-3">
          <Search size={15} className="text-fg-3" />
          <input autoFocus value={q} onChange={(e) => { setQ(e.target.value); setIdx(0) }}
            onKeyDown={(e) => {
              if (e.key === 'Escape') onClose()
              if (e.key === 'ArrowDown') { e.preventDefault(); setIdx((i) => Math.min(i + 1, hits.length - 1)) }
              if (e.key === 'ArrowUp') { e.preventDefault(); setIdx((i) => Math.max(i - 1, 0)) }
              if (e.key === 'Enter') choose(idx)
            }}
            placeholder="Search decisions, claims, evidence, sources, issues, PRs…"
            className="h-11 flex-1 bg-transparent text-sm text-fg outline-none placeholder:text-fg-4" aria-label="Search" />
          <Kbd>esc</Kbd>
        </div>
        <ul className="max-h-[360px] overflow-y-auto p-1" role="listbox">
          {!q.trim() && <li className="px-3 py-6 text-center text-xs text-fg-3">Type an ID like <span className="font-mono">DEC-014</span> or a phrase like <span className="font-mono">stale</span>.</li>}
          {q.trim() && !isFetching && hits.length === 0 && <li className="px-3 py-6 text-center text-xs text-fg-3">No entities match “{q}”.</li>}
          {hits.map((h, i) => (
            <li key={h.id} role="option" aria-selected={i === idx}>
              <button onMouseEnter={() => setIdx(i)} onClick={() => choose(i)}
                className={cx('flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left', i === idx && 'bg-s4')}>
                <TypeIcon label={h.label} />
                <span className="w-20 shrink-0 font-mono text-xs text-fg-3">{h.id}</span>
                <span className="flex-1 truncate text-sm text-fg-2">{h.title}</span>
                {h.label === 'Decision' && <StatusBadge status={h.status} size="xs" />}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  )
}

const TITLES: Record<string, string> = {
  '': 'Overview', decisions: 'Decisions', graph: 'Evidence graph', impact: 'Impact analysis',
  reviews: 'Review queue', sources: 'Sources', history: 'History',
}

function ReviewerMenu() {
  const [name, setName] = useReviewer()
  const [open, setOpen] = useState(false)
  const [draft, setDraft] = useState(name)
  const initials = name.split(/\s+/).map((p) => p[0]).join('').slice(0, 2).toUpperCase()
  return (
    <div className="relative">
      <button onClick={() => { setDraft(name); setOpen((o) => !o) }} className="flex items-center gap-2 rounded-md px-1.5 py-1 hover:bg-s3" aria-label="Reviewer identity">
        <span className="grid size-6 place-items-center rounded-full bg-s4 text-2xs font-semibold text-fg-2">{initials}</span>
        <span className="text-xs text-fg-2">{name}</span>
      </button>
      {open && (
        <form onSubmit={(e) => { e.preventDefault(); if (draft.trim().length >= 2) { setName(draft.trim()); setOpen(false) } }}
          className="fade-in absolute top-full right-0 z-40 mt-1 w-64 rounded-md border border-line-strong bg-s2 p-3 shadow-xl">
          <label className="text-2xs uppercase tracking-[0.08em] text-fg-3" htmlFor="reviewer">Reviewer name</label>
          <input id="reviewer" value={draft} onChange={(e) => setDraft(e.target.value)} autoFocus
            className="mt-1.5 h-8 w-full rounded-md border border-line-strong bg-ink px-2 text-sm text-fg outline-none focus:border-accent" />
          <p className="mt-2 text-2xs text-fg-3">Recorded as the actor on review state events. No authentication in this local build.</p>
        </form>
      )}
    </div>
  )
}

function TopBar({ onSearch }: { onSearch: () => void }) {
  const { pathname } = useLocation()
  const { data } = useOverview()
  const section = TITLES[pathname.split('/')[1] ?? ''] ?? ''
  return (
    <header className="flex h-12 shrink-0 items-center gap-4 border-b border-line bg-s1 px-5">
      <div className="flex min-w-0 items-center gap-2 text-sm">
        <span className="text-fg-3">{data?.project.name ?? '…'}</span>
        <span className="text-fg-4">/</span>
        <span className="font-medium text-fg">{section}</span>
      </div>
      <button onClick={onSearch} className="mx-auto flex h-8 w-[360px] items-center gap-2 rounded-md border border-line bg-s2 px-2.5 text-sm text-fg-4 hover:border-line-strong hover:text-fg-3">
        <Search size={14} /> <span className="flex-1 text-left">Search the decision graph</span> <Kbd>Ctrl K</Kbd>
      </button>
      <ReviewerMenu />
    </header>
  )
}

export function Shell({ children }: { children: ReactNode }) {
  const [palette, setPalette] = useState(false)
  const navigate = useNavigate()
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); setPalette(true) }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate])
  return (
    <div className="flex h-full min-w-[1180px]">
      <Sidebar />
      <div className="flex min-w-0 flex-1 flex-col">
        <TopBar onSearch={() => setPalette(true)} />
        <main className="min-h-0 flex-1 overflow-hidden">{children}</main>
      </div>
      <EntityInspector />
      {palette && <CommandPalette onClose={() => setPalette(false)} />}
    </div>
  )
}
