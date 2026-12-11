import { CircleCheck, TriangleAlert } from 'lucide-react'
import { createContext, useCallback, useContext, useState, type ReactNode } from 'react'

type Toast = { id: number; tone: 'ok' | 'error'; title: string; body?: string }
const Ctx = createContext<(t: Omit<Toast, 'id'>) => void>(() => {})

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const push = useCallback((t: Omit<Toast, 'id'>) => {
    const id = Date.now() + Math.random()
    setToasts((ts) => [...ts, { ...t, id }])
    setTimeout(() => setToasts((ts) => ts.filter((x) => x.id !== id)), 5000)
  }, [])
  return (
    <Ctx.Provider value={push}>
      {children}
      <div className="pointer-events-none fixed right-5 bottom-5 z-[60] flex w-[360px] flex-col gap-2" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className="fade-in pointer-events-auto flex gap-2.5 rounded-lg border border-line-strong bg-s3 p-3 shadow-xl">
            {t.tone === 'ok' ? <CircleCheck size={16} className="mt-px shrink-0 text-ok" /> : <TriangleAlert size={16} className="mt-px shrink-0 text-bad" />}
            <div className="min-w-0">
              <div className="text-sm font-medium text-fg">{t.title}</div>
              {t.body && <div className="mt-0.5 text-xs text-fg-2">{t.body}</div>}
            </div>
          </div>
        ))}
      </div>
    </Ctx.Provider>
  )
}

export const useToast = () => useContext(Ctx)
