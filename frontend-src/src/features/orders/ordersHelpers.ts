import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Share2 } from 'lucide-react'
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
import { restampLines } from './restamp'
// Chart.js (~65 kB gzip) is loaded when the charts first render, not up front.
const DistributionPie = lazy(() => import('./OrderCharts').then((m) => ({ default: m.DistributionPie })))
const FlowLineChart = lazy(() => import('./OrderCharts').then((m) => ({ default: m.FlowLineChart })))
import { BulkProgress } from './BulkProgress'
import { StatTile, OperationLogPanel, ParsedOrderEditor, ActionFieldsForm } from './OrderWidgets'
import { MessageInspector, type InspectTarget } from '@/features/inspector/MessageInspector'
import { useLiveStore } from '@/store/live'
import { markRecording } from '@/lib/recordMarker'
import { readLinesStreaming, linesToBlob } from '@/lib/bigfile'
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

export const NSC_MESSAGE_TYPES = [
  '0001', '0002', '0003', '0065', '0100', '0101', '0102',
  '0103', '0105', '0106', '0138', '0144', '0147', '0172',
  '0175', '0181', '0182',
]
export const MIN_ADMIN_PREFIX = 362
export const MAX_ORDER_HISTORY = 300
export const SINGLE_OCCURRENCE_TYPES = new Set(['0172', '0144', '0147', '0182'])

// Real-time Flow chart: a continuous, event-driven ring buffer of
// per-second {t, sent, accepted, rejected, executed} buckets, ported
// from orders-core.js. Deliberately never reads orderStats -- it's fed
// directly by flowRecordEvent() at the same call sites that count a
// send/response, so a stats resync/reset can never distort its shape.
// Idle seconds are explicit zero-buckets so the chart scrolls forward
// continuously like a system monitor even when nothing is happening.
export const FLOW_BUFFER_SECONDS = 1800 // 30 minutes, always retained regardless of the displayed window
export const FLOW_STORAGE_KEY = 'marketSimFlowBuckets_v1'
export const FLOW_WINDOW_KEY = 'marketSimFlowWindow_v1'
export const FLOW_TICK_MS = 250
export const RATE_WINDOW_SECONDS = 2
// Operation Log now lives in store/oplog.ts (shared, 1000-entry cap like the legacy app).

// Order History server paging (legacy ORDER_HISTORY_PAGE_SIZE).
export const ORDER_HISTORY_PAGE_SIZE = 100
// A restore that completed this recently makes a following one skip instead
// of re-running the whole reset+refetch (legacy _RESTORE_COOLDOWN_MS).
export const RESTORE_COOLDOWN_MS = 5000


export interface FlowBucket {
  t: number
  sent: number
  accepted: number
  rejected: number
  executed: number
}
export function zeroBucket(t: number): FlowBucket {
  return { t, sent: 0, accepted: 0, rejected: 0, executed: 0 }
}

export function normalizeOrderId(id: string): string {
  const n = parseInt(id, 10)
  return isNaN(n) ? id : String(n).padStart(16, '0')
}

export interface ServerOrderRecord {
  order_id: string
  message_type?: string
  raw_order_data?: string
  sent_at?: string
  status?: string
  responses?: { type: string; data: string; received_at?: string }[]
}

// Redis order record -> History row. Shared by the restore, refresh, "Load
// More" and exact-ID search paths (legacy restoreOrderHistoryEntries()).
export function toHistoryItem(o: ServerOrderRecord): HistoryItem {
  const raw = o.raw_order_data || ''
  const responses = (o.responses || []).map((r) => ({
    messageType: r.type,
    raw: r.data || '',
    timestamp: r.received_at ? new Date(r.received_at).getTime() : Date.now(),
  }))
  return {
    orderId: normalizeOrderId(o.order_id),
    rawMessage: raw,
    messageType: o.message_type || (raw.length >= 20 ? raw.substring(16, 20) : 'UNKNOWN'),
    timestamp: o.sent_at ? new Date(o.sent_at).getTime() : Date.now(),
    responses,
    accepted: responses.some((r) => r.messageType === '0172'),
  }
}
