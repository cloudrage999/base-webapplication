import { useEffect } from 'react'
import { Activity, Gauge, Hourglass, Plug, Radio, ServerCog } from 'lucide-react'
import { cn } from '@/lib/utils'
import { useSessionStore } from '@/store/session'
import { useLiveStore } from '@/store/live'
import { useHealth } from '@/lib/useHealth'
import { Sparkline } from '@/components/ui/Sparkline'
import type { TabId } from '@/store/tabs'
import { HubSwitcher } from './HubSwitcher'
import { RecordControl } from './RecordControl'

// Mission-control strip, always visible above the tabs. It replaces the
// per-tab banner and the three stacked alert strips the Orders tab used to
// carry (No hub / WebSocket not connected / Current hub + status): one row,
// every signal, no scrolling. Items are buttons that jump to the tab where
// you would act on them.
const SESSION_TEXT: Record<string, string> = {
  no_session: 'No session',
  connecting: 'Connecting',
  clearing_backlog: 'Clearing backlog',
  active: 'Session active',
  ended: 'Session ended',
}

function Chip({ tone, children, title, onClick, className }: { tone: 'ok' | 'warn' | 'bad' | 'idle'; children: React.ReactNode; title?: string; onClick?: () => void; className?: string }) {
  const toneCls = {
    ok: 'text-st-accepted',
    warn: 'text-amber-700',
    bad: 'text-danger',
    idle: 'text-gray-500',
  }[tone]
  const dot = { ok: 'bg-st-accepted', warn: 'bg-amber-600', bad: 'bg-danger', idle: 'bg-gray-400' }[tone]
  const Comp = onClick ? 'button' : 'div'
  return (
    <Comp
      type={onClick ? 'button' : undefined}
      onClick={onClick}
      title={title}
      className={cn('flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-semibold', toneCls, onClick && 'hover:bg-muted', className)}
    >
      <span className={cn('h-2 w-2 shrink-0 rounded-full', dot)} aria-hidden />
      {children}
    </Comp>
  )
}

export function StatusBar({ onNavigate }: { onNavigate: (t: TabId) => void }) {
  const { currentHubName, hubConnected, wsConnected, sessionStatus } = useSessionStore()
  const { sendRate, recvRate, pending, sendHist, recvHist, bulk } = useLiveStore()
  const { data: health, isError, error } = useHealth()

  // 1 Hz sampler feeding the sparklines, independent of which tab is open.
  useEffect(() => {
    const id = setInterval(() => useLiveStore.getState().sample(), 1000)
    return () => clearInterval(id)
  }, [])

  const room = health?.mmtp
  const roomPct = room && room.window_size > 0 ? Math.round((room.window_room / room.window_size) * 100) : null
  const sessionTone = sessionStatus === 'active' ? 'ok' : sessionStatus === 'connecting' || sessionStatus === 'clearing_backlog' ? 'warn' : 'idle'
  const healthTone = isError || health?.status === 'down' ? 'bad' : health?.status === 'degraded' ? 'warn' : health ? 'ok' : 'idle'
  const httpStatus = (error as { status?: number } | null)?.status
  const healthText = isError ? (httpStatus ? `Backend error (HTTP ${httpStatus})` : 'Backend unreachable') : health ? (health.status === 'ok' ? 'Pipeline healthy' : health.status === 'degraded' ? 'Pipeline degraded' : 'Pipeline down') : 'Checking…'
  const healthDetail = health
    ? `Redis ${health.redis_ms ?? '—'} ms · loop lag p99 ${health.loop_lag_ms} ms · response queue ${health.response_queue_depth} · WS queue ${health.ws_send_queue} · Kafka ${health.kafka.connected ? 'up' : 'down'} · backend ${health.backend_id}`
    : ''

  return (
    <div
      role="status" data-tour="status"
      aria-label="Connection and pipeline status"
      className="status-bar mb-3 flex flex-wrap items-center gap-x-1 gap-y-1 rounded-xl border border-border bg-surface px-2 py-1 shadow-card 2xl:min-h-[46px] 2xl:flex-nowrap 2xl:overflow-hidden 2xl:whitespace-nowrap 2xl:[&>*]:shrink-0"
    >
      <HubSwitcher onManage={() => onNavigate('configuration')} />
      <Chip tone={sessionTone}>
        <Radio className="h-3.5 w-3.5" aria-hidden />
        {SESSION_TEXT[sessionStatus] ?? sessionStatus}
      </Chip>
      <Chip tone={wsConnected ? 'ok' : 'bad'} title={wsConnected ? 'WebSocket connected' : 'WebSocket not connected — responses cannot arrive'}>
        <Activity className="h-3.5 w-3.5" aria-hidden />
        WS {wsConnected ? 'live' : 'down'}
      </Chip>

      <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden />

      <div className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-st-sent" title="Send rate (orders/s), last 60 s">
        <Sparkline data={sendHist} label="Send rate, last 60 seconds" />
        <span className="num font-semibold text-gray-800">
          <span className="text-gray-500">Send </span>
          {sendRate.toFixed(0)}/s
        </span>
      </div>
      <div className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs text-st-accepted" title="Receive rate (responses/s), last 60 s">
        <Sparkline data={recvHist} label="Receive rate, last 60 seconds" />
        <span className="num font-semibold text-gray-800">
          <span className="text-gray-500">Recv </span>
          {recvRate.toFixed(0)}/s
        </span>
      </div>
      <div className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs font-semibold text-gray-800" title="Orders sent but not yet answered">
        <Hourglass className="h-3.5 w-3.5 text-st-pending" aria-hidden />
        <span className="num">{pending.toLocaleString()}</span>
        <span className="font-normal text-gray-500">pending</span>
      </div>
      <div className="flex items-center gap-1.5 rounded-lg px-2 py-1 text-xs" title={room ? `Hub window: ${room.window_room} of ${room.window_size} slots free` : undefined}>
        <Gauge className="h-3.5 w-3.5 text-gray-500" aria-hidden />
        <span className="text-gray-500">Window</span>
        <span className="h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
          <span className={cn('block h-full rounded-full', roomPct !== null && roomPct < 15 ? 'bg-amber-600' : 'bg-st-sent')} style={{ width: `${roomPct ?? 0}%` }} />
        </span>
        <span className="num font-semibold text-gray-800">{room ? `${room.window_room.toLocaleString()}/${room.window_size.toLocaleString()}` : '—'}</span>
      </div>

      {bulk.active && (
        <button
          type="button"
          onClick={() => onNavigate('orders')}
          className="flex items-center gap-2 rounded-lg bg-st-sent/10 px-2 py-1 text-xs font-semibold text-st-sent hover:bg-st-sent/15"
          title="Bulk send in progress — open Orders"
        >
          <span className="h-1.5 w-20 overflow-hidden rounded-full bg-st-sent/20" aria-hidden>
            <span className="block h-full rounded-full bg-st-sent" style={{ width: `${bulk.total ? Math.round(((bulk.phase === 'preparing' ? bulk.prepared : bulk.done) / bulk.total) * 100) : 0}%` }} />
          </span>
          <span className="num">
            {bulk.phase === 'preparing' ? 'Preparing' : 'Sending'} {bulk.total ? Math.round(((bulk.phase === 'preparing' ? bulk.prepared : bulk.done) / bulk.total) * 100) : 0}%
          </span>
        </button>
      )}

      <span className="mx-1 hidden h-5 w-px bg-border sm:block" aria-hidden />
      <RecordControl onNavigate={onNavigate} />

      <Chip tone={healthTone} className="ms-auto" title={healthDetail || healthText}>
        <ServerCog className="h-3.5 w-3.5" aria-hidden />
        {healthText}
        {health && health.status !== 'ok' && <span className="num font-normal opacity-80">· lag {health.loop_lag_ms} ms</span>}
      </Chip>
    </div>
  )
}
