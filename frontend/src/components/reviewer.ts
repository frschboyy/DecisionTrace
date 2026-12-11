import { useSyncExternalStore } from 'react'

const KEY = 'decisiontrace.reviewer'
const DEFAULT = 'Alex Rivera'
const listeners = new Set<() => void>()

const read = () => localStorage.getItem(KEY) || DEFAULT

export function useReviewer(): [string, (name: string) => void] {
  const name = useSyncExternalStore((cb) => { listeners.add(cb); return () => listeners.delete(cb) }, read)
  const set = (value: string) => { localStorage.setItem(KEY, value); listeners.forEach((l) => l()) }
  return [name, set]
}
