import { useEffect, useState } from 'react'

// useState that survives a hard refresh (Ctrl+Shift+R) via sessionStorage.
// Used for filter/search inputs on server-driven tabs (Logs, Admin) whose
// data refetches on its own but whose *view settings* would otherwise reset.
export function usePersistedState<T>(key: string, initial: T) {
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = sessionStorage.getItem(key)
      return raw !== null ? (JSON.parse(raw) as T) : initial
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      sessionStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* quota / private mode -- non-fatal */
    }
  }, [key, value])
  return [value, setValue] as const
}
