import { createContext, useContext } from 'react'
import { useTabsStore, type TabId } from '@/store/tabs'

// Tabs stay mounted (hidden) after their first visit so they keep their state. That also kept every
// tab's polling queries alive in the background. A panel provides its id here; polling hooks use
// useTabPoll() so a hidden tab (or a hidden browser window) stops hitting the backend.
export const TabIdContext = createContext<TabId | null>(null)

export function useTabActive(): boolean {
  const id = useContext(TabIdContext)
  const active = useTabsStore((s) => id === null || s.activeTab === id)
  return active && (typeof document === 'undefined' || !document.hidden)
}

/** refetchInterval value: `ms` while this tab is showing, otherwise false (no polling). */
export function useTabPoll(ms: number): number | false {
  return useTabActive() ? ms : false
}

/** Same as useTabPoll but returns a function, for components with several polling queries. */
export function useTabPollFn(): (ms: number) => number | false {
  const a = useTabActive()
  return (ms) => (a ? ms : false)
}
