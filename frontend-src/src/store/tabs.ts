import { create } from 'zustand'

// Which top-level tab is showing. AppShell owns the actual tab switching
// (and its sessionStorage restore); this store just publishes it so
// individual tabs can react to being switched TO -- the port of the legacy
// `tabSwitched` CustomEvent that ui.js's switchTab() dispatched and
// logs.js / market-view.js / orders-core.js / ui.js each listened for.
export type TabId = 'dashboard' | 'orders' | 'marketView' | 'generateOrders' | 'configuration' | 'admin' | 'logs' | 'monitoring' | 'scenarios' | 'dbcompare' | 'team' | 'remote'

interface TabsState {
  activeTab: TabId
  setActiveTab: (tab: TabId) => void
}

export const useTabsStore = create<TabsState>((set) => ({
  activeTab: 'dashboard',
  setActiveTab: (tab) => set({ activeTab: tab }),
}))
