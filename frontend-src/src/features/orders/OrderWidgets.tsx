import { useEffect, useState } from 'react'
import { ChevronDown, ChevronUp, ClipboardList, Send, Trash2 } from 'lucide-react'
import { Card, CardContent, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { DialogFooter } from '@/components/ui/dialog'
import { FieldGrid, finaliseValues } from './OrderParts'
import type { MessageFieldDef } from '@/types/api'
import type { LogEntry } from '@/store/oplog'

// Presentational pieces split out of OrdersTab.tsx (2,200 lines): they hold no
// Orders state of their own beyond local UI toggles.

export const LOG_COLORS: Record<LogEntry['type'], string> = {
  success: 'text-emerald-400',
  error: 'text-rose-400',
  warning: 'text-amber-400',
  info: 'text-slate-300',
  executed: 'text-cyan-400',
}

export type StatKind = 'sent' | 'accepted' | 'rejected' | 'executed' | 'pending'
const TILE: Record<StatKind, { text: string; box: string }> = {
  sent: { text: 'text-st-sent', box: 'border-st-sent/30 bg-st-sent/5' },
  accepted: { text: 'text-st-accepted', box: 'border-st-accepted/30 bg-st-accepted/5' },
  rejected: { text: 'text-st-rejected', box: 'border-st-rejected/30 bg-st-rejected/5' },
  executed: { text: 'text-st-executed', box: 'border-st-executed/30 bg-st-executed/5' },
  pending: { text: 'text-st-pending', box: 'border-st-pending/30 bg-st-pending/5' },
}

// Same five colours as the history rows, the Distribution pie, the flow
// chart and the Operation Log (one semantic palette; see lib/palette.ts).
export function StatTile({ label, value, kind }: { label: string; value: number; kind: StatKind }) {
  const t = TILE[kind]
  return (
    <div className={`rounded-2xl border-2 p-4 text-center ${t.box}`}>
      <div className={`mono-num text-2xl font-extrabold ${t.text}`}>{value.toLocaleString()}</div>
      <div className="mt-1 text-[11px] font-bold uppercase tracking-wide text-gray-600">{label}</div>
    </div>
  )
}

export function OperationLogPanel({
  log,
  listRef,
  autoScrollRef,
  onClear,
}: {
  log: LogEntry[]
  listRef: React.RefObject<HTMLDivElement>
  autoScrollRef: React.MutableRefObject<boolean>
  onClear: () => void
}) {
  const [collapsed, setCollapsed] = useState(false)
  return (
    <Card className="border-t-4 border-t-slate-400">
      <CardContent className="pt-5">
        <div className="mb-3 flex items-center justify-between">
          <button className="flex items-center gap-2" onClick={() => setCollapsed((c) => !c)}>
            <SectionPill icon={ClipboardList} color="indigo" className="mb-0">
              Operation Log ({log.length})
            </SectionPill>
            {collapsed ? <ChevronDown className="h-4 w-4 text-gray-400" /> : <ChevronUp className="h-4 w-4 text-gray-400" />}
          </button>
          <Button size="sm" variant="ghost" onClick={onClear}>
            <Trash2 className="h-3.5 w-3.5" /> Clear Log
          </Button>
        </div>
        {!collapsed && (
          <div
            ref={listRef}
            onScroll={(e) => {
              // Follow new entries only while the user is near the bottom (legacy wasNearBottom).
              const el = e.currentTarget
              autoScrollRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40
            }}
            className="scheme-light max-h-64 overflow-y-auto rounded-lg bg-slate-950 p-3 font-mono text-[11.5px] leading-relaxed"
          >
            {log.length === 0 ? (
              <p className="text-slate-400">No operations logged yet.</p>
            ) : (
              log.map((entry, i) => (
                <div key={i} className="flex gap-2">
                  <span className="shrink-0 text-slate-400">{entry.ts}</span>
                  <span className={LOG_COLORS[entry.type]}>{entry.message}</span>
                </div>
              ))
            )}
          </div>
        )}
      </CardContent>
    </Card>
  )
}


export function ParsedOrderEditor({
  structure,
  fields,
  onSend,
  onCancel,
}: {
  structure: MessageFieldDef[]
  fields: Record<string, string>
  onSend: (fields: Record<string, string>) => void
  onCancel: () => void
}) {
  const [values, setValues] = useState(fields)
  useEffect(() => setValues(fields), [fields])
  return (
    <div className="mt-4 rounded-lg border-2 border-dashed border-border p-3">
      <div className="mb-2 flex items-center justify-between rounded-md border-s-4 border-s-sky-500 bg-info-light px-3 py-2">
        <span className="text-xs font-semibold text-gray-800">Parsed &amp; Editable Fields</span>
        <span className="text-[11px] text-gray-600">Click any field to edit</span>
      </div>
      <FieldGrid fields={structure} values={values} onChange={(k, v) => setValues((p) => ({ ...p, [k]: v }))} />
      {(values.YPLimSaiOM ?? '').trim() === 'S' && !(values.PDchOmStop_QMt ?? '').trim().replace(/^0+$/, '') && (
        <p role="status" className="mt-3 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-900">
          Order type S (stop): fill in the stop trigger price. <b>PDchOmStop › IFt</b> = number of decimals (e.g. 2), <b>QMt</b> = the amount without the decimal point (IFt 2 + QMt 12345 = 123.45).
        </p>
      )}
      <div className="mt-3 flex gap-2">
        <Button variant="success" onClick={() => onSend(finaliseValues(structure, values))}>
          <Send className="h-3.5 w-3.5" /> Send Edited Order
        </Button>
        <Button variant="outline" onClick={onCancel}>
          Discard
        </Button>
      </div>
    </div>
  )
}


export function ActionFieldsForm({
  structure,
  fields,
  locked,
  subtitle,
  onSend,
  sending,
  sendLabel,
}: {
  structure: MessageFieldDef[]
  fields: Record<string, string>
  locked: Set<string>
  subtitle: string
  onSend: (fields: Record<string, string>) => void
  sending: boolean
  sendLabel: string
}) {
  const [values, setValues] = useState(fields)
  useEffect(() => setValues(fields), [fields])
  return (
    <div>
      <p className="mb-3 text-xs text-gray-500">{subtitle}</p>
      <FieldGrid fields={structure} values={values} onChange={(k, v) => setValues((p) => ({ ...p, [k]: v }))} locked={locked} />
      <DialogFooter>
        <Button onClick={() => onSend(finaliseValues(structure, values))} disabled={sending}>
          <Send className="h-3.5 w-3.5" /> {sending ? 'Sending…' : sendLabel}
        </Button>
      </DialogFooter>
    </div>
  )
}
