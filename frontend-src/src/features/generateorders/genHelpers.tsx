import { useTabsStore } from '@/store/tabs'
import type { GenPositionRow } from '@/types/api'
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

export const IDB_INSTRUMENTS_KEY = 'genInstrumentPool_v1'
export const IDB_POSITIONS_KEY = 'genPositionsPool_v1'
export const SS_STATE_KEY = 'marketSimGenOrdersState_v1'

/** The character that goes on the wire for a combobox entry key ('S#limit' -> 'S'). */
export const enumWire = (key: string) => key.split('#')[0]

export const GEN_ENUM_FIELDS: Record<string, { maxLen: number; defaultValue: string; options: { value: string; label: string }[] }> = {
  YOM: {
    maxLen: 1,
    defaultValue: ' ',
    options: [
      { value: ' ', label: '(blank)' },
      { value: 'A', label: 'A — Other orders' },
      { value: 'M', label: 'M — Manual Buying-in order' },
      { value: 'U', label: 'U — Automatic Buying-in order' },
    ],
  },
  YPLimSaiOM: {
    maxLen: 1,
    defaultValue: 'L',
    options: [
      { value: 'L', label: 'L — Limit order' },
      { value: 'O', label: 'O — Market on Opening order' },
      { value: 'K', label: 'K — Market Order' },
      { value: 'M', label: 'M — Market to Limit order' },
      // Stop Loss and Stop Limit are both sent as 'S' on the wire. They are two entries so the user can see which kind they mean;
      // the entry key of Stop Limit is 'S#limit' and enumWire() strips the suffix before anything is sent.
      { value: 'S', label: 'S — Stop Loss order' },
      { value: 'S#limit', label: 'S — Stop Limit order' },
    ],
  },
  YValiOmNSC: {
    maxLen: 1,
    defaultValue: 'J',
    options: [
      { value: 'J', label: 'J — Day' },
      { value: 'D', label: 'D — Good Till Date' },
      { value: 'F', label: 'F — Good Till Cancelled' },
      { value: 'E', label: 'E — Fill And Kill' },
      { value: 'S', label: 'S — Session' },
      { value: 'R', label: 'R — Sliding Validity' },
    ],
  },
  AdonCompOmAplKL_YCpteOM: {
    maxLen: 1,
    defaultValue: '1',
    options: [
      { value: '1', label: '1 — Client' },
      { value: '2', label: '2 — House' },
      // Labels as printed in the SLE and RLC specifications (the wire values are unchanged).
      { value: '4', label: '4 — Group (client)' },
      { value: '5', label: '5 — Others' },
      { value: '6', label: '6 — Market Maker' },
      { value: '7', label: '7 — Related party (not used by TSE)' },
    ],
  },
  AdonCompOmAplKL_CBIC_CVilMbr: {
    maxLen: 2,
    defaultValue: '98',
    options: [
      { value: '98', label: '98 — Tehran' },
      { value: '96', label: '96 — Other' },
    ],
  },
  ICfmOM: {
    maxLen: 1,
    defaultValue: '0',
    options: [
      { value: '0', label: '0 — Not confirmed (checked by the trading engine)' },
      { value: '1', label: '1 — Confirmed (no check by the trading engine)' },
    ],
  },
  CSec: { maxLen: 3, defaultValue: '001', options: [{ value: '001', label: '001 (default)' }] },
  CPyMbr: { maxLen: 2, defaultValue: 'IR', options: [{ value: 'IR', label: 'IR — Iran' }] },
  IOMTrtPov: {
    maxLen: 1,
    defaultValue: '0',
    options: [
      { value: '0', label: '0 — No broker restriction regarding the phase (the only value in the SLE v1.6 glossary)' },
      { value: '1', label: '1 — not in the specification: only if your hub accepts it (open question 3)' },
    ],
  },
  YCpteOM_cross: {
    maxLen: 1,
    defaultValue: '1',
    options: [
      { value: '1', label: '1 — Client' },
      { value: '2', label: '2 — House' },
      // Labels as printed in the SLE and RLC specifications (the wire values are unchanged).
      { value: '4', label: '4 — Group (client)' },
      { value: '5', label: '5 — Others' },
      { value: '6', label: '6 — Market Maker' },
      { value: '7', label: '7 — Related party (not used by TSE)' },
    ],
  },
}

export const ISENSOM_MAP: Record<GenOrderSide, string> = {
  buy: 'A (Buy)',
  sell: 'V (Sell)',
  cross: '2 (Cross)',
  mixed: 'A or V (random ~50/50)',
}

export const GEN_FIELD_DESC: Record<string, string> = {
  LRfIntAdfMsg: 'Internal subscriber reference',
  CFon: 'Function code (0001/0002)',
  NSeqOM: 'Host Order Number',
  ISensOM: 'Order side (A/V/2)',
  IFt: 'Decimal point locator',
  QMt: 'Amount',
  AdonCompOmAplKL: 'Clearing data',
  CBIC: 'BIC code',
  DSaiOM: 'Order entry date',
  CValISIN: 'Instrument ID',
  QTitTotOM: 'Order total quantity',
  YPLimSaiOM: 'Order type (L/O/K/S/M)',
  PLimSaiOM: 'Price',
  YValiOmNSC: 'Validity type (J/D/F/E/S/R)',
  DValiOM: 'Validity date',
  QTitMinOM: 'Minimum quantity',
  QTitDvlOM: 'Disclosed quantity',
  YOM: 'Order technical origin',
  ICfmOM: 'Confirmation flag (0/1)',
  IOMTrtPov: 'Pre-opening flag',
  PDchOmStop: 'Stop trigger price',
  QRestModAtd: 'Expected remaining quantity',
  CIdNgSai: 'Trader ID',
  CIdAdfEmet: 'Submitting ADF ID',
  YCpteOM: 'Order origin',
  NCptePosIptOm: 'Client account number',
  CIdOmNg: 'Trader Order Number',
  DHSaiOmAdf: 'Order Entry Date and Time',
  CBq: 'Bank code',
  CPyMbr: 'Country code',
  CVilMbr: 'Town code',
  CSec: 'Branch code',
  LSaiOM: 'Free text',
  CIdMbrDestGupOm: 'Give-up Broker ID',
}

// Tooltip text for ANY generator field, buy-leg or cross-leg, derived from its label/id:
// "CBq_cross (4) — derived" -> CBq, "AdonCompOmAplKL_CBIC_CVilMbr" -> CVilMbr, ...
// Cross-leg fields reuse the buy-leg description plus a note that they are the sell-side leg.
export function genFieldTooltip(labelOrId: string, explicit?: string): string | undefined {
  const isCross = /_cross\b/.test(labelOrId)
  const bare = labelOrId.split(' ')[0].replace(/_cross$/, '').split('_').pop() || ''
  const base = explicit ?? GEN_FIELD_DESC[bare]
  if (!base) return undefined
  return isCross && !/sell/i.test(base) ? `${base} — sell-side leg of the cross order` : base
}

export const DECIMAL_OPTIONS = [
  { value: '', label: '(blank)' },
  ...Array.from({ length: 10 }, (_, d) => ({ value: String(d), label: String(d) })),
  ...['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J'].map((letter, i) => ({ value: String(10 + i), label: letter })),
]

export function defaultDistParams(dist: string, lo: number, hi: number): number[] {
  const loN = Number.isFinite(lo) ? lo : 0
  const hiN = Number.isFinite(hi) && hi > loN ? hi : loN + 100
  const mid = (loN + hiN) / 2
  const spread = Math.max(hiN - loN, 1)
  switch (dist) {
    case 'uniform':
      return [loN, hiN]
    case 'normal':
      return [mid, spread / 6]
    case 'exponential':
      return [spread / 3, loN]
    case 'poisson':
      return [Math.max(1, Math.round(mid)), loN]
    case 'binomial':
      return [Math.max(1, Math.round(spread)), 0.5]
    case 'lognormal':
      return [Math.log(Math.max(1, mid)), 0.5]
    default:
      return [loN, hiN]
  }
}

export const FALLBACK_DISTRIBUTIONS: Record<string, { params: string[]; tooltip: string[] }> = {
  uniform: { params: ['min', 'max'], tooltip: ['Lower bound', 'Upper bound'] },
  normal: { params: ['mean', 'std_dev'], tooltip: ['Center', 'Spread'] },
  exponential: { params: ['scale', 'offset'], tooltip: ['Avg spread', 'Minimum value'] },
  poisson: { params: ['lambda', 'offset'], tooltip: ['Expected average', 'Minimum'] },
  binomial: { params: ['n_trials', 'prob'], tooltip: ['Trials', 'Success prob (0-1)'] },
  lognormal: { params: ['mean', 'sigma'], tooltip: ['Log-space mean', 'Log-space std'] },
}

export interface FieldValueState {
  manual: boolean
  manualValue: string
  distribution: string
  params: string[]
  /** Selected sub-range (what the generator actually uses). */
  lo: string
  hi: string
  /**
   * The slider TRACK's extent -- the instrument's min/max price, or 0..max quantity. Kept apart
   * from lo/hi on purpose: the slider used to derive its own track from lo/hi, so the thumbs
   * always sat on the ends and dragging one redefined the track under your pointer
   * (end-to-left drags did nothing; selecting an instrument after dragging produced garbage
   * bounds). Optional so snapshots saved before this field existed still load.
   */
  min?: string
  max?: string
}

export function freshFieldState(lo: number, hi: number, dist = 'uniform'): FieldValueState {
  const defaults = defaultDistParams(dist, lo, hi)
  return {
    manual: false,
    manualValue: '',
    distribution: dist,
    params: defaults.map((v) => String(Math.round(v * 10000) / 10000)),
    lo: String(lo),
    hi: String(hi),
    min: String(lo),
    max: String(hi),
  }
}

export function buildValueSpec(state: FieldValueState, distributions: Record<string, { params: string[] }>): GenValueSpec {
  if (state.manual) {
    const v = parseFloat(state.manualValue)
    return { mode: 'manual', value: isNaN(v) ? 0 : v }
  }
  const info = distributions[state.distribution] || { params: ['p1', 'p2'] }
  const lo = parseFloat(state.lo)
  const hi = parseFloat(state.hi)
  const defaults = defaultDistParams(state.distribution, lo, hi)
  const params = info.params.map((_, i) => {
    const v = parseFloat(state.params[i])
    return isNaN(v) ? (defaults[i] ?? 0) : v
  })
  const spec: GenValueSpec = { mode: 'distribution', distribution: state.distribution, params }
  if (!isNaN(lo)) spec.min_clamp = lo
  if (!isNaN(hi)) spec.max_clamp = hi
  return spec
}

/** Compact rows <-> objects. The server sends (and the browser caches) rows without repeated key names: half the JSON, much cheaper to
 *  parse and to structured-clone into IndexedDB when a pool has hundreds of thousands of positions. */
export function rowsToPositions(rows: GenPositionRow[]): GenPosition[] {
  const out = new Array<GenPosition>(rows.length)
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i]
    out[i] = { cisin: r[0], account: r[1], broker: r[2], short_sell_pos: String(r[3]), ownership_pos: String(r[4]) }
  }
  return out
}
export function positionsToRows(pool: GenPosition[]): GenPositionRow[] {
  const out = new Array<GenPositionRow>(pool.length)
  for (let i = 0; i < pool.length; i++) {
    const p = pool[i]
    out[i] = [p.cisin, p.account, p.broker, String(p.short_sell_pos ?? 0), String(p.ownership_pos ?? 0)]
  }
  return out
}

export function applyColumnFilters<T extends object>(rows: T[], filters: Record<string, string>, keys: string[]): T[] {
  const active = keys.map((k) => ({ k, text: (filters[k] || '').trim().toLowerCase() })).filter((f) => f.text)
  if (active.length === 0) return rows
  return rows.filter((row) => active.every((f) => String((row as Record<string, unknown>)[f.k] ?? '').toLowerCase().includes(f.text)))
}

export const INSTRUMENTS_COLUMNS = [
  { key: 'isin', label: 'CValISIN' },
  { key: 'min_price', label: 'Min Price' },
  { key: 'max_price', label: 'Max Price' },
  { key: 'max_qty_buy', label: 'Max Qty Buy' },
  { key: 'max_qty_sell', label: 'Max Qty Sell' },
]
export const POSITIONS_COLUMNS = [
  { key: 'cisin', label: 'CISIN' },
  { key: 'account', label: 'NCPTEOMSB' },
  { key: 'broker', label: 'CIDADC' },
  { key: 'short_sell_pos', label: 'SHORTSELLPOS' },
  { key: 'ownership_pos', label: 'OWNERSHIPPOS' },
]

