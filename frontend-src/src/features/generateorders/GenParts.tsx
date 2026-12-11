import { useTabsStore } from '@/store/tabs'
import { Share2 } from 'lucide-react'
import { shareToTeam } from '@/lib/teamShare'
import { useScenarioCtx } from '@/features/scenarios/scenarioCtx'
import { linesToOrders } from '@/features/scenarios/shared'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { m } from 'motion/react'
import { toast } from 'sonner'
import {
  Download,
  FileOutput,
  BadgeDollarSign,
  ArrowUpDown,
  Wallet,
  TextCursorInput,
  GitCompareArrows,
  WandSparkles,
} from 'lucide-react'
import { apiFetch } from '@/lib/api'
import { BASE_URL } from '@/lib/config'
import { useAuthStore } from '@/store/auth'
import { idbGet, idbSet } from '@/lib/idb'
import { Card, CardContent, CardHeader, SectionPill } from '@/components/ui/card'
import { Button } from '@/components/ui/button'
import { DatePicker, TimePicker, DateTimePicker, Combobox } from '@/components/ui/pickers'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Checkbox } from '@/components/ui/checkbox'
import { FieldLabel, Tooltip } from '@/components/ui/tooltip'
import { RangeSlider } from '@/components/ui/range-slider'
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog'
import type {
  GenDistributionsResponse,
  GenerateOrdersSpec,
  GenInstrument,
  GenInstrumentPoolResponse,
  GenOrderSide,
  GenPosition,
  GenPositionsQueryResponse,
  GenValueSpec,
  InstrumentSearchResponse,
} from '@/types/api'
import { DECIMAL_OPTIONS, FALLBACK_DISTRIBUTIONS, genFieldTooltip, defaultDistParams, freshFieldState, buildValueSpec, applyColumnFilters, type FieldValueState } from './genHelpers'

export function ReadOnlyField({ label, value, placeholder, title }: { label: string; value: string; placeholder?: string; title?: string }) {
  return (
    <FieldBox tone="readonly">
      <FieldLabel tooltip={genFieldTooltip(label, title)}>{label}</FieldLabel>
      <Input value={value} placeholder={placeholder} disabled readOnly className="border-dashed bg-slate-100/80 text-gray-500" />
    </FieldBox>
  )
}

export const FIELDBOX_TONES = {
  enum: 'border-amber-300 bg-gradient-to-br from-amber-50 to-surface hover:border-amber-400',
  value: 'border-sky-300 bg-gradient-to-br from-sky-50 to-surface hover:border-sky-400',
  emerald: 'border-emerald-300 bg-gradient-to-br from-emerald-50 to-surface hover:border-emerald-400',
  rose: 'border-rose-300 bg-gradient-to-br from-rose-50 to-surface hover:border-rose-400',
  readonly: 'border-slate-200 bg-gradient-to-br from-slate-50 to-surface',
} as const

export function FieldBox({
  children,
  className,
  wide,
  enum: isEnum,
  tone,
  title,
}: {
  children: React.ReactNode
  className?: string
  wide?: boolean
  enum?: boolean
  tone?: keyof typeof FIELDBOX_TONES
  title?: string
}) {
  const resolvedTone = tone ?? (isEnum ? 'enum' : 'value')
  const box = (
    <div
      className={`rounded-xl border-2 p-3 shadow-sm transition-all duration-200 hover:shadow-card ${FIELDBOX_TONES[resolvedTone]} ${wide ? 'sm:col-span-2' : ''} ${className || ''}`}
    >
      {children}
    </div>
  )
  return title ? <Tooltip content={title}>{box}</Tooltip> : box
}

export function EnumSelect({
  id,
  label,
  meta,
  state,
  title,
  onSelect,
  onCustom,
}: {
  id: string
  label: string
  meta: { maxLen: number; options: { value: string; label: string }[] }
  state: { select: string; custom: string } | undefined
  title?: string
  onSelect: (v: string) => void
  onCustom: (v: string) => void
}) {
  const sel = state?.select ?? ''
  const custom = state?.custom ?? ''
  const content = (
    <div>
      <FieldLabel tooltip={genFieldTooltip(id.startsWith('AdonCompOmAplKL_') ? id : label, title)}>{label}</FieldLabel>
      <Combobox
        accent="amber"
        value={sel}
        onChange={onSelect}
        options={[...meta.options.map((o) => ({ value: o.value, label: o.label })), { value: '__custom__', label: 'Custom…' }]}
      />
      {sel === '__custom__' && (
        <Input className="mt-1" maxLength={meta.maxLen} value={custom} onChange={(e) => onCustom(e.target.value)} />
      )}
    </div>
  )
  return content
}

export const ACCENTS = {
  emerald: 'border-emerald-200 bg-gradient-to-b from-emerald-50 to-surface',
  sky: 'border-sky-200 bg-gradient-to-b from-sky-50 to-surface',
  rose: 'border-rose-200 bg-gradient-to-b from-rose-50 to-surface',
} as const

export function ValueFieldEditor({
  accent = 'sky',
  label,
  state,
  onChange,
  distributions,
  decimals,
  onDecimalsChange,
  qtick,
  onQtickChange,
}: {
  accent?: keyof typeof ACCENTS
  label: string
  state: FieldValueState
  onChange: (next: FieldValueState) => void
  distributions: Record<string, { params: string[]; tooltip: string[] }>
  decimals?: string
  onDecimalsChange?: (v: string) => void
  qtick?: string
  onQtickChange?: (v: string) => void
}) {
  const info = distributions[state.distribution] || FALLBACK_DISTRIBUTIONS.uniform
  const loNum = parseFloat(state.lo) || 0
  const hiNum = parseFloat(state.hi) || loNum + 100
  // Track bounds: the instrument's limits. Older saved snapshots have none -> fall back to the
  // current range, widened to include the selection so the thumbs are always on the track.
  const boundMin = Math.min(state.min !== undefined && state.min !== '' ? parseFloat(state.min) : loNum, loNum)
  const boundMax = Math.max(state.max !== undefined && state.max !== '' ? parseFloat(state.max) : hiNum, hiNum, boundMin + 1)
  const step = decimals !== undefined ? (decimals === '' ? 0.01 : 1 / Math.pow(10, Math.min(parseInt(decimals, 10) || 0, 6))) : 1

  const handleDistributionChange = (dist: string) => {
    const defaults = defaultDistParams(dist, loNum, hiNum)
    onChange({ ...state, distribution: dist, params: defaults.map((v) => String(Math.round(v * 10000) / 10000)) })
  }

  return (
    <div className={`rounded-xl border-2 p-3.5 shadow-sm transition-all duration-200 hover:shadow-card ${ACCENTS[accent]}`}>
      <Label>{label}</Label>
      {decimals !== undefined && onDecimalsChange && (
        <div className="mb-2 mt-1 flex gap-2">
          <div className="flex-1">
            <Label className="text-[11px] text-gray-500">IFt — decimal places</Label>
            <Combobox size="sm" accent="sky" value={String(decimals)} onChange={(v) => onDecimalsChange(v)} options={DECIMAL_OPTIONS.map((o) => ({ value: String(o.value), label: o.label }))} />
          </div>
          <div className="flex-1">
            <Label className="text-[11px] text-gray-500">QTick — tick size</Label>
            <Combobox size="sm" accent="sky" value={String(qtick)} onChange={(v) => onQtickChange?.(v)} options={['1', '5', '10', '50', '100'].map((v) => ({ value: v, label: v }))} />
          </div>
        </div>
      )}

      {decimals === undefined && (
        // Same height as the IFt / QTick row of the price boxes, so the slider and the from/to fields line up across the three boxes.
        <div data-qty-spacer className="mb-2 mt-1 flex h-[3.75rem] items-center gap-2 rounded-lg border border-dashed border-current/25 bg-current/5 px-3 text-[11px] font-semibold opacity-75">
          <span aria-hidden>#</span> Whole units: no decimals and no tick size
        </div>
      )}
      <RangeSlider
        min={boundMin}
        max={boundMax}
        step={step}
        lo={loNum}
        hi={hiNum}
        onChange={(lo, hi) => onChange({ ...state, lo: String(lo), hi: String(hi) })}
      />
      <div className="flex items-center gap-2">
        <Input type="number" className="flex-1" value={state.lo} onChange={(e) => onChange({ ...state, lo: e.target.value })} />
        <span className="text-xs text-gray-400">to</span>
        <Input type="number" className="flex-1" value={state.hi} onChange={(e) => onChange({ ...state, hi: e.target.value })} />
      </div>

      <div className="my-3 h-px bg-gradient-to-r from-transparent via-border to-transparent" />

      <label className="flex items-center gap-2 text-xs font-semibold">
        <Checkbox checked={state.manual} onCheckedChange={(v) => onChange({ ...state, manual: Boolean(v) })} />
        Fixed value instead of distribution
      </label>

      {state.manual ? (
        <Input
          type="number"
          className="mt-2"
          placeholder="Fixed value"
          value={state.manualValue}
          onChange={(e) => onChange({ ...state, manualValue: e.target.value })}
        />
      ) : (
        <>
          <Combobox
            size="sm"
            accent="emerald"
            className="mt-2"
            value={state.distribution}
            onChange={handleDistributionChange}
            options={['uniform', 'normal', 'exponential', 'poisson', 'binomial', 'lognormal'].map((d) => ({ value: d, label: d[0].toUpperCase() + d.slice(1) }))}
          />
          <div className="mt-2 flex flex-wrap gap-2">
            {info.params.map((p, i) => (
              <div key={p} className="w-24" title={info.tooltip[i] || ''}>
                <Label className="text-[11px] text-gray-500">{p}</Label>
                <Input
                  type="number"
                  value={state.params[i] ?? ''}
                  onChange={(e) => {
                    const next = [...state.params]
                    next[i] = e.target.value
                    onChange({ ...state, params: next })
                  }}
                />
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  )
}

export interface TableColumn {
  key: string
  label: string
}

export function FilterableTable<T extends object>({
  columns,
  rows,
  totalLoaded,
  filters,
  onFilterChange,
  rowKey,
  onRowClick,
  emptyText,
}: {
  columns: TableColumn[]
  rows: T[]
  totalLoaded: number
  filters: Record<string, string>
  onFilterChange: (key: string, value: string) => void
  rowKey: (row: T, index: number) => string
  onRowClick?: (row: T) => void
  emptyText: string
}) {
  const [shown, setShown] = useState(200)
  useEffect(() => setShown(200), [filters, totalLoaded])

  if (totalLoaded === 0) {
    return <p className="mt-2 text-xs text-gray-400">{emptyText}</p>
  }

  return (
    <div className="mt-2 max-h-72 overflow-auto rounded-lg border border-border">
      <table className="w-full text-xs">
        <thead className="sticky top-0 z-10 bg-gradient-to-r from-violet-100 to-indigo-100">
          <tr>
            {columns.map((c) => (
              <th key={c.key} className="p-2 text-center font-bold text-indigo-900">
                {c.label}
              </th>
            ))}
          </tr>
          <tr className="sticky top-[29px] z-10 bg-violet-50/70">
            {columns.map((c) => (
              <td key={c.key} className="border-b-2 border-indigo-200 p-1">
                <input
                  className="w-full rounded border border-input px-1.5 py-1 text-[11px]"
                  placeholder="Filter…"
                  maxLength={24}
                  value={filters[c.key] || ''}
                  onChange={(e) => onFilterChange(c.key, e.target.value)}
                />
              </td>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, shown).map((row, i) => (
            <tr
              key={rowKey(row, i)}
              className={`border-b border-border last:border-0 ${onRowClick ? 'cursor-pointer hover:bg-violet-50' : ''}`}
              onClick={() => onRowClick?.(row)}
            >
              {columns.map((c) => (
                <td key={c.key} className="p-1.5 text-center">
                  {String((row as Record<string, unknown>)[c.key] ?? '')}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > shown ? (
        <button className="w-full border-t border-border bg-muted py-1.5 text-[11px] font-semibold text-gray-500 hover:bg-muted/70" onClick={() => setShown((s) => s + 200)}>
          Load {Math.min(200, rows.length - shown)} more ({shown} of {rows.length} filtered shown)
        </button>
      ) : (
        <p className="p-1.5 text-center text-[11px] text-gray-400">
          Showing all {rows.length} filtered row(s){rows.length !== totalLoaded ? ` (of ${totalLoaded} loaded)` : ''}.
        </p>
      )}
    </div>
  )
}

