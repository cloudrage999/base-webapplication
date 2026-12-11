import { useEffect, useRef } from 'react'
import { useTabsStore, type TabId } from '@/store/tabs'

/**
 * Runs `callback` every time `tab` is switched TO (not on first mount, and
 * not while it merely stays active). Port of the legacy
 *   window.addEventListener('tabSwitched', evt => { if (evt.detail.tabName === ...) ... })
 * pattern. Tabs stay mounted in this app (CSS show/hide, see AppShell), so
 * "the tab was opened again" is no longer implied by a mount -- this hook
 * is how a tab re-syncs its data on every visit like the legacy app did.
 */
export function useTabActivation(tab: TabId, callback: () => void) {
  const cbRef = useRef(callback)
  cbRef.current = callback
  useEffect(() => {
    let prev = useTabsStore.getState().activeTab
    return useTabsStore.subscribe((state) => {
      const next = state.activeTab
      if (next === prev) return
      const wasActive = prev === tab
      prev = next
      if (next === tab && !wasActive) cbRef.current()
    })
  }, [tab])
}
