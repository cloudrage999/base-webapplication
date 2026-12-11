import { fmtDateTime } from '@/lib/time'
import { ctxMenu } from '@/components/ui/context-menu'
import { Copy } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTabPoll } from '@/lib/tabActive'
import { usePersistedState } from '@/lib/usePersistedState'
import { useQuery } from '@tanstack/react-query'
import {
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  ScrollText,
  FileClock,
  Download,
  Search,
} from 'lucide-react'
import { apiFetch, apiDownload } from '@/lib/api'
import { EVENT_TYPE_LABELS } from './eventLabels'
import { toast } from 'sonner'
import { useAuthStore } from '@/store/auth'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Combobox } from '@/components/ui/pickers'
import { Badge } from '@/components/ui/badge'
import { Checkbox } from '@/components/ui/checkbox'
import { Label } from '@/components/ui/label'
import type { LogEntry, LogsResponse, LogSeverity } from '@/types/api'
import { copyWithToast } from '@/lib/clipboard'

const DEFAULT_PAGE_SIZE = 50
const PAGE_SIZES = [10, 20, 50, 100]


const SEVERITY_VARIANT: Record<LogSeverity, 'info' | 'warning' | 'danger'> = {
  info: 'info',
  warning: 'warning',
  error: 'danger',
}

// Non-admins only ever get their own session/connection events -- login
// history of OTHER users is never sent to a non-admin's browser at all
// (enforced server-side in main.py's get_logs(), not just hidden here).
//
// The old logs.js went to real lengths to avoid rebuilding this panel's
// DOM on every tab visit (a whole "build shell once per role" mechanism)
// because manual innerHTML rebuilds caused a visible reflow/"shake".
// React's diffing means that problem class doesn't exist here -- this
// component can just re-render normally on every filter/page/tab change
// with no special-casing needed to get the same smooth result.
const RANGES = [
  { value: '', label: 'All time', hours: 0 },
  { value: '1h', label: 'Last hour', hours: 1 },
  { value: '24h', label: 'Last 24 hours', hours: 24 },
  { value: '7d', label: 'Last 7 days', hours: 168 },
  { value: '30d', label: 'Last 30 days', hours: 720 },
]

export function LogsTab() {
  const role = useAuthStore((s) => s.role)
  const isAdmin = role === 'admin'

  const [severity, setSeverity] = usePersistedState('marketSim.logs.severity', '')
  const [eventType, setEventType] = usePersistedState('marketSim.logs.eventType', '')
  const [userIdFilter, setUserIdFilter] = usePersistedState('marketSim.logs.userId', '')
  const [offset, setOffset] = usePersistedState('marketSim.logs.offset', 0)
  const [pageSizeRaw, setPageSize] = usePersistedState<number>('marketSim.logs.pageSize', DEFAULT_PAGE_SIZE)
  const PAGE_SIZE = PAGE_SIZES.includes(Number(pageSizeRaw)) ? Number(pageSizeRaw) : DEFAULT_PAGE_SIZE
  const [range, setRange] = usePersistedState('marketSim.logs.range', '')
  const [text, setText] = useState('')
  const [q, setQ] = useState('')   // the search the query uses: follows the box 300 ms after typing stops
  useEffect(() => { const t = setTimeout(() => setQ(text.trim()), 300); return () => clearTimeout(t) }, [text])
  const [exporting, setExporting] = useState(false)

  // the filters both the list and the CSV export use
  const filters = new URLSearchParams()
  if (severity) filters.set('severity', severity)
  if (isAdmin && eventType) filters.set('event_type', eventType)
  if (isAdmin && userIdFilter) filters.set('user_id', userIdFilter)
  if (q) filters.set('q', q)
  const rangeH = RANGES.find((r) => r.value === range)?.hours
  // rounded to the minute so the 2-second poll does not make a new query key each time
  const since = rangeH ? new Date(Math.floor((Date.now() - rangeH * 3600_000) / 60_000) * 60_000).toISOString() : ''
  if (since) filters.set('since', since)
  const params = new URLSearchParams(filters)
  params.set('limit', String(PAGE_SIZE)); params.set('offset', String(offset))

  const exportCsv = async () => {
    setExporting(true)
    try {
      const { rows } = await apiDownload(`/api/logs/export?${filters}`, 'audit-log.csv')
      toast.success(rows == null ? 'Exported' : `Exported ${rows.toLocaleString()} event${rows === 1 ? '' : 's'}${rows >= 20000 ? ' (the newest 20,000; narrow the filters for older ones)' : ''}`)
    } catch (e) {
      toast.error(`Export failed: ${(e as Error).message}`)
    } finally { setExporting(false) }
  }

  // Logs are live: the newest page refreshes every 2 s while this tab is on screen. Older pages stay still so they can be read.
  const pollLogs = useTabPoll(2000)
  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ['logs', severity, isAdmin ? eventType : '', isAdmin ? userIdFilter : '', q, since, offset, PAGE_SIZE],
    queryFn: () => apiFetch<LogsResponse>(`/api/logs?${params}`),
    refetchInterval: offset === 0 ? pollLogs : false,
    refetchIntervalInBackground: false,
  })

  // Any filter change resets to the first page, matching refreshLogs(true).
  useEffect(() => {
    setOffset(0)
  }, [severity, eventType, userIdFilter, PAGE_SIZE, q, range])

  const entries = data?.entries || []
  const eventTypeOptions = data?.visible_event_types || []
  const start = offset + 1
  const end = offset + entries.length

  const pager = (
    <div className="flex items-center justify-center gap-3">
      <Button variant="aqua" size="sm" disabled={offset === 0} onClick={() => setOffset((o) => Math.max(0, o - PAGE_SIZE))}>
        <ChevronLeft className="h-3.5 w-3.5" /> Newer
      </Button>
      <span className="min-w-[90px] text-center text-sm font-semibold tabular-nums text-gray-600">{entries.length > 0 ? `${start}–${end}` : '—'}</span>
      <Button variant="vivid" size="sm" disabled={entries.length < PAGE_SIZE} onClick={() => setOffset((o) => o + PAGE_SIZE)}>
        Older <ChevronRight className="h-3.5 w-3.5" />
      </Button>
    </div>
  )
  return (
    <div className="space-y-4">
      <Card noFold className="border-t-4 border-t-slate-400">
        <CardHeader className="border-none pb-0">
          <SectionPill icon={FileClock} color="indigo" className="mb-0">
            Session &amp; Audit Events
          </SectionPill>
        </CardHeader>
      <CardContent>
        <div className="mb-4 flex flex-wrap items-center gap-2">
          <Combobox
            className="w-[170px]"
            value={severity}
            onChange={setSeverity}
            options={[{ value: '', label: 'All severities' }, { value: 'info', label: 'Info' }, { value: 'warning', label: 'Warning' }, { value: 'error', label: 'Error' }]}
          />
          {isAdmin && (
            <>
              <Combobox
                className="w-[210px]"
                searchable
                value={eventType}
                onChange={setEventType}
                options={[{ value: '', label: 'All event types' }, ...eventTypeOptions.map((t) => ({ value: t, label: EVENT_TYPE_LABELS[t] || t }))]}
              />
              <Input
                type="number"
                placeholder="Filter by user ID"
                className="w-[160px]"
                value={userIdFilter}
                onChange={(e) => setUserIdFilter(e.target.value)}
              />
            </>
          )}
          <div className="relative">
            <Search className="pointer-events-none absolute start-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-gray-400" aria-hidden />
            <Input type="search" aria-label="Search logs" placeholder={isAdmin ? 'Search user, event or detail' : 'Search event or detail'} className="w-[230px] ps-8"
              value={text} onChange={(e) => setText(e.target.value)} maxLength={200} />
          </div>
          <Combobox className="w-[150px]" value={range} onChange={setRange} options={RANGES.map((r) => ({ value: r.value, label: r.label }))} />
          <Button variant="info" size="sm" onClick={() => refetch()}>
            <RefreshCw className={isFetching ? 'h-3.5 w-3.5 animate-spin' : 'h-3.5 w-3.5'} /> Refresh
          </Button>
          <Button variant="outline" size="sm" onClick={exportCsv} disabled={exporting} title="Download every event matching these filters (up to 20,000) as a CSV file">
            <Download className={exporting ? 'h-3.5 w-3.5 animate-bounce' : 'h-3.5 w-3.5'} /> {exporting ? 'Exporting…' : 'Export CSV'}
          </Button>
          <label className="flex items-center gap-2 text-sm text-gray-500">
            Show last
            <Combobox className="w-[88px]" value={String(PAGE_SIZE)} onChange={(v) => setPageSize(Number(v))} options={PAGE_SIZES.map((n) => ({ value: String(n), label: String(n) }))} />
          </label>
          <span className="ms-auto inline-flex items-center gap-1.5 text-xs font-bold text-emerald-600"><span className="h-2 w-2 animate-pulse rounded-full bg-emerald-500" aria-hidden />{offset === 0 ? 'Live' : 'Paused on an older page'}</span>
        </div>

        <div className="mb-3">{pager}</div>
        <div className="min-h-[420px] overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="bg-fill-primary text-start text-xs uppercase tracking-wider text-white">
                <th className="rounded-ts-xl p-3 font-bold">Time</th>
                {isAdmin && <th className="p-3 font-bold">User</th>}
                <th className="p-3 font-bold">Event</th>
                <th className="p-3 font-bold">Severity</th>
                <th className="p-3 font-bold">Detail</th>
                {isAdmin && <th className="rounded-te-xl p-3 font-bold">IP</th>}
              </tr>
            </thead>
            <tbody>
              {error && (
                <tr>
                  <td colSpan={isAdmin ? 6 : 4} className="py-8 text-center text-danger">
                    Failed to load logs: {(error as Error).message}
                  </td>
                </tr>
              )}
              {!error && entries.length === 0 && (
                <tr>
                  <td colSpan={isAdmin ? 6 : 4} className="py-8 text-center text-gray-400">
                    {isFetching ? 'Loading…' : q || range || severity || eventType || userIdFilter ? 'No events match these filters' : 'No log entries'}
                  </td>
                </tr>
              )}
              {!error &&
                entries.map((e: LogEntry, i: number) => {
                  const rail = e.severity === 'error' ? 'border-s-rose-500 bg-rose-50/60 hover:bg-rose-50' : e.severity === 'warning' ? 'border-s-amber-400 bg-amber-50/60 hover:bg-amber-50' : 'border-s-sky-400 bg-surface hover:bg-sky-50/60'
                  const chip = e.severity === 'error' ? 'bg-rose-500 text-white' : e.severity === 'warning' ? 'bg-amber-400 text-amber-950' : 'bg-sky-100 text-sky-700'
                  return (
                    <tr key={i} {...ctxMenu(() => [
                      { label: 'Copy this line', icon: Copy, onSelect: () => void copyWithToast(`${new Date(e.created_at).toISOString()} ${e.severity} ${e.event_type} ${e.username ?? ''} ${e.detail ?? ''}`.trim(), 'Line copied') },
                      e.detail ? { label: 'Copy detail', icon: Copy, onSelect: () => void copyWithToast(String(e.detail), 'Detail copied') } : null,
                    ])} className={`border-b border-s-4 border-b-slate-100 transition-colors last:border-b-0 ${rail}`}>
                      <td className="whitespace-nowrap p-3 font-mono text-xs text-slate-600">{fmtDateTime(e.created_at, true)}</td>
                      {isAdmin && (
                        <td className="p-3">
                          <span className="font-semibold text-slate-800">{e.username || '(system)'}</span>{' '}
                          {e.user_id ? <span className="rounded-md bg-violet-100 px-1.5 py-0.5 text-[11px] font-bold text-violet-700">#{e.user_id}</span> : ''}
                        </td>
                      )}
                      <td className="p-3 font-semibold text-slate-800">{EVENT_TYPE_LABELS[e.event_type] || e.event_type}</td>
                      <td className="p-3">
                        <span className={`rounded-full px-2.5 py-0.5 text-[11px] font-extrabold uppercase ${chip}`}>{e.severity}</span>
                      </td>
                      <td className="p-3 text-slate-600">{e.detail || ''}</td>
                      {isAdmin && <td className="p-3 font-mono text-xs text-slate-500">{e.ip_address || ''}</td>}
                    </tr>
                  )
                })}
            </tbody>
          </table>
        </div>

        <div className="mt-4">{pager}</div>
      </CardContent>
    </Card>
    </div>
  )
}
