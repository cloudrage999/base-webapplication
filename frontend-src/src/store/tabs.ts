import { create } from 'zustand'

// Which top-level tab is showing. AppShell owns the actual tab switching (and its sessionStorage restore); this store
// just publishes it so individual tabs can react to being switched TO.
// The platform's tabs plus the product's own (app/product.tsx), so any string.
export type TabId = string

interface TabsState {
  activeTab: TabId
  setActiveTab: (tab: TabId) => void
}

export const useTabsStore = create<TabsState>((set) => ({
  activeTab: 'home',
  setActiveTab: (tab) => set({ activeTab: tab }),
}))
