import { BrandName } from '@/components/BrandName'
import { useQuery } from '@tanstack/react-query'
import { UserAvatar } from '@/components/team/UserAvatar'
import { get as wsGet } from '@/features/workspace/api'
import type { Profile } from '@/features/workspace/ProfilePane'
import { TabIdContext } from '@/lib/tabActive'
import { ErrorBoundary } from '@/components/ui/ErrorBoundary'
import { lazy, memo, Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  LayoutDashboard,
  ArrowLeftRight,
  CandlestickChart,
  WandSparkles,
  SlidersHorizontal,
  ShieldCheck,
  ScrollText,
  Clapperboard,
  DatabaseZap,
  Users,
  Activity,
  ChartLine,
  LogOut,
  Sparkles,
  Rows3,
  Wind,
  Palette,
  SunMoon,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { useHoverSwitch } from '@/lib/hoverSwitch'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { useThemeStore } from '@/store/theme'
import { useCommandsStore } from '@/store/commands'
import { useTeamNav } from '@/store/teamNav'
import { usePersonalize, sortByOrder } from '@/store/personalize'
import { useSortable } from '@/lib/useSortable'
import { FxLayer } from '@/components/personalize/FxLayer'
import { ClickFxLayer } from '@/components/personalize/ClickFxLayer'
import { CursorLayer } from '@/components/personalize/CursorLayer'
import { toast } from 'sonner'
import { wsManager } from '@/lib/websocket'
import { TeamDialogs } from '@/components/team/TeamDialogs'
import { ReportViewerHost } from '@/components/team/ReportViewer'
import { ChatBubble } from '@/components/team/ChatBubble'
import { bootstrapSession, registerSessionSync } from '@/lib/session-sync'
import { useTabsStore, type TabId } from '@/store/tabs'
import { queryClient } from '@/lib/queryClient'
import { apiFetch } from '@/lib/api'
import { logoutWithDialog } from '@/lib/auth-actions'
import { useWsUnread } from '@/features/workspace/api'
import { useShortcuts } from '@/lib/useShortcuts'
import { ConfirmDialogHost } from './ConfirmDialogHost'
import { ContextMenuHost } from '@/components/ui/context-menu'
import { useTeamUi } from '@/lib/teamShare'
import { StatusBar } from './StatusBar'
import { CommandPalette, ShortcutsHelp } from './CommandPalette'
import { useTourStore } from '@/store/tour'
import { useEver } from '@/lib/useEver'
// Orders stays eager on purpose: it must be mounted from login so WebSocket
// responses keep being counted while you sit on another tab (see below).
import { OrdersTab } from '@/features/orders/OrdersTab'
import { initSvgStepping, syncAllPanelAnimations } from '@/lib/svgPause'

// Every other tab is a separate chunk loaded on first visit (and prefetched
// when the browser is idle), instead of one 845 KB bundle parsed up front.
const lazyTab = <T extends Record<string, React.ComponentType<any>>>(load: () => Promise<T>, name: keyof T) =>
  lazy(() => load().then((m) => ({ default: m[name] as React.ComponentType<any> })))
const loaders = {
  dashboard: () => import('@/features/dashboard/DashboardTab'),
  logs: () => import('@/features/logs/LogsTab'),
  admin: () => import('@/features/admin/AdminTab'),
  configuration: () => import('@/features/configuration/ConfigurationTab'),
  marketView: () => import('@/features/marketview/MarketViewTab'),
  generateOrders: () => import('@/features/generateorders/GenerateOrdersTab'),
  monitoring: () => import('@/features/monitoring/MonitoringTab'),
  scenarios: () => import('@/features/scenarios/ScenariosTab'),
  dbcompare: () => import('@/features/dbcompare/DbCompareTab'),
  team: () => import('@/features/workspace/WorkspaceTab'),
}
// Tab chunks are fetched ahead of the first click: when the browser is idle (one at a time, so start-up is never slowed) and
// the moment the pointer or keyboard reaches a tab button. A click then finds the code already there.
const TAB_LOADER: Record<string, (() => Promise<unknown>) | undefined> = {
  dashboard: loaders.dashboard, logs: loaders.logs, admin: loaders.admin, configuration: loaders.configuration,
  marketView: loaders.marketView, generateOrders: loaders.generateOrders, monitoring: loaders.monitoring, scenarios: loaders.scenarios, dbcompare: loaders.dbcompare, team: loaders.team,
}
const warmed = new Set<string>()
const warmTab = (id: string) => { if (!warmed.has(id) && TAB_LOADER[id]) { warmed.add(id); void TAB_LOADER[id]!().catch(() => warmed.delete(id)) } }
const idle = (fn: () => void) => {
  const w = window as Window & { requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number }
  if (w.requestIdleCallback) w.requestIdleCallback(fn, { timeout: 4000 })
  else setTimeout(fn, 1500)
}

/** Memoised tab body: switching tabs re-renders the shell, but a tab whose props did not change is skipped entirely
 *  (before, every mounted tab - Orders, Logs, Admin... - re-rendered on every sidebar click, which is what made it feel slow). */
// Loaded on first use, not at start-up (they are not needed for the first screen): the Personalise panel, the guided tour
// and the pointer trail (off by default). Each stays mounted after its first opening.
const PersonalizePanel = lazy(() => import('@/components/personalize/PersonalizePanel').then((m) => ({ default: m.PersonalizePanel })))
const Tour = lazy(() => import('./Tour').then((m) => ({ default: m.Tour })))
const TrailLayer = lazy(() => import('@/components/personalize/TrailLayer').then((m) => ({ default: m.TrailLayer })))

const Pane = memo(function Pane({ C, active }: { C: React.ComponentType<any>; active?: boolean }) {
  return active === undefined ? <C /> : <C active={active} />
})

const DashboardTab = lazyTab(loaders.dashboard, 'DashboardTab')
const LogsTab = lazyTab(loaders.logs, 'LogsTab')
const AdminTab = lazyTab(loaders.admin, 'AdminTab')
const ConfigurationTab = lazyTab(loaders.configuration, 'ConfigurationTab')
const MarketViewTab = lazyTab(loaders.marketView, 'MarketViewTab')
const GenerateOrdersTab = lazyTab(loaders.generateOrders, 'GenerateOrdersTab')
const MonitoringTab = lazyTab(loaders.monitoring, 'MonitoringTab')
const ScenariosTab = lazyTab(loaders.scenarios, 'ScenariosTab')
const DbCompareTab = lazyTab(loaders.dbcompare, 'DbCompareTab')
const WorkspaceTab = lazyTab(loaders.team, 'WorkspaceTab')

function TabFallback() {
  return (
    <div className="space-y-3" aria-busy="true" aria-label="Loading">
      {[0, 1, 2].map((i) => (
        <div key={i} className="h-24 rounded-2xl border border-border bg-muted/60" />
      ))}
    </div>
  )
}

const TABS: { id: TabId; label: string; icon: typeof LayoutDashboard; adminOnly?: boolean; remote?: boolean; letter: string }[] = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard, letter: 'd' },
  { id: 'orders', label: 'Orders', icon: ArrowLeftRight, letter: 'o' },
  { id: 'marketView', label: 'Market View', icon: CandlestickChart, letter: 'v' },
  { id: 'generateOrders', label: 'Generate Orders', icon: WandSparkles, letter: 'g' },
  { id: 'scenarios', label: 'Design Scenarios', icon: Clapperboard, letter: 's' },
  { id: 'dbcompare', label: 'Database Compare', icon: DatabaseZap, letter: 'b' },
  { id: 'team', label: 'Team Workspace', icon: Users, letter: 't' },
  { id: 'monitoring', label: 'Monitoring', icon: Activity, adminOnly: true, letter: 'm' },
  { id: 'configuration', label: 'Configuration', icon: SlidersHorizontal, letter: 'c' },
  { id: 'admin', label: 'Admin Panel', icon: ShieldCheck, adminOnly: true, letter: 'a' },
  { id: 'logs', label: 'Logs', icon: ScrollText, letter: 'l' },
]

export function AppShell() {
  const role = useAuthStore((s) => s.role)
  const userId = useAuthStore((s) => s.userId)
  // tabs an administrator hid for this person (Admin Panel > Tab access); remembered per user so they never flash in on load
  const hiddenKey = `ms.hiddenTabs.${userId ?? ''}`
  const [hiddenTabs, setHiddenTabsRaw] = useState<string[]>(() => { try { const v = JSON.parse(localStorage.getItem(`ms.hiddenTabs.${useAuthStore.getState().userId ?? ''}`) || '[]'); return Array.isArray(v) ? v : [] } catch { return [] } })
  const setHiddenTabs = useCallback((h: string[]) => { setHiddenTabsRaw(h); try { localStorage.setItem(hiddenKey, JSON.stringify(h)) } catch { /* kept for this visit */ } }, [hiddenKey])
  const teamUnread = useWsUnread()   // badge on the Team tab; polls every 30 s only while the window is visible
  // Survives a hard refresh (Ctrl+Shift+R): the tab you were on is restored
  // instead of always dropping back to Dashboard. Guarded so a non-admin
  // can never restore straight into the admin-only tab.
  const teamSub = useTeamNav((x) => x.sub)
  const [activeTab, setActiveTab] = useState<TabId>(() => {
    try {
      const fromUrl = new URLSearchParams(window.location.search).get('tab') as TabId | null   // "open in new tab" links carry ?tab=
      if (fromUrl && TABS.some((t) => t.id === fromUrl && (!t.adminOnly || useAuthStore.getState().role === 'admin'))) return fromUrl
      const saved = sessionStorage.getItem('marketSimActiveTab') as TabId | null
      if (saved && TABS.some((t) => t.id === saved && (!t.adminOnly || useAuthStore.getState().role === 'admin'))) return saved
    } catch {
      /* private mode -- fall through to default */
    }
    return 'dashboard'
  })
  // BUG FIX (2026-09): every tab used to be conditionally RENDERED --
  // `{activeTab === 'x' && <XTab/>}` -- combined with an AnimatePresence
  // keyed on activeTab that fully exited the old panel before mounting
  // the new one. That meant every single tab switch: (1) unmounted the
  // previous tab's whole component tree, throwing away its React state
  // and forcing every one of its queries to refetch from scratch on the
  // next visit (the loading-spinner flash), and (2) waited for an exit
  // animation to finish before the new content existed at all (the
  // blink), then popped in a freshly-built DOM tree at a possibly
  // different height (the jump/jank). The old vanilla-JS app never had
  // this problem because it built every tab's DOM ONCE at login and
  // just toggled a CSS class to show/hide it (see the old logs.js's own
  // comments -- Logs was the one tab that rebuilt on every visit, and
  // that alone was enough to cause "the tab shakes for a second").
  // Fixed here the same way: once a tab has been visited, it's added to
  // `mountedTabs` and never removed, so its component stays alive
  // (state + query cache intact) and switching is a pure CSS
  // show/hide with nothing to refetch or remount.
  //
  // PARITY: 'orders' is mounted from the start (not lazily on first visit).
  // The legacy app built the Orders panel once at login, so WebSocket
  // responses, stats, the Real-time Flow chart and the Operation Log kept
  // updating while you were on another tab -- a lazily-mounted Orders tab
  // would silently miss everything that happened before its first visit
  // (e.g. responses arriving while you sat on Configuration after Connect).
  const [mountedTabs, setMountedTabs] = useState<Set<TabId>>(() => new Set<TabId>(['dashboard', 'orders', activeTab]))

  // Publish the active tab so individual tabs can re-sync when switched TO
  // (port of the legacy `tabSwitched` event -- see lib/useTabActivation.ts).
  useEffect(() => {
    useTabsStore.getState().setActiveTab(activeTab)
  }, [activeTab])
  // hidden tabs stay mounted: pause their SVG animations (they kept the browser drawing frames for a tab nobody sees)
  useEffect(() => { syncAllPanelAnimations() }, [activeTab, mountedTabs])
  useEffect(() => { initSvgStepping() }, [])

  // Port of the legacy per-visit refresh (ui.js switchTab + each tab's
  // 'tabSwitched' listener): every time a tab is switched TO, its data is
  // re-read instead of showing whatever it fetched on first mount. Tabs here
  // stay mounted (CSS show/hide), so without this a tab like Dashboard,
  // Logs, Admin or Configuration would keep stale data until its own poll.
  // Orders re-syncs itself (see OrdersTab's useTabActivation); Market View is
  // gated by its `active` prop and Orders/Generate Orders need no refetch.
  const firstActiveRender = useRef(true)
  useEffect(() => {
    if (firstActiveRender.current) {
      firstActiveRender.current = false
      return
    }
    const keysByTab: Partial<Record<TabId, string[][]>> = {
      dashboard: [['dashboard-status'], ['kafka-my-topics']],
      logs: [['logs']],
      admin: [['admin', 'users']],
      configuration: [['config', 'hubs'], ['config', 'db']],
    }
    for (const key of keysByTab[activeTab] ?? []) {
      queryClient.invalidateQueries({ queryKey: key })
    }
  }, [activeTab])

  useEffect(() => {
    if ((navigator as Navigator & { connection?: { saveData?: boolean } }).connection?.saveData) return
    let cancelled = false
    const ids = Object.keys(TAB_LOADER)
    const next = (i: number) => { if (cancelled || i >= ids.length) return; idle(() => { warmTab(ids[i]); window.setTimeout(() => next(i + 1), 250) }) }
    next(0)
    return () => { cancelled = true }
  }, [])

  // The floating chat belongs to the page it was opened on: switching tab (or Team sub-page) closes it.
  useEffect(() => { useTeamUi.getState().setChatOpen(false) }, [activeTab, teamSub])
  const tabHref = (id: string) => { try { const u = new URL(window.location.href); u.searchParams.set('tab', id); return u.pathname + u.search } catch { return '#' } }
  const switchTab = (tab: TabId) => {
    setActiveTab(tab)
    try {
      sessionStorage.setItem('marketSimActiveTab', tab)
      const u = new URL(window.location.href); u.searchParams.set('tab', tab); window.history.replaceState(null, '', u)
    } catch {
      /* non-fatal */
    }
    setMountedTabs((prev) => (prev.has(tab) ? prev : new Set(prev).add(tab)))
  }
  // Other tabs ask for a tab switch (e.g. Orders -> Design Scenarios after a scenario was made from a file).
  const switchRef = useRef(switchTab)
  switchRef.current = switchTab
  useEffect(() => {
    const h = (e: Event) => {
      const t = (e as CustomEvent<TabId>).detail
      if (t === 'remote') {                                   // Remote Access lives in Monitoring > Infrastructure now
        try { localStorage.setItem('ms.sub.monitoring', 'infra'); localStorage.setItem('ms.sub.infra-view', 'remote') } catch { /* private mode */ }
        switchRef.current('monitoring')
        window.setTimeout(() => window.dispatchEvent(new CustomEvent('infra:view', { detail: 'remote' })), 0)
        return
      }
      switchRef.current(t)
    }
    window.addEventListener('app:navigate', h)
    return () => window.removeEventListener('app:navigate', h)
  }, [])

  // Session discovery + live session events + the WebSocket itself.
  //
  // BUG FIX (kept from the first React port): hubConnected used to default
  // to false on a fresh page load even when a genuinely live session
  // existed on the backend (Redis-backed sessions survive a frontend
  // refresh), making every hub-gated control act as if disconnected.
  //
  // PARITY: this now follows the legacy onLoginSuccess() flow instead of
  // only re-checking the hub name remembered in localStorage: the hub is
  // discovered from /api/sessions/list (so a session kept alive on logout is
  // found again on the next login, even in another browser), the Orders
  // state is restored from Redis, and the server-pushed session events
  // (hub_connected / hub_disconnected / session_ready / session_ended ...)
  // are applied to the shared session store -- see lib/session-sync.ts.
  //
  // The WebSocket connects right after login, independent of whichever tab
  // is active. AppShell only ever mounts while authenticated and unmounts on
  // logout (see App.tsx), so mount/unmount here doubles as connect/
  // disconnect on login/logout. Handlers are registered BEFORE connecting so
  // the first '__open' event is never missed.
  useEffect(() => {
    if (userId == null) return
    const unregister = registerSessionSync()
    wsManager.connect(userId)
    void bootstrapSession()
    return () => {
      unregister()
      wsManager.disconnect()
    }
  }, [userId])

  // Role changes apply at once (no re-login): the server rewrites the role in every live session and pushes "role_changed";
  // the browser also re-reads its role on load, so a change made while this tab was closed is picked up too.
  useEffect(() => {
    if (!userId) return
    const apply = (next: string, announce: boolean) => {
      const cur = useAuthStore.getState().role
      if (!next || next === cur) return
      useAuthStore.setState({ role: next as 'admin' | 'user' })
      if (next !== 'admin') {
        const t = useTabsStore.getState() as { activeTab?: string; setActiveTab?: (t: string) => void }
        if (t.activeTab && TABS.some((x) => x.id === t.activeTab && x.adminOnly)) t.setActiveTab?.('dashboard')
      }
      void queryClient.invalidateQueries()
      if (announce) toast.info(next === 'admin' ? 'You are now an administrator' : 'Your administrator rights were removed', { description: 'The change applies right away; no new sign-in is needed.' })
    }
    apiFetch<{ role: string; hidden_tabs?: string[] }>('/api/auth/me').then((m) => { apply(m.role, false); setHiddenTabs(Array.isArray(m.hidden_tabs) ? m.hidden_tabs : []) }).catch(() => {})
    const offRole = wsManager.subscribe('role_changed', (m) => apply(String(m.role ?? ''), true))
    // an administrator changed which tabs this person sees: applies at once
    const offTabs = wsManager.subscribe('tabs_changed', (m) => {
      setHiddenTabs(Array.isArray(m.hidden) ? (m.hidden as string[]) : [])
      toast.info('Your tabs were changed by an administrator')
    })
    return () => { offRole(); offTabs() }
  }, [userId, setHiddenTabs])

  // Another administrator changed something global (System Configuration, users): tell this admin and refresh the data live.
  useEffect(() => {
    if (role !== 'admin') return
    return wsManager.subscribe('admin_event', (m) => {
      const topic = String(m.topic ?? '')
      if (topic === 'system_config') void queryClient.invalidateQueries({ queryKey: ['admin', 'system-config'] })
      if (topic === 'users') void queryClient.invalidateQueries({ queryKey: ['admin', 'users'] })
      void queryClient.invalidateQueries({ queryKey: ['ws'] })
      toast.info(String(m.summary ?? 'An administrator changed the system'), { description: 'Values on your screen were refreshed.' })
    })
  }, [role])

  // Port of main.js's beforeunload guard: warn before closing/reloading
  // while connected to a hub.
  useEffect(() => {
    const handler = (event: BeforeUnloadEvent) => {
      if (useSessionStore.getState().hubConnected) {
        event.preventDefault()
        event.returnValue = 'You are connected to a hub. Are you sure you want to leave?'
        return event.returnValue
      }
    }
    window.addEventListener('beforeunload', handler)
    return () => window.removeEventListener('beforeunload', handler)
  }, [])

  const tabOrder = usePersonalize((s) => s.tabOrder)
  // on-demand pieces: mounted from their first use on (see the lazy() declarations above)
  const personalizeEver = useEver(usePersonalize((s) => s.panelOpen))
  const trailEver = useEver(usePersonalize((s) => s.trail !== 'off'))
  const tourEver = useEver(useTourStore((s) => s.open))
  useEffect(() => { usePersonalize.getState().bindUser(userId) }, [userId])
  // Saved order wins; tabs added later keep their natural place after the known ones. Alt+index follows the visible order.
  // Remote Access shows only for administrators and for people an administrator shared at least one server with
  const visibleTabs = useMemo(() => {
    const ok = TABS.filter((t) => (!t.adminOnly || role === 'admin') && (role === 'admin' || !hiddenTabs.includes(t.id)))
    return sortByOrder(ok.length ? ok : TABS.filter((t) => !t.adminOnly), tabOrder)
  }, [role, tabOrder, hiddenTabs])
  // the tab on screen was hidden (now, or before this visit): go to the first tab this person has
  useEffect(() => { if (visibleTabs.length && !visibleTabs.some((t) => t.id === activeTab)) switchTab(visibleTabs[0].id) }, [visibleTabs, activeTab]) // eslint-disable-line react-hooks/exhaustive-deps
  const [announce, setAnnounce] = useState('')
  const sortable = useSortable({
    ids: visibleTabs.map((t) => t.id),
    axis: 'y',
    onReorder: (order) => usePersonalize.getState().set({ tabOrder: order }),
    onAnnounce: setAnnounce,
    label: (id) => TABS.find((t) => t.id === id)?.label ?? id,
  })

  // Warm the other tab chunks once the browser is idle so the first click on
  // any tab is instant (the split only defers parsing, it never makes you wait).
  useEffect(() => {
    const ric: (cb: () => void) => void = (window as any).requestIdleCallback ?? ((cb: () => void) => setTimeout(cb, 1500))
    ric(() => {
      Object.values(loaders).forEach((l) => void l())
    })
  }, [])

  // ── Command palette registry (navigation + help; Personalise already has its own button in the top bar) ─────────────
  const theme = useThemeStore()
  useEffect(() => {
    const nav = visibleTabs.map((t, i) => ({
      id: `go-${t.id}`,
      title: `Go to ${t.label}`,
      group: 'Navigate',
      keywords: t.id,
      hint: t.letter.toUpperCase(),
      icon: t.icon,
      run: () => switchTab(t.id),
      // keep the index shortcut discoverable
      ...(i < 9 ? {} : {}),
    }))
    const prefs = [
      { id: 'tour', title: 'Quick tour of this section', group: 'Help', keywords: 'tour guide tutorial walkthrough help intro', icon: Sparkles, run: () => { useCommandsStore.getState().setOpen(false); window.setTimeout(() => useTourStore.getState().start(), 150) } },
      { id: 'help', title: 'Show keyboard shortcuts', group: 'Help', hint: '?', run: () => useCommandsStore.getState().setHelpOpen(true) },
      { id: 'personalise', title: 'Personalise…', group: 'Look', keywords: 'theme colour color accent font cursor effects motion appearance', icon: Palette, run: () => usePersonalize.getState().setPanelOpen(true) },
      { id: 'light-dark', title: 'Switch light / dark', group: 'Look', keywords: 'theme dark light mode night', icon: SunMoon, run: () => { const t = useThemeStore.getState(); t.setTheme(t.isDark ? 'light' : 'dark') } },
    ]
    return useCommandsStore.getState().register('shell', [...nav, ...prefs])
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleTabs, theme.compact, theme.reduceMotion])

  const shortcutOpts = useMemo(
    () => ({
      goByLetter: (l: string) => {
        const t = visibleTabs.find((x) => x.letter === l)
        if (t) switchTab(t.id)
        return !!t
      },
      goByIndex: (i: number) => {
        const t = visibleTabs[i]
        if (t) switchTab(t.id)
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [visibleTabs],
  )
  useShortcuts(shortcutOpts)

  // ── Sidebar tabs (WAI-ARIA tabs, vertical: roving tabindex, Up/Down/Home/End keys) ────
  const barRef = useRef<HTMLDivElement>(null)
  const btnRefs = useRef<Record<string, HTMLElement | null>>({})
  const [indicator, setIndicator] = useState({ top: 0, height: 0, ready: false })
  // hover to open: the highlight follows the mouse, and the section opens after a short rest on it (a slightly longer rest
  // than sub-tabs, so moving the mouse down the rail to reach a section does not open the ones in between)
  const tabDelay = usePersonalize((p) => p.tabDelay)
  const navHover = useHoverSwitch<TabId>((id) => { if (id !== activeTab) switchTab(id) }, tabDelay)
  const navTarget = navHover.hover ?? activeTab

  const measure = useCallback(
    (animate: boolean) => {
      const el = btnRefs.current[navTarget]
      if (!el) return
      setIndicator((prev) => ({ top: el.offsetTop, height: el.offsetHeight, ready: animate || prev.ready }))
    },
    [navTarget],
  )

  // First placement happens before paint with no transition (so it never
  // visibly slides in from 0); every later change animates.
  useLayoutEffect(() => {
    measure(false)
    const id = requestAnimationFrame(() => setIndicator((p) => ({ ...p, ready: true })))
    return () => cancelAnimationFrame(id)
  }, [measure, role, tabOrder])

  useEffect(() => {
    const re = () => measure(true)
    window.addEventListener('resize', re)
    const ro = barRef.current ? new ResizeObserver(re) : null
    if (barRef.current) ro?.observe(barRef.current)
    document.fonts?.ready.then(re).catch(() => {})
    return () => {
      window.removeEventListener('resize', re)
      ro?.disconnect()
    }
  }, [measure])

  const onTabKey = (e: React.KeyboardEvent, idx: number) => {
    let next = -1
    if (e.key === 'ArrowDown') next = (idx + 1) % visibleTabs.length
    else if (e.key === 'ArrowUp') next = (idx - 1 + visibleTabs.length) % visibleTabs.length
    else if (e.key === 'Home') next = 0
    else if (e.key === 'End') next = visibleTabs.length - 1
    if (next < 0) return
    e.preventDefault()
    const t = visibleTabs[next]
    switchTab(t.id)
    btnRefs.current[t.id]?.focus()
  }

  const username = useAuthStore((s) => s.username)
  const me = useQuery({ queryKey: ['ws', 'profile'], queryFn: () => wsGet<Profile>('/profile'), staleTime: 5 * 60_000, retry: false })
  const openProfile = () => { useTeamNav.getState().setSub('profile'); switchTab('team') }

  const panel = (id: TabId, node: React.ReactNode) =>
    mountedTabs.has(id) ? (
      <div key={id} role="tabpanel" id={`panel-${id}`} aria-labelledby={`tab-${id}`} hidden={activeTab !== id} tabIndex={-1}>
        <TabIdContext.Provider value={id}><ErrorBoundary label={id}><Suspense fallback={<TabFallback />}>{node}</Suspense></ErrorBoundary></TabIdContext.Provider>
      </div>
    ) : null

  return (
    <div className="app-frame mx-auto flex h-[100dvh] max-w-[1800px] flex-col overflow-hidden px-3 py-3 md:px-5">
      <a href="#main-panel" className="sr-only focus:not-sr-only focus:absolute focus:z-50 focus:rounded-md focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>

      <div className="flex min-h-0 flex-1 items-stretch gap-3">
      {/* Sidebar tabs: a slim icon rail that opens to show labels on hover or keyboard focus. It overlays the page
          (the reserved column never changes width), so opening it never shifts the content. */}
      <nav data-tour="nav" aria-label="Main sections" className="relative z-40 h-full w-14 shrink-0 md:w-16">
        <div className="group/side glass-bar absolute inset-y-0 start-0 flex w-14 flex-col overflow-hidden rounded-2xl border border-border shadow-card transition-[width] duration-150 ease-out hover:w-56 hover:shadow-glow has-[:focus-visible]:w-56 has-[:focus-visible]:shadow-glow md:w-16 md:hover:w-56 md:has-[:focus-visible]:w-56">
          <div className="flex items-center gap-3 px-3 pb-1 pt-3">
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-gradient-primary text-white shadow-glow">
              <ChartLine className="h-5 w-5" aria-hidden />
            </span>
            <span className="whitespace-nowrap text-sm font-extrabold text-gray-900 opacity-0 transition-opacity duration-100 group-hover/side:opacity-100 group-has-[:focus-visible]/side:opacity-100">
              <BrandName />
            </span>
          </div>
          <div ref={barRef} role="tablist" aria-orientation="vertical" aria-label="Main sections" onPointerLeave={navHover.leaveBar} className="relative flex min-h-0 flex-1 flex-col gap-1 overflow-y-auto overflow-x-hidden px-2 py-2">
            <span
              aria-hidden
              className={cn(
                'pointer-events-none absolute start-2 end-2 top-0 z-0 rounded-xl bg-fill-primary shadow-glow',
                indicator.ready ? 'transition-[transform,height] duration-150 ease-out' : '',
              )}
              style={{ height: indicator.height, transform: `translateY(${indicator.top}px)`, opacity: indicator.ready ? 1 : 0 }}
            />
            {visibleTabs.map((tab, i) => {
              const Icon = tab.icon
              const active = tab.id === activeTab
              return (
                <a
                  key={tab.id}
                  href={tabHref(tab.id)}
                  draggable={false}
                  {...(({ ref: sref, ...h }) => ({ ...h, ref: (el: HTMLAnchorElement | null) => { btnRefs.current[tab.id] = el; sref(el as unknown as HTMLButtonElement | null) } }))(sortable.handlers(tab.id))}
                  role="tab"
                  id={`tab-${tab.id}`}
                  aria-selected={active}
                  aria-controls={`panel-${tab.id}`}
                  tabIndex={active ? 0 : -1}
                  onClick={(e) => {
                    // a real link: Ctrl/Cmd/Shift-click, middle-click and the browser's right-click menu open the tab in a new browser tab
                    if (e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1) return
                    e.preventDefault(); switchTab(tab.id)
                  }}
                  onPointerEnter={(e) => { warmTab(tab.id); navHover.enter(tab.id, e) }}
                  onPointerLeave={navHover.leaveTab}
                  onFocus={() => warmTab(tab.id)}
                  onKeyDown={(e) => { if (!e.altKey) onTabKey(e, i) }}
                  aria-label={tab.label}
                  className={cn(
                    'sortable-item group/tab relative z-10 flex items-center gap-3 whitespace-nowrap rounded-xl px-3 py-2.5 text-sm font-semibold transition-colors duration-75',
                    tab.id === navTarget ? 'text-white' : 'text-gray-600 hover:text-gray-900',
                  )}
                >
                  <span className="relative shrink-0">
                    <Icon className="h-5 w-5 transition-transform duration-100 group-hover/tab:scale-110" aria-hidden />
                    {tab.id === 'team' && teamUnread > 0 && (
                      <span aria-label={`${teamUnread} unread team notifications`} className="absolute -end-2 -top-2 min-w-[1rem] rounded-full bg-danger px-1 text-center text-[9px] font-bold leading-4 text-white group-hover/side:hidden group-has-[:focus-visible]/side:hidden">{teamUnread > 99 ? '99+' : teamUnread}</span>
                    )}
                  </span>
                  <span className="opacity-0 transition-opacity duration-100 group-hover/side:opacity-100 group-has-[:focus-visible]/side:opacity-100">{tab.label}</span>
                  {tab.id === 'team' && teamUnread > 0 && (
                    <span className="ms-auto hidden min-w-[1.1rem] rounded-full bg-danger px-1 text-center text-[10px] font-bold leading-[1.1rem] text-white group-hover/side:inline-block group-has-[:focus-visible]/side:inline-block">{teamUnread > 99 ? '99+' : teamUnread}</span>
                  )}
                </a>
              )
            })}
          </div>
        </div>
      </nav>

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
      {/* One compact top row: brand | actions (the tabs live in the sidebar). (The old layout spent
          ~230 px of height on a header card, a tab bar and a per-tab gradient banner.) */}
      <div className="app-topmask shrink-0">
      <header className="glass-bar flex flex-wrap items-center gap-2 rounded-2xl border border-border px-2 py-1.5 shadow-card xl:flex-nowrap">
        <div className="flex items-center gap-2 px-2 text-base font-extrabold text-gray-900">
          <h1 className="whitespace-nowrap">
            <BrandName />
          </h1>
        </div>

        <div className="ms-auto flex items-center gap-1 pe-1">
          <button
            type="button"
            onClick={() => usePersonalize.getState().setPanelOpen(true)}
            className="flex items-center rounded-lg p-2 text-gray-600 hover:bg-muted"
            data-tour="personalise" aria-label="Personalise"
            title="Personalise: pointer, accent colour, layout"
          >
            <Sparkles className="h-4 w-4" aria-hidden />
          </button>
          <button type="button" data-tour="profile" onClick={openProfile} className="flex items-center gap-2 rounded-lg px-2 py-1 hover:bg-muted" aria-label={`Open your profile (${username})`}>
            <UserAvatar uid={me.data?.user_id ?? userId ?? undefined} ver={me.data?.avatar_ver ?? 0} name={me.data?.display_name || username || '?'} emoji={me.data?.avatar_emoji} color={me.data?.avatar_color} size={28} />
            <span className="hidden text-sm font-semibold text-gray-900 lg:inline">{username}</span>
            <span className="hidden rounded-full bg-muted px-2 py-0.5 text-[11px] font-semibold uppercase text-gray-600 lg:inline">{role}</span>
          </button>
          <button type="button" onClick={() => logoutWithDialog()} className="rounded-lg p-2 text-danger hover:bg-danger-light" aria-label="Log out" title="Log out">
            <LogOut className="h-4 w-4" aria-hidden />
          </button>
        </div>
      </header>
      </div>

      {(activeTab === 'orders' || activeTab === 'marketView' || activeTab === 'scenarios') && <div className="shrink-0"><StatusBar onNavigate={switchTab} /></div>}

      {/* Tab panes stay mounted and are shown/hidden with the `hidden`
          attribute only: switching is a pure show/hide with nothing to
          refetch or remount, and there is deliberately NO entrance
          animation (the old fade flashed the whole window). */}
      {/* Only this pane scrolls: the sidebar and the top bar stay fixed in place (demand 6). */}
      <main id="main-panel" tabIndex={-1} data-scroll-root className="app-scroll min-h-0 flex-1 overflow-y-auto overflow-x-hidden outline-none">
        {panel('dashboard', <Pane C={DashboardTab} />)}
        {panel('logs', <Pane C={LogsTab} />)}
        {mountedTabs.has('orders') && (
          <div role="tabpanel" id="panel-orders" aria-labelledby="tab-orders" hidden={activeTab !== 'orders'} tabIndex={-1}>
            <TabIdContext.Provider value="orders"><ErrorBoundary label="orders"><Pane C={OrdersTab} /></ErrorBoundary></TabIdContext.Provider>
          </div>
        )}
        {panel('marketView', <Pane C={MarketViewTab} active={activeTab === 'marketView'} />)}
        {panel('generateOrders', <Pane C={GenerateOrdersTab} />)}
        {panel('scenarios', <Pane C={ScenariosTab} active={activeTab === 'scenarios'} />)}
        {panel('dbcompare', <Pane C={DbCompareTab} active={activeTab === 'dbcompare'} />)}
        {panel('team', <Pane C={WorkspaceTab} />)}
        {panel('configuration', <Pane C={ConfigurationTab} />)}
        {panel('monitoring', <Pane C={MonitoringTab} active={activeTab === 'monitoring'} />)}
        {panel('admin', <Pane C={AdminTab} />)}
      </main>
      </div>
      </div>

      <div aria-live="polite" role="status" className="sr-only">{announce}</div>
      {personalizeEver && <Suspense fallback={null}><PersonalizePanel /></Suspense>}
      <CursorLayer />
      <TeamDialogs />
      <ReportViewerHost />
      {!(activeTab === 'team' && teamSub === 'chat') && <ChatBubble userId={userId ?? undefined} />}   {/* the full chat is already on screen */}
      <FxLayer />
      {trailEver && <Suspense fallback={null}><TrailLayer /></Suspense>}
      <ClickFxLayer />
      <ConfirmDialogHost />
      <ContextMenuHost />
      <CommandPalette />   {/* Ctrl+K: it was built and its commands registered, but never put on screen */}
      <ShortcutsHelp />
      {tourEver && <Suspense fallback={null}><Tour /></Suspense>}
    </div>
  )
}
