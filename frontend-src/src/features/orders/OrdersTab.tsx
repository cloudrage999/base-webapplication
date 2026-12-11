import { Hint } from '@/components/ui/hint'
import { chartInfo } from '@/lib/chartInfo'
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Share2, ListFilter, Check } from 'lucide-react'
import { MarketDay } from './MarketDay'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { MessageTypesDialog } from './MessageTypesDialog'
import { shareToTeam, useOrdersInbox } from '@/lib/teamShare'
import { m } from 'motion/react'
import { toast } from 'sonner'
import type { Chart as ChartJS } from 'chart.js'
import {
  ActivityIcon,
  ChevronDown,
  ChevronUp,
  Layers,
  Pause,
  PenSquare,
  Play,
  RotateCcw,
  Send,
  SkipBack,
  SkipForward,
  Trash2,
  FolderOpen,
  Search,
  X,
  Clock,
  Zap,
  AlertTriangle,
  ChevronsDown,
  FileStack,
  FileCode2,
  History,
  BarChart3,
  PieChart,
  ClipboardList,
  ArrowLeftRight,
} from 'lucide-react'
import { apiFetch, ApiError } from '@/lib/api'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { useSessionStore } from '@/store/session'
import { useTabsStore } from '@/store/tabs'
import { logOperation, clearOperationLog, useOpLogStore } from '@/store/oplog'
import { useTabActivation } from '@/lib/useTabActivation'
import { useTabActive } from '@/lib/tabActive'
import { refreshSessionInfo } from '@/lib/session-sync'
import { wsManager } from '@/lib/websocket'
import { idbGet, idbSet } from '@/lib/idb'
import { confirmDialog } from '@/store/confirm'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Badge } from '@/components/ui/badge'
import { Combobox, DateTimePicker } from '@/components/ui/pickers'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import { formatSleDateTime, restampLines } from './restamp'
import { DetectBadge, ParsedTable, useDetected, type Detected } from './DetectedMessage'
// Chart.js (~65 kB gzip) is loaded when the charts first render, not up front.
const DistributionPie = lazy(() => import('./OrderCharts').then((m) => ({ default: m.DistributionPie })))
const DistributionBars = lazy(() => import('./OrderCharts').then((m) => ({ default: m.DistributionBars })))
const FlowLineChart = lazy(() => import('./OrderCharts').then((m) => ({ default: m.FlowLineChart })))
import { BulkProgress } from './BulkProgress'
import { StatTile, OperationLogPanel, ParsedOrderEditor, ActionFieldsForm } from './OrderWidgets'
import { MessageInspector, type InspectTarget } from '@/features/inspector/MessageInspector'
import { useLiveStore } from '@/store/live'
import { markRecording } from '@/lib/recordMarker'
import { readLinesStreaming, linesToBlob, uploadFileRaw } from '@/lib/bigfile'
import { FieldGrid, OrderHistoryCard, loadParsed, type HistoryActions, type HistoryItem, type ResponseEntry as ResponseEntryLocal } from './OrderParts'
import type {
  ActiveBulkJobResponse,
  BulkSendCompleteMsg,
  BulkSendProgressMsg,
  MessageFieldDef,
  MessageStructureResponse,
  OrderResponseWsMsg,
  OrderStatistics,
  ParseMessageResponse,
  SendBulkStartResponse,
  SendOrderResponse,
  SessionInfo,
  SessionRestoreResponse,
} from '@/types/api'

// Port of orders-state.js + orders-core.js + orders-responses.js -- CORE
// SLICE (file load/preview/nav, single + parsed-edit send, bulk send with
// live progress/abort via the async job + WebSocket-completion pattern,
// live response counting exactly matching the hub protocol rules, order
// history with Modify(0002)/Cancel(0003), session status). Order-history
// server paging/search and the pie/line/flow charts are the next slice --
// this one covers the actual trading workflow end to end.
//
// One deliberate difference from the legacy DOM version: that file went
// to considerable effort (documented in its own comments, including a
// benchmark that didn't pan out) hand-batching DOM writes to keep raw
// insertBefore/appendChild calls cheap at high response volume. React's
// diffing does the equivalent job here, so none of that manual batching
// machinery is needed -- but it does mean very high sustained volumes
// (thousands of responses/sec) haven't been benchmarked against a real
// browser the way the original was.

import { NSC_MESSAGE_TYPES, MIN_ADMIN_PREFIX, MAX_ORDER_HISTORY, SINGLE_OCCURRENCE_TYPES, FLOW_BUFFER_SECONDS, FLOW_STORAGE_KEY, FLOW_WINDOW_KEY, FLOW_TICK_MS, RATE_WINDOW_SECONDS, ORDER_HISTORY_PAGE_SIZE, RESTORE_COOLDOWN_MS, FlowBucket, zeroBucket, normalizeOrderId, ServerOrderRecord, toHistoryItem } from './ordersHelpers'


/** Files with more lines than this are not streamed back into the tab after a refresh (they stay on the server). */
const HELD_RESTORE_LINES = 200_000

export function OrdersTab() {
  const authToken = useAuthStore((s) => s.authToken)
  const userId = useAuthStore((s) => s.userId)
  const { currentHubName, hubConnected, wsConnected, sessionStatus, restoreNonce, resetNonce } = useSessionStore()

  // File / navigation
  const [bulkOrders, setBulkOrders] = useState<string[]>([])
  // Very large files live ONLY on the server (the tab would run out of memory): the browser keeps just their line count and
  // fetches the line being previewed. serverTotal === null means the usual in-browser file.
  const [serverTotal, setServerTotal] = useState<number | null>(null)
  const serverHeldRef = useRef(false)
  const holdOnServer = (n: number | null) => { serverHeldRef.current = n !== null; if (n !== null) orderCountRef.current = n; setServerTotal(n) }
  const orderCount = serverTotal ?? bulkOrders.length
  const [typesOpen, setTypesOpen] = useState(false)
  // A file loaded before any hub is connected is stored (and analysed) on the server under a staging name, so it can be inspected and
  // its message types chosen right away; it moves to the hub when one is connected.
  const STAGING = '_unbound'
  const batchHub = currentHubName || STAGING
  const stagedRef = useRef(false)
  const [typeBadge, setTypeBadge] = useState('')
  const keepDiffs = true   // stamping always keeps the time differences between orders: the first order gets the picked time, the rest keep their distance from it
  useEffect(() => {          // a hub got connected while the file waits under the staging name: move it there
    if (!currentHubName || !stagedRef.current) return
    stagedRef.current = false
    apiFetch('/api/batch/rebind', { method: 'POST', body: { from_hub: STAGING, to_hub: currentHubName } })
      .then(() => { serverBatchSyncedRef.current = true; batchIdRef.current = `${userId}_${currentHubName}` })
      .catch(() => { serverBatchSyncedRef.current = false })
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentHubName])
  const orderCountRef = useRef(0)
  orderCountRef.current = orderCount
  const [restamping, setRestamping] = useState(false)
  const segRef = useRef({ done: 0, total: 0 })          // multi-segment send: what earlier segments already did / the grand total
  const heldStopRef = useRef(false)
  const [fileInfo, setFileInfo] = useState('')
  const [currentOrderIndex, setCurrentOrderIndex] = useState(-1) // last SENT index
  const [previewOrderIndex, setPreviewOrderIndex] = useState(-1) // browse cursor
  const batchIdRef = useRef<string | null>(null)

  // Compose / parse box
  const [rawOrderInput, setRawOrderInput] = useState('')
  const [parsedOrder, setParsedOrder] = useState<{
    messageType: string
    structure: MessageFieldDef[]
    fields: Record<string, string>
  } | null>(null)
  const [sendingSingle, setSendingSingle] = useState(false)
  const detected = useDetected(rawOrderInput)                       // SLE / RLC auto-detection of whatever is in the box
  const [genericParsed, setGenericParsed] = useState<Detected | null>(null)

  // Bulk send
  const [sendN, setSendN] = useState('10')
  const [bulkSending, setBulkSendingState] = useState(false)
  // A short send (a few orders) is over before the Stop button and the progress card would be worth showing: they appear only when a send
  // has lasted a moment, so the layout does not flash and jump.
  const [slowSend, setSlowSend] = useState(false)
  const bulkSendingNow = bulkSending
  useEffect(() => {
    if (!bulkSendingNow) { setSlowSend(false); return }
    const t = setTimeout(() => setSlowSend(true), 900)
    return () => clearTimeout(t)
  }, [bulkSendingNow])
  const [stopping, setStopping] = useState(false)
  const [bulkProgress, setBulkProgress] = useState({ done: 0, total: 0 })
  const activeBulkJobIdRef = useRef<string | null>(null)
  const bulkJobResolversRef = useRef<Map<string, (msg: BulkSendCompleteMsg) => void>>(new Map())
  const bulkJobSentSoFarRef = useRef(0)
  // 'bulk_send_complete' can arrive BEFORE the POST that started the job has
  // even returned its job_id (small/fast jobs), so completions are remembered
  // by id and the waiter checks here first.
  const bulkCompletedRef = useRef<Map<string, BulkSendCompleteMsg>>(new Map())

  // Stats + history
  const [orderStats, setOrderStats] = useState<OrderStatistics>({ sent: 0, accepted: 0, rejected: 0, executed: 0, pending: 0 })
  const [history, setHistory] = useState<HistoryItem[]>([])
  const countedResponsesRef = useRef<Map<string, Set<string>>>(new Map())
  const respondedOrderIdsRef = useRef<Set<string>>(new Set())
  const acceptedResponseRawRef = useRef<Map<string, string>>(new Map())

  // Modify/Cancel
  const [actionState, setActionState] = useState<{
    mode: 'modify' | 'cancel'
    orderId: string
    structure: MessageFieldDef[]
    fields: Record<string, string>
    locked: Set<string>
  } | null>(null)
  const [actionSending, setActionSending] = useState(false)

  const fileInputRef = useRef<HTMLInputElement>(null)
  // Latest-value mirrors: restore/resume run from async callbacks and must
  // see values they just set before React has re-rendered.
  const currentIndexRef = useRef(-1)
  currentIndexRef.current = currentOrderIndex
  const bulkOrdersRef = useRef<string[]>([])
  bulkOrdersRef.current = bulkOrders

  // Order History server paging / exact-ID search (legacy orderHistory* globals)
  const [historyOffset, setHistoryOffset] = useState(0)
  const [historyHasMore, setHistoryHasMore] = useState(false)
  const [historyLoadingMore, setHistoryLoadingMore] = useState(false)
  const [searchInput, setSearchInput] = useState('')
  const [searchActive, setSearchActive] = useState(false)
  const [searchStatus, setSearchStatus] = useState('')
  const searchActiveRef = useRef(false)

  // Bulk order date/time re-stamping UI
  const [datetimeInput, setDatetimeInput] = useState('')
  const [datetimeStatus, setDatetimeStatus] = useState('')
  // Always-latest function refs: the restore / resume paths are invoked from
  // long-lived callbacks (store events, timers) that would otherwise keep the
  // closure of the render they were created in -- e.g. a syncStatsFromServer
  // that still thinks no hub is selected.
  const refreshHistoryRef = useRef<() => Promise<void>>(async () => {})
  const restoreImplRef = useRef<() => Promise<void>>(async () => {})

  // ── Real-time Flow / Live Rates ──────────────────────────────────────
  const flowBucketsRef = useRef<FlowBucket[]>([])
  const flowCurrentBucketRef = useRef<FlowBucket | null>(null)
  const [flowWindowSeconds, setFlowWindowSeconds] = useState(60)
  const flowWindowRef = useRef(60)
  const lineChartRef = useRef<ChartJS<'line'> | null>(null)
  const [rateSend, setRateSend] = useState(0)
  const [rateRecv, setRateRecv] = useState(0)

  // ── Operation Log (shared store -- see store/oplog.ts) ────────────────
  // Any module (WebSocket handlers, Configuration, session sync) can now
  // write to it, and it survives refresh via sessionStorage like the legacy
  // log did.
  const operationLog = useOpLogStore((st) => st.entries)
  const logListRef = useRef<HTMLDivElement>(null)
  const logAutoScrollRef = useRef(true)
  useEffect(() => {
    if (logAutoScrollRef.current && logListRef.current) {
      logListRef.current.scrollTop = logListRef.current.scrollHeight
    }
  }, [operationLog])

  // Restore the flow buffer once on mount (the operation log restores itself in its store)
  useEffect(() => {
    try {
      const rawFlow = sessionStorage.getItem(FLOW_STORAGE_KEY)
      const saved: FlowBucket[] = rawFlow ? JSON.parse(rawFlow) : []
      const nowSec = Math.floor(Date.now() / 1000)
      if (Array.isArray(saved) && saved.length > 0) {
        const lastT = saved[saved.length - 1].t
        const fillFrom = Math.max(lastT + 1, nowSec - FLOW_BUFFER_SECONDS + 1)
        for (let t = fillFrom; t <= nowSec; t++) saved.push(zeroBucket(t))
        flowBucketsRef.current = saved.slice(-FLOW_BUFFER_SECONDS)
      }
      const rawWindow = sessionStorage.getItem(FLOW_WINDOW_KEY)
      if (rawWindow) {
        const w = parseInt(rawWindow, 10) || 60
        setFlowWindowSeconds(w)
        flowWindowRef.current = w
      }
    } catch {
      /* corrupt/missing snapshot -- start fresh */
    }
  }, [])

  const flowAdvanceTo = (nowSec: number) => {
    if (!flowCurrentBucketRef.current) {
      flowCurrentBucketRef.current = zeroBucket(nowSec)
      return
    }
    if (flowCurrentBucketRef.current.t === nowSec) return
    flowBucketsRef.current.push(flowCurrentBucketRef.current)
    const fillFrom = Math.max(flowCurrentBucketRef.current.t + 1, nowSec - FLOW_BUFFER_SECONDS + 1)
    for (let t = fillFrom; t < nowSec; t++) flowBucketsRef.current.push(zeroBucket(t))
    flowCurrentBucketRef.current = zeroBucket(nowSec)
    if (flowBucketsRef.current.length > FLOW_BUFFER_SECONDS) {
      flowBucketsRef.current = flowBucketsRef.current.slice(-FLOW_BUFFER_SECONDS)
    }
  }

  const flowRecordEvent = useCallback((field: 'sent' | 'accepted' | 'rejected' | 'executed', amount = 1) => {
    const nowSec = Math.floor(Date.now() / 1000)
    flowAdvanceTo(nowSec)
    flowCurrentBucketRef.current![field] = (flowCurrentBucketRef.current![field] || 0) + amount
  }, [])

  // Redraws the line chart directly via the Chart.js instance (bypassing
  // React state/re-render for the data itself, same as the legacy app's
  // `.update('none')`) -- necessary at a 250ms cadence to stay cheap.
  const renderFlowChart = () => {
    const chart = lineChartRef.current
    if (!chart) return
    const all = flowCurrentBucketRef.current ? [...flowBucketsRef.current, flowCurrentBucketRef.current] : flowBucketsRef.current
    const w = flowWindowRef.current
    const windowBuckets = w > 0 ? all.slice(-w) : all
    chart.data.labels = windowBuckets.map((b) => new Date(b.t * 1000).toLocaleTimeString())
    chart.data.datasets[0].data = windowBuckets.map((b) => b.sent || 0)
    chart.data.datasets[1].data = windowBuckets.map((b) => b.accepted || 0)
    chart.data.datasets[2].data = windowBuckets.map((b) => b.rejected || 0)
    chart.data.datasets[3].data = windowBuckets.map((b) => b.executed || 0)
    chart.update('none')
  }

  const updateLiveRatesFromFlow = () => {
    const nowMs = Date.now()
    const windowStartSec = Math.floor(nowMs / 1000) - RATE_WINDOW_SECONDS + 1
    const all = flowCurrentBucketRef.current ? [...flowBucketsRef.current, flowCurrentBucketRef.current] : flowBucketsRef.current
    const recent = all.filter((b) => b.t >= windowStartSec)
    let elapsedSec = RATE_WINDOW_SECONDS
    if (recent.length > 0) elapsedSec = Math.max((nowMs - recent[0].t * 1000) / 1000, 0.25)
    const sendRate = recent.reduce((sum, b) => sum + (b.sent || 0), 0) / elapsedSec
    const recvRate = recent.reduce((sum, b) => sum + (b.accepted || 0) + (b.rejected || 0) + (b.executed || 0), 0) / elapsedSec
    setRateSend(Number(sendRate.toFixed(1)))
    setRateRecv(Number(recvRate.toFixed(1)))
    useLiveStore.getState().publish({ sendRate: Math.round(sendRate), recvRate: Math.round(recvRate) })
  }

  // The continuous 1/4-second ticker driving the flow chart + live rates.
  // Runs for the whole time this tab is mounted, independent of hub
  // connection state -- matches the legacy app's "system monitor" framing.
  // Snapshot to sessionStorage (so a refresh or a Keep-Session logout/login restores the
  // chart). Written every ~2s rather than on every 250ms tick -- serialising up to 1800
  // buckets four times a second was needless CPU -- and once more when the tab unmounts or the
  // page is hidden/closed, so the last couple of seconds are not lost.
  const saveFlowSnapshot = () => {
    try {
      const snapshot = flowCurrentBucketRef.current ? [...flowBucketsRef.current, flowCurrentBucketRef.current] : flowBucketsRef.current
      if (snapshot.length === 0) return
      sessionStorage.setItem(FLOW_STORAGE_KEY, JSON.stringify(snapshot.slice(-FLOW_BUFFER_SECONDS)))
    } catch {
      /* quota / private mode -- non-fatal */
    }
  }

  useEffect(() => {
    let ticks = 0
    const timer = setInterval(() => {
      flowAdvanceTo(Math.floor(Date.now() / 1000))
      // The chart is only drawn while the Orders tab is on screen (it stays mounted, hidden, otherwise);
      // the buffers above keep advancing so nothing is lost. Rates feed the status bar, so they keep updating.
      if (useTabsStore.getState().activeTab === 'orders' && !document.hidden) renderFlowChart()
      updateLiveRatesFromFlow()
      if (++ticks % 8 === 0) saveFlowSnapshot()
    }, FLOW_TICK_MS)
    window.addEventListener('pagehide', saveFlowSnapshot)
    return () => {
      clearInterval(timer)
      window.removeEventListener('pagehide', saveFlowSnapshot)
      // Unmount happens on logout. After a disconnect/end-session reset the buffer is empty
      // and saveFlowSnapshot() writes nothing, so a wiped chart stays wiped.
      saveFlowSnapshot()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const changeFlowWindow = (seconds: number) => {
    setFlowWindowSeconds(seconds)
    flowWindowRef.current = seconds
    try {
      sessionStorage.setItem(FLOW_WINDOW_KEY, String(seconds))
    } catch {
      /* non-fatal */
    }
    renderFlowChart()
  }

  const clearFlowBuffer = () => {
    flowBucketsRef.current = []
    flowCurrentBucketRef.current = null
    try {
      sessionStorage.removeItem(FLOW_STORAGE_KEY)
    } catch {
      /* non-fatal */
    }
    renderFlowChart()
  }

  // ── Hard-refresh persistence ─────────────────────────────────────────
  // The loaded bulk file can be large, so it goes to IndexedDB (same
  // reasoning as Generate Orders' pools); the small stuff -- where you
  // were in the file, the compose box, the Send-N field -- goes to
  // sessionStorage. Restored once on mount; saved (debounced) after.
  const ordersRestoredRef = useRef(false)
  // The server restore (restoreFromServer) awaits this so Redis state wins over
  // the local snapshot instead of racing the async IndexedDB read.
  const localRestoreRef = useRef<Promise<void>>(Promise.resolve())
  useEffect(() => {
    localRestoreRef.current = (async () => {
      try {
        const raw = sessionStorage.getItem('marketSimOrdersState_v1')
        if (raw) {
          const st = JSON.parse(raw)
          if (typeof st.currentOrderIndex === 'number') setCurrentOrderIndex(st.currentOrderIndex)
          if (typeof st.previewOrderIndex === 'number') setPreviewOrderIndex(st.previewOrderIndex)
          if (typeof st.rawOrderInput === 'string') setRawOrderInput(st.rawOrderInput)
          if (st.sendN) setSendN(st.sendN)
          if (st.fileInfo) setFileInfo(st.fileInfo)
        }
        const saved = await idbGet<string[]>('ordersBulkFile_v1').catch(() => undefined)
        if (saved?.length) {
          setBulkOrders(saved)
          const { currentHubName: hub } = useSessionStore.getState()
          if (hub) batchIdRef.current = `${userId}_${hub}`
        }
      } catch {
        /* corrupt snapshot -- start fresh */
      } finally {
        ordersRestoredRef.current = true
      }
    })()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (!ordersRestoredRef.current) return
    const t = setTimeout(() => {
      try {
        sessionStorage.setItem(
          'marketSimOrdersState_v1',
          JSON.stringify({ currentOrderIndex, previewOrderIndex, rawOrderInput, sendN, fileInfo }),
        )
      } catch {
        /* quota / private mode -- non-fatal */
      }
    }, 300)
    return () => clearTimeout(t)
  }, [currentOrderIndex, previewOrderIndex, rawOrderInput, sendN, fileInfo])

  useEffect(() => {
    if (!ordersRestoredRef.current) return
    // Very large files are NOT mirrored into IndexedDB (structured-clone of
    // millions of strings freezes the tab); the server copy restores them.
    if (bulkOrders.length > 200_000 || serverHeldRef.current) {
      idbSet('ordersBulkFile_v1', []).catch(() => {})
      return
    }
    idbSet('ordersBulkFile_v1', bulkOrders).catch(() => {})
  }, [bulkOrders])

  // ── Session status ──────────────────────────────────────────────────
  // The status itself lives in the shared session store (fed by WebSocket
  // session_* events, lib/session-sync.ts). Here: re-check it whenever the
  // hub changes and every 30s while this tab is visible (legacy FIX 8).
  useEffect(() => {
    void refreshSessionInfo()
  }, [currentHubName])
  useEffect(() => {
    const t = setInterval(() => {
      if (useTabsStore.getState().activeTab === 'orders' && useSessionStore.getState().currentHubName) void refreshSessionInfo()
    }, 30000)
    return () => clearInterval(t)
  }, [])

  // ── Response counting (exact protocol rules, ported from countResponse) ─
  // Responses arrive in bursts (thousands/s during a bulk send), so they are
  // queued and applied in ONE state update per ~100 ms flush instead of one
  // setState + array copy per response. Counting rules are unchanged:
  //   0172 once per order · 0144/0147 one rejection per order · 0182 once
  //   · every 0105 is a fill · 0103 informational only.
  const respQueueRef = useRef<{ id: string; type: string; raw: string; ts: number }[]>([])
  const respFlushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const statsSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const bulkSendingRef = useRef(false)
  const cancelQueuedProgressRef = useRef<() => void>(() => {})
  const setBulkSending = useCallback((v: boolean) => {
    bulkSendingRef.current = v
    setBulkSendingState(v)
    if (!v) {
      cancelQueuedProgressRef.current()
      setStopping(false)
      useLiveStore.getState().setBulk({ active: false, phase: 'done' })
    }
  }, [])

  const syncStatsFromServer = useCallback(async () => {
    if (!currentHubName) return
    try {
      const stats = await apiFetch<OrderStatistics>(`/api/orders/statistics?hub_name=${encodeURIComponent(currentHubName)}`)
      setOrderStats((prev) =>
        bulkSendingRef.current
          ? // while a bulk job is mid-flight the server already counts the whole
            // batch as "sent"; keep the live local sent counter, take the rest
            { ...prev, accepted: stats.accepted, rejected: stats.rejected, executed: stats.executed, pending: Math.max(0, prev.sent - respondedOrderIdsRef.current.size) }
          : stats,
      )
    } catch {
      /* non-critical -- keep whatever's currently displayed */
    }
  }, [currentHubName])

  // Trailing-throttled: the server is the source of truth for the counters, so
  // after responses stop flowing the tiles always settle on the stored numbers
  // (also repairs any drift from missed/duplicated WebSocket deliveries).
  const scheduleStatsSync = useCallback(() => {
    if (statsSyncTimerRef.current) return
    statsSyncTimerRef.current = setTimeout(() => {
      statsSyncTimerRef.current = null
      syncStatsFromServer()
    }, 900)
  }, [syncStatsFromServer])

  // Legacy startPendingCheck(): the backend is the single source of truth
  // for the counters, re-synced every 2s (skipped while a bulk send is
  // mid-flight -- that path reconciles itself).
  useEffect(() => {
    const t = setInterval(() => {
      if (!bulkSendingRef.current && !document.hidden && useSessionStore.getState().currentHubName) void syncStatsFromServer()
    }, 2000)
    return () => clearInterval(t)
  }, [syncStatsFromServer])

  const flushResponses = useCallback(() => {
    respFlushTimerRef.current = null
    const batch = respQueueRef.current
    if (batch.length === 0) return
    respQueueRef.current = []

    let dAccepted = 0
    let dRejected = 0
    let dExecuted = 0
    const additions = new Map<string, ResponseEntryLocal[]>()

    for (const r of batch) {
      const orderId = normalizeOrderId(r.id)
      let already = countedResponsesRef.current.get(orderId)
      if (!already) {
        already = new Set()
        countedResponsesRef.current.set(orderId, already)
      }
      const t = r.type
      let show = true
      if (t === '0172') {
        if (already.has('0172')) show = false
        else {
          already.add('0172')
          dAccepted++
          acceptedResponseRawRef.current.set(orderId, r.raw)
          flowRecordEvent('accepted')
        }
      } else if (t === '0144' || t === '0147') {
        if (already.has(t)) show = false
        else {
          if (!already.has('rejection_counted')) {
            already.add('rejection_counted')
            dRejected++
            flowRecordEvent('rejected')
          }
          already.add(t)
        }
      } else if (t === '0182') {
        if (already.has('0182')) show = false
        else {
          already.add('0182')
          dRejected++
          flowRecordEvent('rejected')
        }
      } else if (t === '0105') {
        dExecuted++
        flowRecordEvent('executed')
      }
      // 0103 (trade creation notice): informational only, never counted --
      // counting both 0103 and 0105 would double the executed count.
      respondedOrderIdsRef.current.add(orderId)
      if (show) {
        const list = additions.get(orderId)
        const entry = { messageType: t, raw: r.raw, timestamp: r.ts }
        if (list) list.push(entry)
        else additions.set(orderId, [entry])
      }
    }

    if (dAccepted || dRejected || dExecuted) {
      setOrderStats((prev) => {
        const accepted = prev.accepted + dAccepted
        const rejected = prev.rejected + dRejected
        // pending = sent - (distinct orders that got ANY response); the old
        // sent-accepted-rejected form left fill-only orders stuck in Pending
        // (legacy BUG FIX 2026-09).
        return { ...prev, accepted, rejected, executed: prev.executed + dExecuted, pending: Math.max(0, prev.sent - respondedOrderIdsRef.current.size) }
      })
    }

    if (batch.length <= 25) {
      for (const r of batch) {
        const id = normalizeOrderId(r.id)
        if (r.type === '0172') logOperation(`Order ${id} ACCEPTED (0172)`, 'success')
        else if (['0144', '0147', '0182'].includes(r.type)) logOperation(`Order ${id} REJECTED (${r.type})`, 'error')
        else if (r.type === '0105') logOperation(`Order ${id} EXECUTED (0105)`, 'executed')
      }
    } else {
      logOperation(`${batch.length} responses: +${dAccepted} accepted, +${dRejected} rejected, +${dExecuted} executed`, 'info')
    }

    // Attach to history rows (cosmetic; counting above happened regardless of
    // whether a matching row exists, e.g. if it scrolled out of the capped list).
    if (additions.size > 0) {
      setHistory((prev) => {
        let changed = false
        const next = prev.map((item) => {
          const add = additions.get(item.orderId)
          if (!add) return item
          const fresh = add.filter((e) => !(SINGLE_OCCURRENCE_TYPES.has(e.messageType) && item.responses.some((x) => x.messageType === e.messageType)))
          if (fresh.length === 0) return item
          changed = true
          return { ...item, accepted: item.accepted || fresh.some((e) => e.messageType === '0172'), responses: [...item.responses, ...fresh] }
        })
        return changed ? next : prev
      })
    }
    scheduleStatsSync()
  }, [flowRecordEvent, logOperation, scheduleStatsSync])

  const countResponse = useCallback(
    (rawOrderId: string, messageType: string, rawResponse: string) => {
      respQueueRef.current.push({ id: rawOrderId, type: messageType, raw: rawResponse, ts: Date.now() })
      if (!respFlushTimerRef.current) respFlushTimerRef.current = setTimeout(flushResponses, 100)
    },
    [flushResponses],
  )

  // ── WebSocket subscriptions (mounted once) ─────────────────────────
  useEffect(() => {
    const unsubResponse = wsManager.subscribe('order_response', (msg) => {
      const m = msg as unknown as OrderResponseWsMsg & { hub_name?: string }
      // responses of my OTHER running sessions are kept server-side and shown when I switch to them
      if (m.hub_name && m.hub_name !== useSessionStore.getState().currentHubName) return
      countResponse(m.msg_id, m.message_type, m.response)
    })
    // Progress pushes can arrive many times a second during a big send; every one used to re-render this (very large) tab, the
    // status bar and the flow chart, which is the "window jolts for a second" when a send starts. The messages carry running
    // totals, so applying only the newest one every ~200 ms loses nothing.
    let pendingProgress: BulkSendProgressMsg | null = null
    let progressTimer: ReturnType<typeof setTimeout> | null = null
    const applyProgress = (m: BulkSendProgressMsg) => {
      // A queued update must never revive a job that has since finished/stopped (that left the bar "stuck" until a hard reload).
      if (m.job_id !== activeBulkJobIdRef.current || !bulkSendingRef.current) return
      const sg = segRef.current            // a multi-segment send shows one continuous bar
      setBulkProgress({ done: sg.done + m.sent + m.failed, total: sg.total || m.total })
      useLiveStore.getState().setBulk({
        active: true,
        phase: m.phase === 'preparing' ? 'preparing' : 'sending',
        prepared: sg.done + (m.prepared ?? m.total),
        done: sg.done + m.sent + m.failed,
        total: sg.total || m.total,
      })
      const delta = m.sent - bulkJobSentSoFarRef.current
      if (delta > 0) {
        bulkJobSentSoFarRef.current = m.sent
        setOrderStats((prev) => ({
          ...prev,
          sent: prev.sent + delta,
          pending: Math.max(0, prev.sent + delta - respondedOrderIdsRef.current.size),
        }))
        flowRecordEvent('sent', delta)
      }
    }
    const unsubProgress = wsManager.subscribe('bulk_send_progress', (msg) => {
      const m = msg as unknown as BulkSendProgressMsg
      if (m.job_id !== activeBulkJobIdRef.current) return
      pendingProgress = m
      if (!progressTimer) progressTimer = setTimeout(() => { progressTimer = null; const p = pendingProgress; pendingProgress = null; if (p) applyProgress(p) }, 200)
    })
    const unsubComplete = wsManager.subscribe('bulk_send_complete', (msg) => {
      const m = msg as unknown as BulkSendCompleteMsg
      if (progressTimer) { clearTimeout(progressTimer); progressTimer = null; pendingProgress = null }   // never let a queued progress update resurrect a finished job
      setBulkProgress({ done: segRef.current.done + m.sent + m.failed, total: segRef.current.total || m.total })
      logOperation(`Bulk job ${m.job_id} finished: ${m.sent} sent, ${m.failed} failed (${m.status})`, m.status === 'error' ? 'error' : m.status === 'cancelled' ? 'warning' : 'success')
      bulkCompletedRef.current.set(m.job_id, m)
      const resolver = bulkJobResolversRef.current.get(m.job_id)
      if (resolver) resolver(m)
    })
    cancelQueuedProgressRef.current = () => { if (progressTimer) { clearTimeout(progressTimer); progressTimer = null } pendingProgress = null }
    return () => {
      cancelQueuedProgressRef.current = () => {}
      if (progressTimer) clearTimeout(progressTimer)
      unsubResponse()
      unsubProgress()
      unsubComplete()
    }
  }, [countResponse, flowRecordEvent, logOperation])

  // Resolves when the job is finished -- whichever signal arrives first: the
  // WebSocket 'bulk_send_complete' push, or the job-status endpoint polled as a
  // safety net (WebSocket reconnecting, message dropped, page reloaded...).
  // Without the poll a missed push left the Stop button active forever.
  const waitForBulkJob = useCallback((jobId: string) => {
    return new Promise<BulkSendCompleteMsg>((resolve) => {
      let done = false
      let poll: ReturnType<typeof setInterval> | null = null
      const finish = (m: BulkSendCompleteMsg) => {
        if (done) return
        done = true
        if (poll) clearInterval(poll)
        bulkJobResolversRef.current.delete(jobId)
        resolve(m)
      }
      const early = bulkCompletedRef.current.get(jobId)
      if (early) return finish(early)
      bulkJobResolversRef.current.set(jobId, finish)
      poll = setInterval(async () => {
        try {
          const j = await apiFetch<{ status: string; sent: number; failed: number; total: number }>(`/api/orders/send_bulk/${jobId}/status`)
          const sg = segRef.current
          setBulkProgress({ done: sg.done + j.sent + j.failed, total: sg.total || j.total })
          const jj = j as { phase?: string; prepared?: number }
          useLiveStore.getState().setBulk({ phase: jj.phase === 'preparing' ? 'preparing' : 'sending', prepared: sg.done + (jj.prepared ?? j.total), done: sg.done + j.sent + j.failed, total: sg.total || j.total })
          if (j.status !== 'running') {
            finish({ type: 'bulk_send_complete', job_id: jobId, hub_name: currentHubName || '', sent: j.sent, failed: j.failed, total: j.total, status: j.status } as BulkSendCompleteMsg)
          }
        } catch (err) {
          // 404 = the backend no longer knows the job (restart) -- stop waiting
          if (err instanceof Error && /not found|404/i.test(err.message)) {
            finish({ type: 'bulk_send_complete', job_id: jobId, hub_name: currentHubName || '', sent: bulkJobSentSoFarRef.current, failed: 0, total: 0, status: 'error' } as BulkSendCompleteMsg)
          }
        }
      }, 1500)
    })
  }, [currentHubName])

  // ── File load ────────────────────────────────────────────────────────
  const lastFileNameRef = useRef('')
  // True while the server's stored batch file is line-for-line what's in the
  // browser -- then Send N/All go by reference (no multi-hundred-MB JSON body).
  const serverBatchSyncedRef = useRef(false)
  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    await loadFile(file)
  }
  const loadFileOnServer = async (file: File) => {
    const hub = batchHub
    if (!authToken) return
    stagedRef.current = !currentHubName
    setTypeBadge('')
    const gb = (n: number) => (n / 1073741824).toFixed(2)
    logOperation(`Uploading "${file.name}" (${gb(file.size)} GB) to the server — it is stored there, not in this tab…`, 'info')
    setFileInfo(`⏳ Uploading ${file.name}: 0%`)
    let last = 0
    const t0 = Date.now()
    let res
    try {
      res = await uploadFileRaw(`${BASE_URL}/api/batch/upload_raw?hub_name=${encodeURIComponent(hub)}&filename=${encodeURIComponent(file.name)}`, file, authToken, (sent, tot) => {
        if (Date.now() - last < 400) return
        last = Date.now()
        const mbs = sent / 1048576 / Math.max(1, (Date.now() - t0) / 1000)
        setFileInfo(`⏳ Uploading ${file.name}: ${Math.round((sent / tot) * 100)}% · ${gb(sent)} / ${gb(tot)} GB · ${mbs.toFixed(0)} MB/s`)
      })
    } catch (err) {
      setFileInfo('')
      toast.error(`Upload failed: ${err instanceof Error ? err.message : 'unknown error'}`)
      return
    }
    if (!res.ok) {
      setFileInfo('')
      const detail = (res.body as { detail?: string } | null)?.detail
      toast.error(`Upload failed (HTTP ${res.status})${detail ? `: ${detail}` : res.status === 413 ? ': the file is larger than the server accepts' : ''}`)
      logOperation(`❌ Upload of "${file.name}" failed (HTTP ${res.status})${detail ? ` — ${detail}` : ''}`, 'error')
      return
    }
    const n = Number((res.body as { total_orders?: number } | null)?.total_orders ?? 0)
    setBulkOrders([])
    bulkOrdersRef.current = []
    holdOnServer(n)
    serverBatchSyncedRef.current = true
    batchIdRef.current = currentHubName ? `${userId}_${hub}` : ''
    currentIndexRef.current = -1
    setCurrentOrderIndex(-1)
    lastFileNameRef.current = file.name
    markRecording('file', file.name, n)
    setFileInfo(`📁 ${file.name}  (${n.toLocaleString()} orders · kept on the server)`)
    toast.success(`Loaded ${n.toLocaleString()} orders from "${file.name}"`)
    logOperation(`Loaded file "${file.name}" — ${n.toLocaleString()} orders, stored on the server in ${((Date.now() - t0) / 1000).toFixed(0)}s`, 'success')
    if (n > 0) loadOrderAtIndex(0)
  }

  const loadFile = async (file: File) => {
    // Files above SERVER_HELD_BYTES are kept only on the server (a browser tab runs out of memory at roughly 2 GB, and holding even
    // 500 MB of lines as JS strings makes the page sluggish). Without a hub session there is nowhere to keep them.
    const SERVER_HELD_BYTES = 128 * 1024 * 1024
    if (file.size > SERVER_HELD_BYTES && authToken) { await loadFileOnServer(file); return }
    holdOnServer(null)
    // Upload the ORIGINAL file straight away (no re-join, runs in parallel with
    // parsing) -- the server ingests it in streamed chunks.
    stagedRef.current = !currentHubName
    setTypeBadge('')
    const uploadP: Promise<Response | null> =
      authToken
        ? (() => {
            const formData = new FormData()
            formData.append('file', file, file.name)
            return fetch(`${BASE_URL}/api/batch/upload?hub_name=${encodeURIComponent(batchHub)}`, {
              method: 'POST',
              headers: { Authorization: `Bearer ${authToken}` },
              body: formData,
            }).catch(() => null)
          })()
        : Promise.resolve(null)
    const big = file.size > 32 * 1024 * 1024
    if (big) logOperation(`Reading "${file.name}" (${(file.size / 1048576).toFixed(0)} MB)…`, 'info')
    let lastTick = 0
    const lines = await readLinesStreaming(file, (read, n) => {
      if (!big || Date.now() - lastTick < 400) return
      lastTick = Date.now()
      setFileInfo(`⏳ Reading ${file.name}: ${Math.round((read / file.size) * 100)}% · ${n.toLocaleString()} lines`)
    })

    setBulkOrders(lines)
    setCurrentOrderIndex(-1)
    lastFileNameRef.current = file.name
    markRecording('file', file.name, lines.length)
    setFileInfo(`📁 ${file.name}  (${lines.length} orders)`)
    toast.success(`Loaded ${lines.length} orders from "${file.name}"`)
    logOperation(`Loaded file "${file.name}" — ${lines.length} orders`, 'info')

    if (authToken) {
      batchIdRef.current = currentHubName ? `${userId}_${currentHubName}` : ''
      try {
        const up = await uploadP
        if (!up) throw new Error('upload failed')
        if (up.ok) {
          serverBatchSyncedRef.current = true
          logOperation('📁 Batch file saved to server (survives refresh)', 'success')
        } else logOperation(`⚠️ Batch file could not be saved to the server (HTTP ${up.status}) — it won't survive a refresh`, 'warning')
      } catch {
        /* non-fatal -- local browsing/sending still works without server persistence */
        logOperation('⚠️ Batch file could not be saved to the server — it won\'t survive a refresh', 'warning')
      }
    }
    if (lines.length > 0) loadOrderAtIndex(0, lines)
  }

  // "Open in Orders" from the team library / chat drops the file here; it is loaded exactly like a picked file.
  const inboxFile = useOrdersInbox((st) => st.file)
  useEffect(() => {
    if (!inboxFile) return
    useOrdersInbox.getState().put(null)
    void loadFile(inboxFile)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [inboxFile])

  const persistIndexTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const schedulePersistIndex = (index: number) => {
    if (!batchIdRef.current || !currentHubName || !authToken) return
    if (persistIndexTimer.current) clearTimeout(persistIndexTimer.current)
    persistIndexTimer.current = setTimeout(() => {
      apiFetch('/api/batch/update-index', { method: 'POST', body: { hub_name: currentHubName, index: index + 1 } }).catch(() => {})
    }, 400)
  }

  const lineReqRef = useRef(0)
  const loadOrderAtIndex = (index: number, source?: string[], persist = true) => {
    if (!source && serverHeldRef.current) { void loadServerLine(index, persist); return }
    const orders = source || bulkOrders
    if (index < 0 || index >= orders.length) return
    setPreviewOrderIndex(index)
    applyPreviewLine(index, orders[index] || '', persist)
  }
  // Server-held file: fetch just the line being previewed (the latest request wins when you click Next quickly).
  const loadServerLine = async (index: number, persist: boolean) => {
    if (index < 0 || index >= orderCountRef.current) return
    setPreviewOrderIndex(index)
    const my = ++lineReqRef.current
    try {
      const r = await apiFetch<{ orders: string[] }>(`/api/batch/slice?hub_name=${encodeURIComponent(batchHub)}&start=${index}&count=1`)
      if (my !== lineReqRef.current) return
      applyPreviewLine(index, r.orders?.[0] ?? '', persist)
    } catch (err) {
      if (my === lineReqRef.current) toast.error(`Could not read order ${index + 1} from the server: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }
  const applyPreviewLine = (index: number, line: string, persist: boolean) => {
    const rawLine = line.replace(/\r/g, '')
    if (rawLine.length < 20) {
      logOperation(`❌ Line ${index + 1}: Too short (${rawLine.length} chars)`, 'error')
      toast.error(`Line ${index + 1}: too short (${rawLine.length} chars)`)
      return
    }
    // A line shorter than the 362-byte admin area has no admin data: it is the bare message (RLC files, saved bodies).
    setRawOrderInput(rawLine.length > MIN_ADMIN_PREFIX ? rawLine.substring(MIN_ADMIN_PREFIX) : rawLine)
    if (persist) schedulePersistIndex(index)
  }

  const goNext = () => {
    if (orderCount === 0) {
      toast.error('No orders loaded. Please load a file first.')
      return
    }
    if (previewOrderIndex < orderCount - 1) loadOrderAtIndex(previewOrderIndex + 1)
    else logOperation('⚠️ Already at last order', 'warning')
  }
  const goPrev = () => {
    if (orderCount === 0) {
      toast.error('No orders loaded. Please load a file first.')
      return
    }
    if (previewOrderIndex > 0) loadOrderAtIndex(previewOrderIndex - 1)
    else logOperation('⚠️ Already at first order', 'warning')
  }
  // Legacy resetOrderIndexCounter(): sets the line index back to the start
  // locally AND in Redis, so a refresh doesn't restore the old position.
  const resetCounter = () => {
    if (orderCount === 0) return
    setCurrentOrderIndex(-1)
    setPreviewOrderIndex(-1)
    setRawOrderInput('')
    if (persistIndexTimer.current) clearTimeout(persistIndexTimer.current)
    if (batchIdRef.current && currentHubName && authToken) {
      apiFetch('/api/batch/update-index', { method: 'POST', body: { hub_name: currentHubName, index: 0 } }).catch((err) =>
        console.error('Failed to persist index reset:', err),
      )
    }
    logOperation('🔄 Line index counter reset to start', 'info')
  }

  // ── Order date/time re-stamping (legacy applyCurrent/CustomTimeToBulkOrders) ──
  // A file's baked-in timestamp is only valid for the moment it was generated;
  // the hub rejects stale ones, so this re-stamps every 0001/0002 line in place
  // BEFORE sending instead of regenerating the file.
  const persistPatchedBulkOrders = async (lines: string[]) => {
    if (!currentHubName || !authToken || lines.length === 0) return
    try {
      serverBatchSyncedRef.current = false
      const formData = new FormData()
      formData.append('file', linesToBlob(lines), 'patched_orders.txt')
      await fetch(`${BASE_URL}/api/batch/upload?hub_name=${encodeURIComponent(currentHubName)}`, {
        method: 'POST',
        headers: { Authorization: `Bearer ${authToken}` },
        body: formData,
      })
      serverBatchSyncedRef.current = true
      // /api/batch/upload always resets the server-side progress marker to 0;
      // put the real position back or a refresh would jump to the start.
      if (batchIdRef.current) {
        await apiFetch('/api/batch/update-index', {
          method: 'POST',
          body: { hub_name: currentHubName, index: Math.max(0, currentIndexRef.current + 1) },
        })
      }
    } catch (err) {
      console.error('Failed to persist datetime-patched orders:', err)
    }
  }

  // Server-held file: re-stamp where the file lives (same rules as restampLines), in the background, with a progress line.
  const restampOnServer = async (dt: Date): Promise<boolean> => {
    if (!currentHubName) return false
    const { dateStr, datetimeStr } = formatSleDateTime(dt)
    setRestamping(true)
    try {
      await apiFetch('/api/batch/restamp', { method: 'POST', body: { hub_name: currentHubName, date: dateStr, datetime: datetimeStr, preserve: keepDiffs } })
      for (;;) {
        await new Promise((r) => setTimeout(r, 1000))
        const st = await apiFetch<{ status: string; done: number; total: number; patched: number; skipped: number; error?: string | null }>(`/api/batch/restamp/status?hub_name=${encodeURIComponent(currentHubName)}`)
        if (st.status === 'running') { setDatetimeStatus(`⏳ Re-stamping on the server… ${st.total ? Math.round((st.done / st.total) * 100) : 0}%`); continue }
        if (st.status === 'error') throw new Error(st.error || 'failed')
        const msg = `Stamped ${st.patched.toLocaleString()} order(s) with ${dateStr} ${datetimeStr.slice(8)}${st.skipped > 0 ? ` (${st.skipped.toLocaleString()} non-0001/0002 line(s) left unchanged)` : ''}`
        setDatetimeStatus(msg)
        logOperation(`🕒 ${msg}`, 'success')
        break
      }
      if (previewOrderIndex >= 0) loadOrderAtIndex(previewOrderIndex, undefined, false)
      return true
    } catch (err) {
      const m = err instanceof Error ? err.message : 'unknown error'
      setDatetimeStatus(`Re-stamp failed: ${m}`)
      toast.error(`Re-stamp failed: ${m}`)
      return false
    } finally {
      setRestamping(false)
    }
  }

  const applyDatetimeToBulkOrders = async (dt: Date): Promise<boolean> => {
    if (orderCount === 0) {
      toast.error('Load an order file first.')
      return false
    }
    if (serverHeldRef.current) return restampOnServer(dt)
    const { lines, patched, skipped, dateStr, timeStr } = restampLines(bulkOrders, dt, keepDiffs)
    setBulkOrders(lines)
    const msg = `Stamped ${patched} order(s) from ${dateStr} ${timeStr}${keepDiffs ? ', keeping the time differences' : ''}${skipped > 0 ? ` (${skipped} non-0001/0002 line(s) left unchanged)` : ''}`
    setDatetimeStatus(msg)
    logOperation(`🕒 ${msg}`, 'success')
    // Refresh the previewed order so the change is visible immediately.
    if (previewOrderIndex >= 0) loadOrderAtIndex(previewOrderIndex, lines, false)
    await persistPatchedBulkOrders(lines)
    return true
  }
  const applyCurrentTimeToBulkOrders = () => { void applyDatetimeToBulkOrders(new Date()) }
  const applyCustomTimeToBulkOrders = () => {
    if (!datetimeInput) {
      toast.error('Pick a date and time first.')
      return
    }
    void applyDatetimeToBulkOrders(new Date(datetimeInput))
  }

  // ── History helpers ──────────────────────────────────────────────────
  const addToHistory = (orderId: string, rawMessage: string) => {
    const messageType = rawMessage.length >= 20 ? rawMessage.substring(16, 20) : 'UNKNOWN'
    setHistory((prev) => {
      const next = [{ orderId: normalizeOrderId(orderId), rawMessage, messageType, timestamp: Date.now(), responses: [], accepted: false }, ...prev]
      return next.length > MAX_ORDER_HISTORY ? next.slice(0, MAX_ORDER_HISTORY) : next
    })
  }

  // One place that records a successfully sent single order: history row, the
  // Sent counter, pending and the flow chart (previously each caller did a
  // slightly different subset, so edited/modify/cancel sends skipped some).
  const recordSent = (msgId: string, raw: string) => {
    addToHistory(msgId, raw)
    const id = normalizeOrderId(msgId)
    respondedOrderIdsRef.current.delete(id)
    countedResponsesRef.current.delete(id)
    setOrderStats((prev) => ({ ...prev, sent: prev.sent + 1, pending: Math.max(0, prev.sent + 1 - respondedOrderIdsRef.current.size) }))
    flowRecordEvent('sent')
  }

  // ── Single send ──────────────────────────────────────────────────────
  const sendRawOrder = async () => {
    if (!rawOrderInput || !rawOrderInput.trim()) {
      toast.error('Enter order message')
      return
    }
    if (rawOrderInput.length < 20) {
      toast.error('Enter a valid order (min 20 chars)')
      return
    }
    // RLC (or any non-order SLE type): not an order, so it goes through the general send (no order id / counter), automatic admin data.
    if (detected?.family === 'RLC') {
      if (!currentHubName || !hubConnected) { toast.error('Hub not connected!'); return }
      setSendingSingle(true)
      try {
        const r = await apiFetch<{ sent: number; results: { error: string }[] }>('/api/hub/send-raw', {
          method: 'POST', body: { hub_name: currentHubName, messages: [{ text: rawOrderInput }], admin: { type: 'AUTO' } },
        })
        if (!r.sent) toast.error(`Not sent: ${r.results[0]?.error || 'unknown error'}`)
      } catch (err) {
        toast.error(`Send failed: ${err instanceof Error ? err.message : 'unknown error'}`)
      } finally { setSendingSingle(false) }
      return
    }
    // Matches OrderRequest.message's max_length=2000 on the backend --
    // checked here too so an oversized paste fails fast. Uses the untouched
    // (non-trimmed) length: trailing space-padding is significant in MMTP.
    if (rawOrderInput.length > 2000) {
      toast.error(`Order message is too long (${rawOrderInput.length} characters, max 2000)`)
      return
    }
    if (!currentHubName) {
      toast.error('No hub connected!')
      return
    }
    // Legacy pre-flight: the session must actually be active/ready, not just
    // "a hub name is remembered".
    try {
      const session = await apiFetch<SessionInfo>(`/api/sessions/${encodeURIComponent(currentHubName)}/info`)
      if (session.status !== 'active' && session.status !== 'clearing_backlog') {
        toast.error(`Session not ready! Current status: ${session.status}. Please wait for the session to become active.`)
        return
      }
    } catch (err) {
      const noSession = err instanceof ApiError && err.status === 404
      toast.error(noSession ? 'No active session! Create a session first in the Configuration tab.' : `Failed to check session status: ${err instanceof Error ? err.message : 'unknown error'}`)
      return
    }
    if (!hubConnected) {
      toast.error('Hub not connected!')
      return
    }
    if (!wsManager.isConnected()) {
      toast.error('WebSocket not connected! Wait a moment and try again.')
      return
    }
    setSendingSingle(true)
    try {
      const data = await apiFetch<SendOrderResponse>('/api/orders/send', {
        method: 'POST',
        body: { message: rawOrderInput, hub_name: currentHubName },
      })
      recordSent(data.msg_id, rawOrderInput)
      logOperation(`Sent order ${data.msg_id}`, 'info')
      // no pop-up for a sent order: it appears in the history
    } catch (err) {
      const message = err instanceof Error ? err.message : 'unknown error'
      logOperation(`Send failed: ${message}`, 'error')
      toast.error(`Send failed: ${message}`)
    } finally {
      setSendingSingle(false)
    }
  }

  // ── Parse / edit / send ─────────────────────────────────────────────
  const parseRawOrder = async () => {
    const raw = rawOrderInput
    if (!raw || !raw.trim() || raw.length < 20) {
      toast.error('Enter a valid order (min 20 chars)')
      return
    }
    try {
      // Auto-detect first: RLC messages (and SLE types outside the editable order set) get a read-only parsed view.
      const det = (await apiFetch<{ messages: Detected[] }>('/api/msggen/parse', { method: 'POST', body: { text: raw.split('\n')[0] } })).messages[0]
      const body = det?.admin_data ? raw.substring(det.admin_data) : raw
      const messageType = det?.family === 'SLE' && det.message_type ? det.message_type : det?.family ? '' : raw.substring(16, 20).trim()
      if (det?.family && (det.family !== 'SLE' || !NSC_MESSAGE_TYPES.includes(messageType))) {
        setParsedOrder(null)
        setGenericParsed(det)
        return
      }
      if (!NSC_MESSAGE_TYPES.includes(messageType)) {
        toast.error(`Type ${messageType || 'unknown'} not recognised as an SLE or RLC message`)
        return
      }
      setGenericParsed(null)
      const { structure, fields } = await loadParsed(body, messageType)
      setParsedOrder({ messageType, structure, fields })
    } catch (err) {
      toast.error(`Parse failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  const sendParsedOrder = async (edited: Record<string, string>) => {
    if (!currentHubName || !hubConnected || !parsedOrder) {
      toast.error('No hub connected!')
      return
    }
    try {
      const built = await apiFetch<{ raw_message: string }>('/api/messages/build', {
        method: 'POST',
        body: { message_type: parsedOrder.messageType, fields: edited },
      })
      const data = await apiFetch<SendOrderResponse>('/api/orders/send', {
        method: 'POST',
        body: { message: built.raw_message, hub_name: currentHubName },
      })
      recordSent(data.msg_id, built.raw_message)
      logOperation(`Sent edited order ${data.msg_id}`, 'info')
      setRawOrderInput('')
      setParsedOrder(null)
      // (shown in the history)
    } catch (err) {
      toast.error(`Send failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  // ── Bulk send ────────────────────────────────────────────────────────
  // Server-held file: the lines never reach the browser. The range is sent as consecutive jobs of SEGMENT orders (a job keeps its
  // messages, ids and order records in the backend's memory, so one job for millions of orders is neither safe nor needed), shown as
  // one continuous progress bar. A segment that is refused (Redis full, session gone) stops the run with the real reason.
  const dispatchHeldBulk = async (startIndex: number, endIndex: number) => {
    const SEGMENT = 100_000
    const grand = endIndex - startIndex
    if (grand <= 0) { toast.error('No orders left to send.'); return }
    heldStopRef.current = false
    setBulkSending(true)
    setStopping(false)
    segRef.current = { done: 0, total: grand }
    setBulkProgress({ done: 0, total: grand })
    useLiveStore.getState().setBulk({ active: true, phase: 'preparing', prepared: 0, done: 0, total: grand, startedAt: Date.now(), baseDone: 0 })
    logOperation(`Starting bulk send of ${grand.toLocaleString()} orders to ${currentHubName} (server-side file, ${Math.ceil(grand / SEGMENT)} segment(s))`, 'info')
    markRecording('send', lastFileNameRef.current || 'bulk send', grand)
    const t0 = Date.now()
    let sent = 0
    let failed = 0
    let reason = ''
    for (let segStart = startIndex; segStart < endIndex; segStart += SEGMENT) {
      if (heldStopRef.current) { reason = 'stopped'; break }
      const segCount = Math.min(SEGMENT, endIndex - segStart)
      segRef.current = { done: sent + failed, total: grand }
      let result: SendBulkStartResponse
      try {
        const res = await fetch(`${BASE_URL}/api/orders/send_bulk_batch`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${authToken}` },
          body: JSON.stringify({ hub_name: currentHubName, start: segStart, count: segCount, prefix: MIN_ADMIN_PREFIX }),
        })
        if (res.status === 409) {
          const body = await res.json()
          toast.warning(`A bulk send is already running (job ${body.detail?.job_id || '?'}) — wait for it to finish or press Stop.`)
          reason = 'busy'
          break
        }
        if (!res.ok) {
          const body = await res.json().catch(() => ({}))
          throw new Error(typeof body.detail === 'string' ? body.detail : `HTTP ${res.status}`)
        }
        result = await res.json()
      } catch (err) {
        reason = err instanceof Error ? err.message : 'unknown error'
        toast.error(`Bulk send stopped: ${reason}`)
        logOperation(`❌ Bulk send stopped before order ${segStart + 1}: ${reason}`, 'error')
        break
      }
      activeBulkJobIdRef.current = result.job_id
      bulkJobSentSoFarRef.current = 0
      const finalMsg = await waitForBulkJob(result.job_id)
      sent += finalMsg.sent
      failed += finalMsg.failed
      // finished segment -> the cursor moves to its end (short lines the server skips are not "unsent"); stopped/failed -> by count
      const advancedTo = finalMsg.status === 'done' ? segStart + segCount - 1 : segStart + Math.max(finalMsg.sent, 0) - 1
      if (advancedTo >= segStart) {
        currentIndexRef.current = Math.max(currentIndexRef.current, advancedTo)
        setCurrentOrderIndex((prev) => {
          const next = advancedTo > prev ? advancedTo : prev
          setPreviewOrderIndex(next)
          schedulePersistIndex(next)
          return next
        })
      }
      activeBulkJobIdRef.current = null
      bulkCompletedRef.current.delete(result.job_id)
      if (finalMsg.status !== 'done') { reason = finalMsg.status; break }
    }
    const elapsed = (Date.now() - t0) / 1000
    const rate = elapsed > 0 ? Math.round(sent / elapsed) : 0
    if (reason === 'stopped' || reason === 'cancelled') logOperation(`🛑 Stopped: ${sent.toLocaleString()} sent, ${failed.toLocaleString()} failed in ${elapsed.toFixed(1)}s`, 'warning')
    else if (reason) logOperation(`❌ Bulk send ended early: ${sent.toLocaleString()} sent — ${reason}`, 'error')
    else logOperation(`✅ Done: ${sent.toLocaleString()} sent, ${failed.toLocaleString()} failed in ${elapsed.toFixed(1)}s (${rate.toLocaleString()}/s)`, sent > 0 ? 'success' : 'error')
    segRef.current = { done: 0, total: 0 }
    activeBulkJobIdRef.current = null
    setBulkSending(false)
    setStopping(false)
    useLiveStore.getState().setBulk({ active: false, phase: 'done' })
    flushResponses()
    await syncStatsFromServer()
    await refreshHistoryFromServer()
  }

  const dispatchBulkSend = async (count: number) => {
    if (!currentHubName) {
      toast.error('No hub connected!')
      return
    }
    try {
      const session = await apiFetch<SessionInfo>(`/api/sessions/${encodeURIComponent(currentHubName)}/info`)
      if (session.status !== 'active' && session.status !== 'clearing_backlog') {
        toast.error(`Session not ready: ${session.status}`)
        return
      }
    } catch (err) {
      toast.error(`Session check failed: ${err instanceof Error ? err.message : 'unknown error'}`)
      return
    }
    if (!wsManager.isConnected()) {
      toast.error('WebSocket not connected! Wait and try again.')
      return
    }

    const startIndex = currentOrderIndex + 1
    const endIndex = Math.min(startIndex + count, orderCount)
    if (serverHeldRef.current) { await dispatchHeldBulk(startIndex, endIndex); return }
    const byRef = serverBatchSyncedRef.current && endIndex - startIndex > 2000
    const messages: string[] = []
    const indices: number[] = []
    for (let i = startIndex; i < endIndex; i++) {
      const rawLine = (bulkOrders[i] || '').replace(/\r/g, '')
      if (rawLine.length >= MIN_ADMIN_PREFIX) {
        if (!byRef) messages.push(rawLine.substring(MIN_ADMIN_PREFIX))
        indices.push(i)
      }
    }
    const nMsgs = byRef ? indices.length : messages.length
    if (nMsgs === 0) {
      toast.error('No orders left to send.')
      return
    }

    setBulkSending(true)
    setBulkProgress({ done: 0, total: nMsgs })
    useLiveStore.getState().setBulk({ active: true, phase: 'preparing', prepared: 0, done: 0, total: nMsgs, startedAt: Date.now(), baseDone: 0 })
    logOperation(`Starting bulk send of ${nMsgs} orders to ${currentHubName}${byRef ? ' (server-side file)' : ''}`, 'info')
    markRecording('send', lastFileNameRef.current || 'bulk send', nMsgs)

    let result: SendBulkStartResponse
    try {
      const res = await fetch(`${BASE_URL}${byRef ? '/api/orders/send_bulk_batch' : '/api/orders/send_bulk'}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${authToken}` },
        body: JSON.stringify(byRef ? { hub_name: currentHubName, start: startIndex, count: endIndex - startIndex, prefix: MIN_ADMIN_PREFIX } : { messages, hub_name: currentHubName }),
      })
      if (res.status === 409) {
        const body = await res.json()
        toast.warning(`A bulk send is already running (job ${body.detail?.job_id || '?'}) — wait for it to finish or press Stop.`)
        setBulkSending(false)
        return
      }
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `HTTP ${res.status}`)
      }
      result = await res.json()
    } catch (err) {
      toast.error(`Failed to start bulk send: ${err instanceof Error ? err.message : 'unknown error'}`)
      setBulkSending(false)
      return
    }

    activeBulkJobIdRef.current = result.job_id
    bulkJobSentSoFarRef.current = 0
    const startTime = Date.now()

    const finalMsg = await waitForBulkJob(result.job_id)

    const elapsed = ((Date.now() - startTime) / 1000).toFixed(2)
    const rate = Number(elapsed) > 0 ? (finalMsg.sent / Number(elapsed)).toFixed(0) : '0'
    if (finalMsg.status === 'cancelled') logOperation(`🛑 Stopped: ${finalMsg.sent} sent, ${finalMsg.failed} failed in ${elapsed}s`, 'warning')
    else if (finalMsg.status === 'error') logOperation(`❌ Bulk send error: ${finalMsg.sent} sent before failure — ${elapsed}s`, 'error')
    else logOperation(`✅ Done: ${finalMsg.sent} sent, ${finalMsg.failed} failed in ${elapsed}s (${rate}/s)`, finalMsg.sent > 0 ? 'success' : 'error')
    // No completion pop-up on purpose: the outcome is already in the Operation Log above
    // and in the live statistics, and a modal after every Send N / Send All was just noise.

    if (finalMsg.sent > 0) {
      const advancedTo = indices[Math.min(finalMsg.sent, indices.length) - 1]
      setCurrentOrderIndex((prev) => {
        const next = advancedTo > prev ? advancedTo : prev
        setPreviewOrderIndex(next)
        schedulePersistIndex(next)
        return next
      })
    }

    // The job is over: drop the Stop button FIRST (the follow-up syncs below
    // are network calls that must never keep it alive), then reconcile.
    activeBulkJobIdRef.current = null
    bulkCompletedRef.current.delete(result.job_id)
    setBulkSending(false)
    flushResponses()
    await syncStatsFromServer()
    await refreshHistoryFromServer()
  }

  const sendNOrders = async () => {
    const n = parseInt(sendN, 10)
    if (!n || n < 1) {
      toast.error('Enter valid number (minimum 1)')
      return
    }
    if (orderCount === 0) {
      toast.error('No file loaded. Load a file first.')
      return
    }
    const remaining = orderCount - (currentOrderIndex + 1)
    if (remaining <= 0) {
      toast.success('All orders already sent!')
      logOperation('✅ All orders from file already sent', 'success')
      return
    }
    if (n > remaining) {
      const ok = await confirmDialog({ title: 'Confirm Send', message: `Only ${remaining} orders remaining. Send all ${remaining}?` })
      if (!ok) return
    }
    await dispatchBulkSend(Math.min(n, remaining))
  }

  const sendAllOrders = async () => {
    if (orderCount === 0) {
      toast.error('No orders loaded. Load a file first.')
      return
    }
    if (!currentHubName || !hubConnected) {
      toast.error('No hub connected!')
      return
    }
    const alreadySent = currentOrderIndex + 1
    const remaining = orderCount - alreadySent
    if (remaining <= 0) {
      toast.success('All orders already sent!')
      return
    }
    const ok = await confirmDialog({
      title: 'Confirm Send All',
      message: `Send remaining ${remaining} orders to ${currentHubName}? Already sent: ${alreadySent}. Total: ${orderCount}.`,
    })
    if (!ok) return
    await dispatchBulkSend(remaining)
  }

  const abortBulkSend = async () => {
    heldStopRef.current = true                      // also stops a multi-segment send between two segments
    if (!activeBulkJobIdRef.current) return
    try {
      setStopping(true)
      await apiFetch(`/api/orders/send_bulk/${activeBulkJobIdRef.current}/cancel`, { method: 'POST' })
      toast.info('Cancelling…')
      logOperation('🛑 Stop requested — backend will stop after the current in-flight chunk...', 'warning')
    } catch (err) {
      setStopping(false)
      toast.error(`Failed to cancel: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  // Resume a job still running on the backend after a page reload / re-login
  // (legacy resumeActiveBulkJobIfAny). Called when the hub changes AND at the
  // end of the Redis restore, once bulkOrders/currentOrderIndex are restored.
  const resumeActiveBulkJobIfAny = useCallback(async () => {
    const hub = useSessionStore.getState().currentHubName
    if (!hub || activeBulkJobIdRef.current) return
    try {
      const info = await apiFetch<ActiveBulkJobResponse>(`/api/orders/send_bulk/active?hub_name=${encodeURIComponent(hub)}`)
      if (!info.active || !info.job_id || info.status !== 'running') {
        // Nothing is running on the server: a bar left over from a job that ended while this tab was unmounted must go.
        if (!bulkSendingRef.current && useLiveStore.getState().bulk.active) useLiveStore.getState().setBulk({ active: false, phase: 'done' })
        return
      }
      logOperation(`🔄 Reattached to a bulk send already in progress (job ${info.job_id}, ${info.sent || 0}/${info.total || 0} so far)`, 'info')
      activeBulkJobIdRef.current = info.job_id
      bulkJobSentSoFarRef.current = info.sent || 0
      setBulkSending(true)
      setBulkProgress({ done: (info.sent || 0) + (info.failed || 0), total: info.total || 0 })
      useLiveStore.getState().setBulk({ active: true, phase: 'sending', prepared: info.total || 0, done: (info.sent || 0) + (info.failed || 0), total: info.total || 0, startedAt: Date.now(), baseDone: (info.sent || 0) + (info.failed || 0) })
      const preResumeIndex = currentIndexRef.current
      const startTime = Date.now()
      const finalMsg = await waitForBulkJob(info.job_id)
      const elapsed = ((Date.now() - startTime) / 1000).toFixed(2)
      if (finalMsg.status === 'cancelled') logOperation(`🛑 Reattached job stopped: ${finalMsg.sent} sent, ${finalMsg.failed} failed`, 'warning')
      else if (finalMsg.status === 'error') logOperation(`❌ Reattached job error: ${finalMsg.sent} sent before failure`, 'error')
      else logOperation(`✅ Reattached job done: ${finalMsg.sent} sent, ${finalMsg.failed} failed (${elapsed}s since reattaching)`, finalMsg.sent > 0 ? 'success' : 'error')
      // No local record of the original index list survives a reload, so
      // advance by COUNT (sends are in array order and skip nothing):
      // preResumeIndex + sent this job. Persist right away, like the legacy
      // code, so a second refresh restores the right position.
      if (finalMsg.sent > 0) {
        const last = Math.max(orderCountRef.current - 1, 0)
        const next = Math.min(preResumeIndex + finalMsg.sent, last)
        currentIndexRef.current = next
        setCurrentOrderIndex(next)
        setPreviewOrderIndex(next)
        if (batchIdRef.current) {
          apiFetch('/api/batch/update-index', { method: 'POST', body: { hub_name: hub, index: next + 1 } }).catch((err) =>
            console.error('❌ Failed to update batch index:', err),
          )
        }
      }
      activeBulkJobIdRef.current = null
      bulkCompletedRef.current.delete(info.job_id)
      setBulkSending(false)
      flushResponses()
      await syncStatsFromServer()
      await refreshHistoryRef.current()
    } catch {
      /* no active job -- nothing to resume */
    }
  }, [waitForBulkJob, flushResponses, syncStatsFromServer])

  useEffect(() => {
    if (!currentHubName) return
    void resumeActiveBulkJobIfAny()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentHubName])

  // Scenario runs and run groups send through the very same bulk service as this tab: while this tab is showing, pick up
  // such a job (its progress bar, rates and responses appear here) a couple of seconds after it starts.
  const ordersShowing = useTabActive()
  useEffect(() => {
    if (!ordersShowing || !currentHubName || !hubConnected) return
    const t = setInterval(() => { if (!activeBulkJobIdRef.current && !bulkSendingRef.current) void resumeActiveBulkJobIfAny() }, 2500)
    return () => clearInterval(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ordersShowing, currentHubName, hubConnected])

  // ── Modify / Cancel ──────────────────────────────────────────────────
  const fetchStructure = (type: string, length?: number) =>
    apiFetch<MessageStructureResponse>(`/api/messages/structure/${type}${length ? `?length=${length}` : ''}`).then((r) => r.fields)
  const parseRawMessage = (raw: string, type: string) =>
    apiFetch<ParseMessageResponse>('/api/messages/parse', { method: 'POST', body: { raw_message: raw, message_type: type } }).then((r) => r.fields)

  const openModify = async (item: HistoryItem) => {
    const acceptedRaw = acceptedResponseRawRef.current.get(item.orderId)
    if (!acceptedRaw) {
      toast.error('No 0172 acceptance found for this order yet — cannot modify.')
      return
    }
    try {
      const isCross = item.rawMessage.length >= 311
      const [structure, originalFields, acceptedFields] = await Promise.all([
        fetchStructure('0002', isCross ? item.rawMessage.length : undefined),
        parseRawMessage(item.rawMessage, '0001'),
        parseRawMessage(acceptedRaw, '0172'),
      ])
      const merged = { ...originalFields }
      merged.CFon = '0002'
      merged.DSaiOM = acceptedFields.DSaiOM
      merged.NSeqOM = acceptedFields.NSeqOM
      merged.CValISIN = acceptedFields.CValISIN
      merged.QRestModAtd = acceptedFields.QTitTotOM
      setActionState({ mode: 'modify', orderId: item.orderId, structure, fields: merged, locked: new Set(['CFon', 'DSaiOM', 'NSeqOM', 'CValISIN']) })
    } catch (err) {
      toast.error(`Failed to prepare modification: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  const openCancel = async (item: HistoryItem) => {
    const acceptedRaw = acceptedResponseRawRef.current.get(item.orderId)
    if (!acceptedRaw) {
      toast.error('No 0172 acceptance found for this order yet — cannot cancel.')
      return
    }
    try {
      const [structure, acceptedFields, originalFields] = await Promise.all([
        fetchStructure('0003'),
        parseRawMessage(acceptedRaw, '0172'),
        parseRawMessage(item.rawMessage, '0001').catch(() => ({}) as Record<string, string>),
      ])
      const merged = {
        LRfIntAdfMsg: originalFields.LRfIntAdfMsg || '',
        CFon: '0003',
        DSaiOM: acceptedFields.DSaiOM,
        NSeqOM: acceptedFields.NSeqOM,
        CIdAdfEmet: acceptedFields.CIdAdfEmet,
        CValISIN: acceptedFields.CValISIN,
        ISensOM: acceptedFields.ISensOM,
      }
      setActionState({ mode: 'cancel', orderId: item.orderId, structure, fields: merged, locked: new Set(structure.map((f) => f.name)) })
    } catch (err) {
      toast.error(`Failed to prepare cancellation: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }

  const sendOrderAction = async (fields: Record<string, string>) => {
    if (!actionState || !currentHubName || !hubConnected) {
      toast.error('No hub connected!')
      return
    }
    setActionSending(true)
    try {
      const built = await apiFetch<{ raw_message: string }>('/api/messages/build', {
        method: 'POST',
        body: { message_type: actionState.mode === 'modify' ? '0002' : '0003', fields },
      })
      const data = await apiFetch<SendOrderResponse>('/api/orders/send', {
        method: 'POST',
        body: { message: built.raw_message, hub_name: currentHubName },
      })
      recordSent(data.msg_id, built.raw_message)
      logOperation(`${actionState.mode === 'modify' ? 'Modify' : 'Cancel'} sent for order ${actionState.orderId} → new order ${data.msg_id}`, 'info')
      setActionState(null)
    } catch (err) {
      const message = err instanceof Error ? err.message : 'unknown error'
      logOperation(`${actionState.mode === 'modify' ? 'Modify' : 'Cancel'} send failed: ${message}`, 'error')
      toast.error(`Send failed: ${message}`)
    } finally {
      setActionSending(false)
    }
  }

  // ── Load/refresh history from server -- the source of truth for both
  // single AND bulk sends. Bulk sends deliberately never add rows to
  // local history live (batching that DOM/state work for a fast bulk
  // send isn't worth it) -- the backend already recorded every bulk
  // order and its responses, so a refresh from here after a bulk job
  // completes is what actually makes bulk-sent orders (and their
  // responses) show up, matching the legacy app's own
  // refreshOrderHistoryFromServer() call at the same point.
  // Registers server-known responses so a hub backlog re-delivery after a
  // refresh doesn't re-count stats already stored in Redis, and so Modify /
  // Cancel have the 0172 text they need (legacy restore: countedResponses
  // pre-population + acceptedResponseRaw).
  const registerHistoryRefs = useCallback((items: HistoryItem[]) => {
    items.forEach((it) => {
      const counted = countedResponsesRef.current.get(it.orderId) ?? new Set<string>()
      countedResponsesRef.current.set(it.orderId, counted)
      for (const r of it.responses) {
        counted.add(r.messageType)
        if (r.messageType === '0144' || r.messageType === '0147') counted.add('rejection_counted')
        if (r.messageType === '0172') acceptedResponseRawRef.current.set(it.orderId, r.raw)
      }
      if (it.responses.length > 0) respondedOrderIdsRef.current.add(it.orderId)
    })
  }, [])

  const refreshHistoryFromServer = useCallback(async () => {
    if (!currentHubName) return
    // An active exact-ID search replaces the visible list on purpose; a
    // background refresh (e.g. every 3s during a bulk send) must not wipe it.
    if (searchActiveRef.current) return
    try {
      // Redis order records look like { order_id, raw_order_data, sent_at,
      // status, responses: [{ type, data, received_at }] } -- NOT the
      // raw_message / message_type / raw_response names this used to read
      // (that mismatch threw inside the map and silently wiped the history).
      const res = await apiFetch<{ orders: ServerOrderRecord[] }>(
        `/api/orders/history?hub_name=${encodeURIComponent(currentHubName)}&limit=${ORDER_HISTORY_PAGE_SIZE}&offset=0`,
      )
      const items: HistoryItem[] = (res.orders || []).map(toHistoryItem)
      registerHistoryRefs(items)
      setHistory(items)
      setHistoryOffset(items.length)
      setHistoryHasMore(items.length === ORDER_HISTORY_PAGE_SIZE)
    } catch {
      /* history refresh is best-effort -- live WS-driven state (stats, flow chart) is unaffected */
    }
  }, [currentHubName, registerHistoryRefs])

  refreshHistoryRef.current = refreshHistoryFromServer

  // "Load 100 More" (legacy loadMoreOrderHistory): the next page by offset,
  // appended at the BOTTOM (older entries) and never evicting what's shown --
  // the point of clicking is to see beyond the normal cap.
  const loadMoreHistory = async () => {
    if (!currentHubName || searchActiveRef.current || historyLoadingMore) return
    setHistoryLoadingMore(true)
    try {
      const res = await apiFetch<{ orders: ServerOrderRecord[] }>(
        `/api/orders/history?hub_name=${encodeURIComponent(currentHubName)}&limit=${ORDER_HISTORY_PAGE_SIZE}&offset=${historyOffset}`,
      )
      const items: HistoryItem[] = (res.orders || []).map(toHistoryItem)
      registerHistoryRefs(items)
      setHistory((prev) => {
        const have = new Set(prev.map((h) => h.orderId))
        return [...prev, ...items.filter((it) => !have.has(it.orderId))]
      })
      setHistoryOffset((o) => o + items.length)
      setHistoryHasMore(items.length === ORDER_HISTORY_PAGE_SIZE)
    } catch (err) {
      console.error('Failed to load more history:', err)
      toast.error(`Failed to load more history: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      setHistoryLoadingMore(false)
    }
  }

  // Exact Order-ID search (legacy searchOrderHistory): a direct lookup, not a
  // scan of whatever page happens to be loaded. While active it replaces the
  // visible list with just the match; Clear restores the paged view.
  const searchHistory = async () => {
    const orderId = searchInput.trim()
    if (!orderId) return
    if (!currentHubName) {
      toast.error('Connect to a hub first')
      return
    }
    setSearchStatus('Searching…')
    searchActiveRef.current = true
    setSearchActive(true)
    try {
      const data = await apiFetch<{ order: ServerOrderRecord }>(
        `/api/orders/history/search?order_id=${encodeURIComponent(orderId)}&hub_name=${encodeURIComponent(currentHubName)}`,
      )
      const item = toHistoryItem(data.order)
      registerHistoryRefs([item])
      setHistory([item])
      setSearchStatus(`Showing 1 result for Order ID "${orderId}".`)
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        setHistory([])
        setSearchStatus(`No order found with ID "${orderId}" for this hub.`)
      } else {
        setSearchStatus(`Search failed: ${err instanceof Error ? err.message : 'unknown error'}`)
      }
    }
  }

  const clearHistorySearch = async () => {
    searchActiveRef.current = false
    setSearchActive(false)
    setSearchInput('')
    setSearchStatus('')
    await refreshHistoryFromServer()
  }

  // While a bulk job runs, refresh the visible history from the server every
  // few seconds so the rows (and their colours) fill in live instead of
  // appearing only when the job ends.
  useEffect(() => {
    if (!bulkSending) return
    const t = setInterval(() => refreshHistoryFromServer(), 3000)
    return () => clearInterval(t)
  }, [bulkSending, refreshHistoryFromServer])

  useEffect(() => {
    refreshHistoryFromServer()
    syncStatsFromServer()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentHubName])

  const clearHistory = async () => {
    const ok = await confirmDialog({ title: 'Clear Order History', message: 'Clear all order history? (Statistics are preserved.)', destructive: true })
    if (!ok) return
    try {
      await apiFetch('/api/orders/history', { method: 'DELETE' })
      toast.success('Order history cleared')
    } catch (err) {
      // Legacy "Clear History" only emptied the visible list (stats and the
      // Redis record untouched), so if the server-side delete isn't available
      // still clear the view rather than doing nothing.
      toast.warning(`Cleared the list locally; server history was not deleted (${err instanceof Error ? err.message : 'unknown error'})`)
    }
    setHistory([])
    setHistoryOffset(0)
    setHistoryHasMore(false)
    searchActiveRef.current = false
    setSearchActive(false)
    setSearchStatus('')
    logOperation('🗑️ History cleared', 'info')
  }

  // Resets the client half of statistics (legacy resetAllStatistics()).
  const resetLocalStatistics = (preserveFlow = false) => {
    setOrderStats({ sent: 0, accepted: 0, rejected: 0, executed: 0, pending: 0 })
    countedResponsesRef.current.clear()
    respondedOrderIdsRef.current.clear()
    acceptedResponseRawRef.current.clear()
    respQueueRef.current = []
    if (!preserveFlow) clearFlowBuffer()
  }

  const clearAnalytics = async () => {
    const ok = await confirmDialog({
      title: 'Clear Analytics',
      message: 'Clear the statistics, the Distribution chart and the Real-time Flow chart for this hub?',
      destructive: true,
    })
    if (!ok) return
    // Client side first (counters, tracking sets, pie AND the Real-time Flow
    // chart -- the legacy reset cleared every chart dataset), then the
    // authoritative server counters, otherwise the next sync would just
    // restore the old totals.
    resetLocalStatistics(false)
    try {
      await apiFetch(`/api/analytics/reset${currentHubName ? `?hub_name=${encodeURIComponent(currentHubName)}` : ''}`, { method: 'POST' })
      toast.success('Analytics cleared')
    } catch (err) {
      const message = err instanceof Error ? err.message : 'unknown error'
      logOperation(`⚠️ Analytics cleared locally, but the server-side reset failed: ${message} (they may reappear on next sync)`, 'warning')
      toast.warning(`Cleared locally, but the server-side reset failed: ${message}`)
    }
    logOperation('🔄 Analytics cleared', 'info')
  }

  // ── Restore everything from Redis (legacy restoreOrdersStateFromRedis) ──
  // POST /api/sessions/restore rehydrates the backend's in-memory session
  // state AND returns what this tab needs to repaint after a refresh or
  // re-login: statistics, the first history page, and the uploaded batch
  // file with its progress. Triggered through the session store's
  // restoreNonce (bootstrap on app start, session_ready, ...).
  //
  // Same two layers of re-entrancy defence as the legacy function: a call
  // while one is running just awaits it, and one right after a completed
  // restore is skipped (RESTORE_COOLDOWN_MS) -- two overlapping restores each
  // start by zeroing the counters and could wipe each other's fresh numbers.
  const restoreInFlightRef = useRef<Promise<void> | null>(null)
  const lastRestoreAtRef = useRef(0)

  // What is left of a loaded file / the compose box after the server no longer holds anything for this hub
  // (market simulator updated or reinstalled, session gone): clear it so no stale name or raw text is shown.
  const clearLoadedFile = () => {
    setBulkOrders([]); holdOnServer(null); bulkOrdersRef.current = []
    setCurrentOrderIndex(-1); setPreviewOrderIndex(-1); currentIndexRef.current = -1
    batchIdRef.current = null; lastFileNameRef.current = ''; stagedRef.current = false
    setTypeBadge(''); setRawOrderInput(''); setParsedOrder(null); setGenericParsed(null); setFileInfo('')
    try { sessionStorage.removeItem('marketSimOrdersState_v1') } catch { /* non-fatal */ }
    idbSet('ordersBulkFile_v1', []).catch(() => {})
  }
  const restoreFromServerImpl = async () => {
    const { currentHubName: hub } = useSessionStore.getState()
    const token = useAuthStore.getState().authToken
    if (!hub || !token) return
    await localRestoreRef.current // let the local snapshot land first; Redis wins below

    // FIX-D (legacy): reset ALL in-memory counters/tracking before restoring,
    // otherwise the tracking sets grow across sessions and pending exceeds sent.
    // The flow chart is deliberately preserved (it has its own persistence).
    resetLocalStatistics(true)

    try {
      const data = await apiFetch<SessionRestoreResponse>('/api/sessions/restore', { method: 'POST', body: { hub_name: hub } })
      if (data.status === 'no_session') {
        useSessionStore.getState().setSessionStatus('no_session')
        clearLoadedFile()
        return
      }
      if (data.status !== 'restored') {
        logOperation(`❌ Restoration error: ${data.error || data.status}`, 'error')
        return
      }

      // Statistics -- pending comes from the backend as-is (it is the
      // per-order-accurate value; recomputing it here under-subtracts orders
      // whose first response was a fill).
      const st = data.stats || {}
      setOrderStats({
        sent: st.sent || 0,
        accepted: st.accepted || 0,
        rejected: st.rejected || 0,
        executed: st.executed || 0,
        pending: Math.max(0, st.pending || 0),
      })

      // Order history (page 1) + "Load More" pagination state
      const orders = (data.orders || []).map(toHistoryItem)
      if (orders.length > 0) {
        registerHistoryRefs(orders)
        setHistory(orders)
        setHistoryOffset(orders.length)
        setHistoryHasMore(orders.length === ORDER_HISTORY_PAGE_SIZE)
        searchActiveRef.current = false
        setSearchActive(false)
        setSearchStatus('')
      }

      // Batch file: lines, progress, filename
      if (!data.batch_file && !stagedRef.current) clearLoadedFile()
      if (data.batch_file) {
        const batch = data.batch_file
        const lines = batch.orders || []
        const sent = batch.current_index || 0
        const total = batch.total_orders || lines.length
        const lastSent = sent - 1
        // A file's first order is previewed the moment it loads (nothing sent
        // yet), and current_index=0 is indistinguishable in Redis from "just
        // loaded" -- so with orders present, default the preview to the first.
        const preview = lines.length > 0 ? Math.max(0, lastSent) : lastSent
        // A big file stays on the server after a refresh too: the old behaviour streamed every line back into the tab.
        const heldOnRestore = total > HELD_RESTORE_LINES
        if (heldOnRestore) holdOnServer(total)
        else holdOnServer(null)
        bulkOrdersRef.current = heldOnRestore ? [] : lines
        currentIndexRef.current = lastSent
        setBulkOrders(heldOnRestore ? [] : lines)
        setCurrentOrderIndex(lastSent)
        setPreviewOrderIndex(preview)
        batchIdRef.current = `${useAuthStore.getState().userId}_${hub}_restored`
        serverBatchSyncedRef.current = true
        if (!heldOnRestore && total > lines.length) {
          // Huge file: the restore call returns the first page only; stream the
          // rest in 5000-line pages in the background (never one giant response).
          void (async () => {
            let all = lines.slice()
            while (all.length < total) {
              try {
                const r = await apiFetch<{ orders: string[] }>(`/api/batch/slice?hub_name=${encodeURIComponent(hub)}&start=${all.length}&count=5000`)
                if (!r.orders?.length) break
                all = all.concat(r.orders)
                if (all.length % 100000 < 5000 || all.length >= total) {
                  bulkOrdersRef.current = all
                  setBulkOrders(all)
                  setFileInfo(`📁 ${batch.filename}  (loading ${all.length.toLocaleString()}/${total.toLocaleString()}…)`)
                }
              } catch {
                break
              }
            }
            bulkOrdersRef.current = all
            setBulkOrders(all)
            setFileInfo(`📁 ${batch.filename}  (${total} orders, ${sent} sent, ${total - sent} remaining)`)
          })()
        }
        // Re-populate the raw box from the restored position (without
        // re-persisting an index we just read).
        if (heldOnRestore) { if (preview >= 0 && preview < total) loadOrderAtIndex(preview, undefined, false) }
        else if (preview >= 0 && preview < lines.length) loadOrderAtIndex(preview, lines, false)
        setFileInfo(`📁 ${batch.filename}  (${total.toLocaleString()} orders, ${sent.toLocaleString()} sent, ${(total - sent).toLocaleString()} remaining${heldOnRestore ? ' · kept on the server' : ''})`)
        logOperation(`📁 Restored batch: ${batch.filename} (${sent}/${total} sent)`, 'success')
      }

      // Reattach to a bulk send still running on the backend
      void resumeActiveBulkJobIfAny()

      const info = data.session_info || {}
      useSessionStore.getState().setSessionStatus(info.status || 'active', {
        counter: info.current_counter ?? null,
        stats: { sent: st.sent || 0, accepted: st.accepted || 0 },
      })
      logOperation(`✅ Session restored: ${orders.length} orders, ${st.sent || 0} sent`, 'success')
    } catch (err) {
      console.error('❌ RESTORATION FAILED', err)
      logOperation('❌ Failed to restore session state', 'error')
    }
  }

  restoreImplRef.current = restoreFromServerImpl

  const restoreFromServer = useCallback(async () => {
    if (restoreInFlightRef.current) return restoreInFlightRef.current
    if (lastRestoreAtRef.current && Date.now() - lastRestoreAtRef.current < RESTORE_COOLDOWN_MS) {
      // Still tell the backend we're ready for any buffered responses.
      wsManager.send({ type: 'ready_for_flush' })
      return
    }
    restoreInFlightRef.current = restoreImplRef.current()
      .catch(() => {})
      .finally(() => {
        restoreInFlightRef.current = null
        lastRestoreAtRef.current = Date.now()
        // BUG-4 FIX (legacy): restore THEN flush, never the other way round --
        // buffered responses flushed before the history DOM exists were dropped.
        wsManager.send({ type: 'ready_for_flush' })
      })
    return restoreInFlightRef.current
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  useEffect(() => {
    if (restoreNonce > 0) void restoreFromServer()
  }, [restoreNonce, restoreFromServer])

  // ── Full reset on hub disconnect (legacy clearOrdersTabState) ───────────
  // Disconnecting is a session boundary -- you may be about to connect a
  // completely different hub -- so statistics, both charts, the Operation Log,
  // Order History and the loaded file are all cleared, like a fresh page load.
  useEffect(() => {
    if (resetNonce === 0) return
    setBulkOrders([])
    holdOnServer(null)
    bulkOrdersRef.current = []
    setCurrentOrderIndex(-1)
    setPreviewOrderIndex(-1)
    currentIndexRef.current = -1
    batchIdRef.current = null
    if (persistIndexTimer.current) clearTimeout(persistIndexTimer.current)
    setRawOrderInput('')
    setParsedOrder(null)
    setFileInfo('')
    setHistory([])
    setHistoryOffset(0)
    setHistoryHasMore(false)
    searchActiveRef.current = false
    setSearchActive(false)
    setSearchInput('')
    setSearchStatus('')
    setDatetimeStatus('')
    lastFileNameRef.current = ''; stagedRef.current = false; setTypeBadge(''); setGenericParsed(null)
    idbSet('ordersBulkFile_v1', []).catch(() => {})
    activeBulkJobIdRef.current = null
    setBulkSending(false)
    setBulkProgress({ done: 0, total: 0 })
    resetLocalStatistics(false)
    clearOperationLog()
    try {
      sessionStorage.removeItem('marketSimOrdersState_v1')
    } catch {
      /* non-fatal */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resetNonce])

  // Port of the legacy `tabSwitched` listener for Orders: charts created
  // while their tab was hidden measure 0x0 until told to re-measure; the
  // session status is also re-read on every visit.
  useTabActivation('orders', () => {
    lineChartRef.current?.resize()
    if (useSessionStore.getState().currentHubName) void refreshSessionInfo()
  })

  // Edit from history: put the raw text in the compose box AND open the
  // editable field grid for that order (like the legacy editOrderInHistory),
  // so values can be changed field by field or in the text box.
  const composeCardRef = useRef<HTMLDivElement>(null)
  const editHistoryItem = async (item: HistoryItem) => {
    setRawOrderInput(item.rawMessage)
    try {
      const { structure, fields } = await loadParsed(item.rawMessage, item.messageType)
      setParsedOrder({ messageType: item.messageType, structure, fields })
      logOperation(`Loaded order ${item.orderId} for editing`, 'info')
      composeCardRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' })
    } catch (err) {
      setParsedOrder(null)
      toast.error(`Could not parse order ${item.orderId} for editing: ${err instanceof Error ? err.message : 'unknown error'}`)
    }
  }
  const [inspect, setInspect] = useState<InspectTarget | null>(null)
  const historyActionsRef = useRef<HistoryActions>({ onModify: () => {}, onCancel: () => {}, onEdit: () => {}, onInspect: () => {} })
  historyActionsRef.current = {
    onModify: openModify,
    onCancel: openCancel,
    onEdit: editHistoryItem,
    onInspect: (item) => setInspect({ orderId: item.orderId, rawMessage: item.rawMessage, messageType: item.messageType, responses: item.responses }),
  }

  const noHub = !currentHubName
  const liveBulk = useLiveStore((st) => st.bulk)

  // Feed the always-visible status bar.
  useEffect(() => {
    useLiveStore.getState().publish({ pending: orderStats.pending })
  }, [orderStats.pending])

  return (
    <div className="space-y-4">
      <MessageTypesDialog open={typesOpen} hub={batchHub} fileName={lastFileNameRef.current} onClose={() => setTypesOpen(false)} onApplied={(sel, total) => {
        // From now on the server holds the (selected) lines: the browser copy is dropped and everything counts the selection.
        const n = sel ?? total
        setBulkOrders([]); bulkOrdersRef.current = []
        holdOnServer(n); serverBatchSyncedRef.current = true; setTypeBadge(sel === null ? '' : 'filtered')
        currentIndexRef.current = -1; setCurrentOrderIndex(-1)
        setFileInfo(`📁 ${lastFileNameRef.current}  (${n.toLocaleString()} ${sel === null ? 'orders' : 'selected lines'} · kept on the server)`)
        if (n > 0) loadOrderAtIndex(0)
      }} />

      {/* Matches the legacy .orders-container: exact 1fr/1fr split (collapsing to
          one column below 1024px), left = order entry + history, right = analytics. */}
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        {/* ═══ LEFT: Order Entry ═══ */}
        <div className="space-y-4">
          <Card className="border-t-4 border-t-fuchsia-400">
            <CardContent className="pt-5">
              <SectionPill icon={FileStack} color="pink">
                Bulk Order File
              </SectionPill>
              {/* The file loader: a soft gradient panel with a hairline ring (no dashed border, no flat blue fill). */}
              <div className="flex flex-nowrap items-center gap-3 rounded-2xl bg-gradient-to-r from-violet-500/[0.08] via-sky-500/[0.05] to-fuchsia-500/[0.08] p-3 shadow-sm ring-1 ring-inset ring-violet-300/40">
                <input ref={fileInputRef} type="file" className="hidden" onChange={handleFileChange} />
                <Button variant="default" className="shrink-0" onClick={() => fileInputRef.current?.click()}>
                  <FolderOpen className="h-3.5 w-3.5" /> Load File
                </Button>
                <span className="inline-flex min-w-0 flex-1 items-center gap-2 rounded-full bg-surface/80 px-3 py-1 text-sm font-medium text-gray-600 shadow-sm ring-1 ring-black/5">
                  <span className={`h-2 w-2 shrink-0 rounded-full ${fileInfo ? 'bg-emerald-500 shadow-[0_0_6px_rgba(16,185,129,.7)]' : 'bg-gray-300'}`} aria-hidden />
                  <span className="scroll-thin min-w-0 flex-1 overflow-x-auto whitespace-nowrap" title={undefined}>{
                    /* only the file name: counts and sent/remaining numbers are left to the Message types panel; progress messages while reading still show */
                    fileInfo ? (fileInfo.startsWith('📁') ? fileInfo.replace(/^📁\s*/, '').replace(/\s*\([^)]*\)\s*$/, '') : fileInfo) : 'No file loaded'}</span>
                </span>
                  <button type="button" disabled={orderCount === 0 && !fileInfo} onClick={() => setTypesOpen(true)}
                    className="group inline-flex h-9 shrink-0 items-center gap-2 whitespace-nowrap rounded-xl bg-violet-500/10 px-3 text-sm font-bold text-violet-800 shadow-sm ring-1 ring-inset ring-violet-400/50 transition hover:bg-violet-500/10 hover:ring-violet-500 disabled:pointer-events-none disabled:opacity-45">
                    <span className="flex h-6 w-6 items-center justify-center rounded-lg bg-gradient-to-br from-fuchsia-500 to-violet-600 text-white shadow-sm transition group-hover:scale-110"><ListFilter className="h-3.5 w-3.5" /></span>
                    Message types
                    {typeBadge && <span className="flex h-4 w-4 items-center justify-center rounded-full bg-violet-600 text-white" ><Check className="h-3 w-3" aria-hidden /></span>}
                  </button>
                <Button variant="ghost" size="icon" className="shrink-0" disabled={orderCount === 0 || serverTotal !== null} title={serverTotal !== null ? 'This file is kept on the server (too large for the browser): share it from the Team library instead' : 'Share this orders file with a team group'} aria-label="Share orders file with team" onClick={() => shareToTeam({ kind: 'orders_file', title: lastFileNameRef.current.replace(/\.[^.]+$/, '') || 'Orders', filename: lastFileNameRef.current || 'orders.txt', description: `${orderCount.toLocaleString()} orders`, getBlob: async () => new Blob([bulkOrders.join('\n'), '\n'], { type: 'text/plain' }) })}>
                  <Share2 className="h-4 w-4" />
                </Button>
              </div>

              <div className="mt-3 flex flex-wrap items-center gap-2">
                <Button size="icon" variant="parse" aria-label="Previous order" title="Previous order" disabled={orderCount === 0 || previewOrderIndex <= 0} onClick={goPrev}>
                  <SkipBack className="h-3.5 w-3.5" />
                </Button>
                <span className="min-w-[90px] flex-1 rounded-md border border-indigo-300 bg-indigo-50 px-3 py-1.5 text-center text-sm font-bold tabular-nums text-indigo-700">
                  {previewOrderIndex + 1} / {orderCount}
                </span>
                <Button size="icon" variant="parse" aria-label="Next order" title="Next order" disabled={orderCount === 0 || previewOrderIndex >= orderCount - 1} onClick={goNext}>
                  <SkipForward className="h-3.5 w-3.5" />
                </Button>
                <Button size="sm" variant="ghost" disabled={orderCount === 0} onClick={resetCounter}>
                  <RotateCcw className="h-3.5 w-3.5" /> Reset Counter
                </Button>
                <span className="mx-1 hidden h-6 w-px bg-border sm:block" aria-hidden />
                <Input type="number" min={1} aria-label="Number of orders to send" className="w-24" value={sendN} onChange={(e) => setSendN(e.target.value)} />
                <Button variant="success" disabled={orderCount === 0 || bulkSending || noHub || !wsConnected} onClick={sendNOrders}>
                  <Play className="h-3.5 w-3.5" /> Send N
                </Button>
                <Button variant="cta" disabled={orderCount === 0 || bulkSending || noHub || !wsConnected || currentOrderIndex >= orderCount - 1} onClick={sendAllOrders}>
                  <Layers className="h-3.5 w-3.5" /> Send All
                </Button>


                {bulkSending && slowSend && (
                  <Button variant="danger" className="animate-in fade-in zoom-in-95 duration-200" disabled={stopping} onClick={abortBulkSend}>
                    <Pause className="h-3.5 w-3.5" /> {stopping ? 'Stopping…' : 'Stop'}
                  </Button>
                )}
              </div>

              {(slowSend || stopping) && <BulkProgress bulk={liveBulk} stopping={stopping} className="mt-3 animate-in fade-in duration-200" />}

              {/* Legacy "Order Date/Time" pre-processing: re-stamp DSaiOM / DHSaiOmAdf
                  (and DHSaiOmAdf_cross) in every loaded 0001/0002 line before sending,
                  so an old file's baked-in timestamp isn't rejected as stale. */}
              <div className="mt-3 rounded-lg border border-border bg-surface p-2">
                <div className="flex flex-nowrap items-center gap-2">
                  <Button
                    size="sm"
                    variant="info"
                    className="shrink-0"
                    disabled={orderCount === 0 || bulkSending || restamping}
                    onClick={applyCurrentTimeToBulkOrders}
                  >
                    <Zap className="h-3.5 w-3.5" /> Use Current Time
                  </Button>
                  {/* Same popup picker as Generate Orders' DHSaiOmAdf: calendar on the left, time wheels on the right. */}
                  <DateTimePicker
                    className="h-8 w-[250px] min-w-[110px] shrink text-xs"
                    value={datetimeInput}
                    onChange={setDatetimeInput}
                    disabled={orderCount === 0 || bulkSending || restamping}
                  />
                  <Button
                    size="sm"
                    variant="warning"
                    className="shrink-0"
                    disabled={orderCount === 0 || bulkSending || restamping}
                    onClick={applyCustomTimeToBulkOrders}
                  >
                    <Clock className="h-3.5 w-3.5" /> Apply Custom Time
                  </Button>
                  <MarketDay hub={batchHub} sendHub={currentHubName} pickedDateTime={datetimeInput} stampFrom={(dt) => applyDatetimeToBulkOrders(dt)} ready={!!currentHubName && wsConnected && hubConnected} busy={bulkSending} hasFile={orderCount > 0}
                  onFinished={() => { void syncStatsFromServer(); void refreshHistoryFromServer() }} onTick={() => { void syncStatsFromServer(); void refreshHistoryFromServer() }} />
                </div>
                {datetimeStatus && <p className="mt-1.5 text-[11px] text-gray-500">{datetimeStatus}</p>}
              </div>
            </CardContent>
          </Card>

          <Card className="border-t-4 border-t-emerald-400">
            <div ref={composeCardRef} />
            <CardContent className="pt-5">
              <SectionPill icon={FileCode2} color="green">
                Raw Order
              </SectionPill>
              <textarea
                className="h-28 w-full rounded-md border border-input bg-surface p-2.5 font-mono text-xs shadow-sm"
                maxLength={9500}
                placeholder="An SLE or RLC message (the application-data part, after the 362-byte admin area) — the type is recognised automatically…"
                value={rawOrderInput}
                onChange={(e) => { setRawOrderInput(e.target.value); setGenericParsed(null) }}
              />
              <div className="mt-2 flex flex-wrap gap-2">
                <Button variant="success" disabled={sendingSingle || noHub || !hubConnected} onClick={sendRawOrder}>
                  <Send className="h-3.5 w-3.5" /> Send
                </Button>
                <Button variant="info" onClick={parseRawOrder}>
                  <PenSquare className="h-3.5 w-3.5" /> Parse &amp; Edit
                </Button>
                <Button
                  variant="outline"
                  onClick={() => {
                    setRawOrderInput('')
                    setParsedOrder(null)
                  }}
                >
                  Clear
                </Button>
              </div>

              {genericParsed && <ParsedTable det={genericParsed} />}
              {parsedOrder && (
                <ParsedOrderEditor
                  structure={parsedOrder.structure}
                  fields={parsedOrder.fields}
                  onSend={sendParsedOrder}
                  onCancel={() => setParsedOrder(null)}
                />
              )}
            </CardContent>
          </Card>

          <Card className="border-t-4 border-t-violet-400">
            <CardContent className="pt-5">
              <div className="mb-3.5 flex items-center justify-between">
                <SectionPill icon={History} color="indigo" className="mb-0">
                  Order History ({history.length})
                </SectionPill>
                <Button size="sm" variant="ghost" onClick={clearHistory}>
                  <Trash2 className="h-3.5 w-3.5" /> Clear
                </Button>
              </div>

              {/* Legacy exact-Order-ID search (direct Redis lookup, not a scan of the loaded page) */}
              <div className="mb-2 flex gap-2">
                <Input
                  data-shortcut-search
                  aria-label="Search by exact Order ID"
                  className="h-9 flex-1"
                  placeholder="Search by exact Order ID..."
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      e.preventDefault()
                      void searchHistory()
                    }
                  }}
                />
                <Button size="sm" className="h-9" disabled={!searchInput.trim() || !currentHubName} onClick={() => void searchHistory()}>
                  <Search className="h-3.5 w-3.5" /> Search
                </Button>
                {searchActive && (
                  <Button size="sm" variant="outline" className="h-9" onClick={() => void clearHistorySearch()}>
                    <X className="h-3.5 w-3.5" /> Clear
                  </Button>
                )}
              </div>
              {searchStatus && <p className="mb-2 text-[11px] text-gray-500">{searchStatus}</p>}

              {history.length === 0 ? (
                <p className="py-8 text-center text-gray-400">{searchActive ? 'No matching order.' : 'No orders sent yet this session.'}</p>
              ) : (
                <div className="max-h-[700px] space-y-2 overflow-y-auto">
                  {history.map((item) => (
                    <OrderHistoryCard key={item.orderId} item={item} actions={historyActionsRef} />
                  ))}
                </div>
              )}
              {historyHasMore && !searchActive && (
                <div className="mt-3 text-center">
                  <Button size="sm" variant="outline" disabled={historyLoadingMore} onClick={() => void loadMoreHistory()}>
                    <ChevronsDown className="h-3.5 w-3.5" /> {historyLoadingMore ? 'Loading…' : `Load ${ORDER_HISTORY_PAGE_SIZE} More`}
                  </Button>
                </div>
              )}
            </CardContent>
          </Card>
        </div>

        {/* ═══ RIGHT: Order Analytics & Operations ═══ */}
        <div className="space-y-4">
          <Card className="border-t-4 border-t-fuchsia-400">
            <CardContent className="pt-5">
              <SectionPill icon={BarChart3} color="pink">
                Order Analytics &amp; Operations
              </SectionPill>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-3">
                <StatTile label="Sent" value={orderStats.sent} kind="sent" />
                <StatTile label="Accepted" value={orderStats.accepted} kind="accepted" />
                <StatTile label="Rejected" value={orderStats.rejected} kind="rejected" />
                <StatTile label="Executed" value={orderStats.executed} kind="executed" />
                <StatTile label="Pending" value={orderStats.pending} kind="pending" />
                <Button variant="ghost" className="h-auto flex-col gap-1 rounded-xl border-2 border-border py-4 text-xs" onClick={clearAnalytics}>
                  <RotateCcw className="h-4 w-4" /> Reset
                </Button>
              </div>
            </CardContent>
          </Card>

          <Card className="border-t-4 border-t-pink-400">
            <CardContent className="pt-5">
              <SectionPill icon={PieChart} color="pink">
                Distribution
              </SectionPill>
              <div className="grid gap-6" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(min(300px, 100%), 1fr))" }}>
                <Suspense fallback={<div className="h-64" />}>
                  <DistributionPie stats={orderStats} />
                </Suspense>
                <Suspense fallback={<div className="h-64" />}>
                  <DistributionBars stats={orderStats} />
                </Suspense>
              </div>
            </CardContent>
          </Card>

          <Card className="border-t-4 border-t-cyan-400">
            <CardContent className="pt-5">
              <div className="mb-3.5 flex flex-wrap items-center justify-between gap-2">
                <SectionPill icon={ActivityIcon} color="teal" className="mb-0">
                  Real-time Flow
                </SectionPill>
                <Hint>{chartInfo('orders:flow')}</Hint>
                <div className="flex items-center gap-2">
                  <Combobox
                    size="sm"
                    accent="sky"
                    className="w-[130px]"
                    value={String(flowWindowSeconds)}
                    onChange={(v) => changeFlowWindow(parseInt(v, 10))}
                    options={[{ value: '60', label: 'Last 1 min' }, { value: '180', label: 'Last 3 min' }, { value: '300', label: 'Last 5 min' }, { value: '600', label: 'Last 10 min' }, { value: '1200', label: 'Last 20 min' }, { value: '1800', label: 'Last 30 min' }]}
                  />
                </div>
              </div>
              <div className="h-64">
                <Suspense fallback={null}>
                  <FlowLineChart ref={lineChartRef} />
                </Suspense>
              </div>
            </CardContent>
          </Card>

          <OperationLogPanel log={operationLog} listRef={logListRef} autoScrollRef={logAutoScrollRef} onClear={clearOperationLog} />
        </div>
      </div>

      <MessageInspector target={inspect} onClose={() => setInspect(null)} />

      <Dialog open={Boolean(actionState)} onOpenChange={(o) => !o && setActionState(null)}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
          <DialogHeader>
            <DialogTitle>
              {actionState?.mode === 'modify' ? 'Modify Order (0002)' : 'Cancel Order (0003)'}
            </DialogTitle>
          </DialogHeader>
          {actionState && (
            <ActionFieldsForm
              structure={actionState.structure}
              fields={actionState.fields}
              locked={actionState.locked}
              subtitle={
                actionState.mode === 'modify'
                  ? `Modifying order ${actionState.orderId}. DSaiOM, NSeqOM and CValISIN are locked to the hub's own confirmation.`
                  : `Cancelling order ${actionState.orderId}. All fields come from the hub's own 0172 confirmation.`
              }
              onSend={sendOrderAction}
              sending={actionSending}
              sendLabel={actionState.mode === 'modify' ? 'Send Modified Order' : 'Send Cancellation'}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
