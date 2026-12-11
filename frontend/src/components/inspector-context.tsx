import { createContext, useCallback, useContext, useMemo, type ReactNode } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router-dom'
import type { Label } from '../api'

export interface EntityRef { id: string; label: Label; sourceId?: string }

interface Ctx {
  inspected: string | null
  inspect: (id: string | null) => void
  open: (ref: EntityRef) => void
  /** The decision the user was looking at (route /decisions/:id or ?from=), carried into sources. */
  originDecision: string | null
}
const InspectorCtx = createContext<Ctx | null>(null)

/** Inspector state lives in the URL (?inspect=ID), so every claim, evidence,
 *  issue, component and PR has a stable, shareable link on top of any page. */
export function InspectorProvider({ children }: { children: ReactNode }) {
  const [params, setParams] = useSearchParams()
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const inspected = params.get('inspect')
  const routeDecision = pathname.match(/^\/(?:decisions|reviews|impact|graph)\/(DEC-[\w-]+)/)?.[1] ?? null
  const originDecision = routeDecision ?? params.get('from')
  const inspect = useCallback((id: string | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev)
      if (id) p.set('inspect', id); else p.delete('inspect')
      return p
    }, { replace: !id })
  }, [setParams])
  const open = useCallback((ref: EntityRef) => {
    if (ref.label === 'Decision') navigate(`/decisions/${ref.id}`)
    else if (ref.label === 'Source') navigate(`/sources/${ref.id}${originDecision ? `?from=${originDecision}` : ''}`)
    else inspect(ref.id)
  }, [navigate, inspect, originDecision])
  const value = useMemo(() => ({ inspected, inspect, open, originDecision }), [inspected, inspect, open, originDecision])
  return <InspectorCtx.Provider value={value}>{children}</InspectorCtx.Provider>
}

export function useInspector() {
  const ctx = useContext(InspectorCtx)
  if (!ctx) throw new Error('InspectorProvider missing')
  return ctx
}

export const useEntityNav = () => useInspector().open

/** Link to a source anchored at an evidence record, keeping the originating decision. */
export function sourceHref(sourceId: string, evidenceId?: string, from?: string | null) {
  const p = new URLSearchParams()
  if (evidenceId) p.set('ev', evidenceId)
  if (from) p.set('from', from)
  const s = p.toString()
  return `/sources/${sourceId}${s ? `?${s}` : ''}`
}
