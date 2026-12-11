import { useTabsStore } from '@/store/tabs'
import { Share2 } from 'lucide-react'
import { shareToTeam } from '@/lib/teamShare'
import { useScenarioCtx } from '@/features/scenarios/scenarioCtx'
import { readLinesStreaming } from '@/lib/bigfile'
import { useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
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
import { FilterBuilder, filterProblems, describeGroup, emptyGroup, fromWire, operatorsFor, toWire, type FieldOpt, type QbGroup } from '@/components/querybuilder'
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
  GenPositionRow,
  GenPositionsQueryResponse,
  GenValueSpec,
  InstrumentSearchResponse,
} from '@/types/api'
import { enumWire, positionsToRows, rowsToPositions, DECIMAL_OPTIONS, FALLBACK_DISTRIBUTIONS, GEN_ENUM_FIELDS, GEN_FIELD_DESC, IDB_INSTRUMENTS_KEY, IDB_POSITIONS_KEY, INSTRUMENTS_COLUMNS, ISENSOM_MAP, POSITIONS_COLUMNS, SS_STATE_KEY, applyColumnFilters, buildValueSpec, defaultDistParams, freshFieldState, genFieldTooltip, type FieldValueState } from './genHelpers'
import { EnumSelect, FieldBox, FilterableTable, ReadOnlyField, ValueFieldEditor } from './GenParts'


// Port of generate-orders.js. Every field, the per-column table filters,
// the real dual-thumb slider, and pool/state persistence (IndexedDB for
// the two pools, sessionStorage for everything else -- same split the
// legacy app settled on, since a large unfiltered positions pool can
// exceed sessionStorage's quota) are all included. The single thing not
// ported is the raw byte-offset message layout -- that's handled
// entirely server-side by /api/order-generator/generate, so it was
// never something this file needed to know.

import { AdvancedGenerator } from './AdvancedGenerator'
import { SlidingTabs } from '@/components/ui/SlidingTabs'

type GenTab = 'targets' | 'fields' | 'advanced'
const GEN_TABS: { id: GenTab; label: string; icon: typeof BadgeDollarSign }[] = [
  { id: 'targets', label: '1 · Targets', icon: BadgeDollarSign },
  { id: 'fields', label: '2 · Fields & Generate', icon: TextCursorInput },
  { id: 'advanced', label: 'Advanced', icon: WandSparkles },
]

/** NSC_TCCPOSITIONS as the positions panel queries it: the Visual Query Builder's conditions offer exactly these five columns. */
const POSITION_FIELDS: FieldOpt[] = ([['CISIN', 'CHAR', 'text', 'Instrument (ISIN)'], ['NCPTEOMSB', 'CHAR', 'text', 'Client account'], ['CIDADC', 'CHAR', 'text', 'Broker'],
  ['SHORTSELLPOS', 'NUMBER', 'number', 'Short-sell position'], ['OWNERSHIPPOS', 'NUMBER', 'number', 'Ownership position']] as const)
  .map(([name, type, kind, comment]) => ({ table: 'NSC_TCCPOSITIONS', column: { name, type, kind, comment, operators: operatorsFor(kind) } }))

export function GenerateOrdersTab() {
  const restoring = useRef(true)

  // Instrument
  const [instrumentSearch, setInstrumentSearch] = useState('')
  const pickedIsin = useRef('')   // the ISIN just chosen from the list: filling the box with it must not open the list again
  const [instrumentSuggestions, setInstrumentSuggestions] = useState<string[]>([])
  const [showInstrumentSuggestions, setShowInstrumentSuggestions] = useState(false)
  const [instrumentPool, setInstrumentPool] = useState<GenInstrument[]>([])
  const [instrumentsPoolCached, setInstrumentsPoolCached] = useState(false)
  const [instrumentPoolStatus, setInstrumentPoolStatus] = useState('Not loaded yet.')
  const [instrumentPoolLoading, setInstrumentPoolLoading] = useState(false)
  const [selectedInstrument, setSelectedInstrument] = useState<GenInstrument | null>(null)
  // Latest selection for async callbacks (the pool load resolves long after the click).
  const selectedInstrumentRef = useRef<GenInstrument | null>(null)
  selectedInstrumentRef.current = selectedInstrument
  const [showInstrumentsTable, setShowInstrumentsTable] = useState(false)
  const [instrumentsFilters, setInstrumentsFilters] = useState<Record<string, string>>({})

  // Order side / basics
  const [orderSide, setOrderSide] = useState<GenOrderSide>('buy')
  const [count, setCount] = useState('100')
  const [filename, setFilename] = useState('generated_orders')
  const [namePrefix, setNamePrefix] = useState('GEN')

  // Positions & accounts
  const [positionsWhere, setPositionsWhere] = useState('')
  // Visual Query Builder (default) or the typed WHERE clause (kept for people who prefer typing)
  const [positionsMode, setPositionsMode] = useState<'visual' | 'typed'>('visual')
  const [positionsFilter, setPositionsFilter] = useState<QbGroup>(() => emptyGroup())
  const [positionsLimit, setPositionsLimit] = useState('0')
  const [positionsPool, setPositionsPool] = useState<GenPosition[]>([])
  const [positionsPoolCached, setPositionsPoolCached] = useState(false)
  const [positionsTotalMatching, setPositionsTotalMatching] = useState<number | null>(null)
  const [positionsLoading, setPositionsLoading] = useState(false)
  const [showPositionsTable, setShowPositionsTable] = useState(false)
  const [positionsFilters, setPositionsFilters] = useState<Record<string, string>>({})

  // Date/time
  const nowRef = useRef(new Date())
  const [genDate, setGenDate] = useState(nowRef.current.toISOString().slice(0, 10))
  const [dhSame, setDhSame] = useState(true)
  const [dhTime, setDhTime] = useState(nowRef.current.toTimeString().slice(0, 8))
  const [dhCustom, setDhCustom] = useState('')
  const [dValiMode, setDValiMode] = useState<'blank' | 'same' | 'custom'>('blank')
  const [dValiCustom, setDValiCustom] = useState('')

  // Price / quantity / stop-price
  const [priceState, setPriceState] = useState<FieldValueState>(() => freshFieldState(0, 100000))
  const [qtyState, setQtyState] = useState<FieldValueState>(() => freshFieldState(0, 100000))
  const [stopState, setStopState] = useState<FieldValueState>(() => freshFieldState(0, 100000))
  const [priceDecimals, setPriceDecimals] = useState('0')
  const [priceQtick, setPriceQtick] = useState('10')
  const [stopDecimals, setStopDecimals] = useState('')
  const [stopQtick, setStopQtick] = useState('10')

  // Enum + text field overrides
  const [enumFields, setEnumFields] = useState<Record<string, { select: string; custom: string }>>(() =>
    Object.fromEntries(Object.entries(GEN_ENUM_FIELDS).map(([k, meta]) => [k, { select: meta.defaultValue, custom: '' }])),
  )
  const [qTitMinOM, setQTitMinOM] = useState('000000000000')
  const [qTitDvlOM, setQTitDvlOM] = useState('000000000000')
  const [qRestModAtd, setQRestModAtd] = useState('000000000000')
  const [cIdOmNg, setCIdOmNg] = useState('')
  const [lSaiOM, setLSaiOM] = useState('')
  const [cIdMbrDestGupOm, setCIdMbrDestGupOm] = useState('')
  const [cIdOmNgCross, setCIdOmNgCross] = useState('')
  const [lSaiOMCross, setLSaiOMCross] = useState('')
  const [cIdMbrDestGupOmCross, setCIdMbrDestGupOmCross] = useState('')

  const [warnings, setWarnings] = useState<string[]>([])
  const [validationIssues, setValidationIssues] = useState<string[]>([])
  const [generating, setGenerating] = useState(false)
  // Inner tabs: the four existing sections, each shown on its own (all stay mounted, only hidden, so nothing is lost when you switch).
  const [genTab, setGenTab] = useState<GenTab>('targets')

  const { data: distData } = useQuery({
    queryKey: ['order-generator', 'distributions'],
    queryFn: () => apiFetch<GenDistributionsResponse>('/api/order-generator/distributions'),
  })
  const distributions = distData?.distributions || FALLBACK_DISTRIBUTIONS

  // ── Restore on mount: small state from sessionStorage, pools from IndexedDB ──
  useEffect(() => {
    ;(async () => {
      try {
        const raw = sessionStorage.getItem(SS_STATE_KEY)
        if (raw) {
          const s = JSON.parse(raw)
          if (s.instrumentSearch) setInstrumentSearch(s.instrumentSearch)
          if (s.selectedInstrument) setSelectedInstrument(s.selectedInstrument)
          if (s.orderSide) setOrderSide(s.orderSide)
          if (s.count) setCount(s.count)
          if (s.filename) setFilename(s.filename)
          if (s.namePrefix) setNamePrefix(s.namePrefix)
          if (s.positionsWhere) setPositionsWhere(s.positionsWhere)
          if (s.positionsMode === 'typed' || s.positionsMode === 'visual') setPositionsMode(s.positionsMode)
          if (s.positionsFilter) setPositionsFilter(fromWire(s.positionsFilter))
          if (s.positionsLimit) setPositionsLimit(s.positionsLimit)
          if (s.dValiMode) setDValiMode(s.dValiMode)
          if (s.priceState) setPriceState(s.priceState)
          if (s.qtyState) setQtyState(s.qtyState)
          if (s.stopState) setStopState(s.stopState)
          if (s.priceDecimals !== undefined) setPriceDecimals(s.priceDecimals)
          if (s.priceQtick) setPriceQtick(s.priceQtick)
          if (s.stopDecimals !== undefined) setStopDecimals(s.stopDecimals)
          if (s.stopQtick) setStopQtick(s.stopQtick)
          if (s.enumFields) setEnumFields(s.enumFields)
          if (s.qTitMinOM) setQTitMinOM(s.qTitMinOM)
          if (s.qTitDvlOM) setQTitDvlOM(s.qTitDvlOM)
          if (s.qRestModAtd) setQRestModAtd(s.qRestModAtd)
          if (s.cIdOmNg !== undefined) setCIdOmNg(s.cIdOmNg)
          if (s.lSaiOM !== undefined) setLSaiOM(s.lSaiOM)
          if (s.cIdMbrDestGupOm !== undefined) setCIdMbrDestGupOm(s.cIdMbrDestGupOm)
          if (s.instrumentsFilters) setInstrumentsFilters(s.instrumentsFilters)
          if (s.positionsFilters) setPositionsFilters(s.positionsFilters)
          if (s.showInstrumentsTable) setShowInstrumentsTable(s.showInstrumentsTable)
          if (s.showPositionsTable) setShowPositionsTable(s.showPositionsTable)
        }
        const [savedInstruments, savedPositions] = await Promise.all([
          idbGet<GenInstrument[]>(IDB_INSTRUMENTS_KEY).catch(() => undefined),
          idbGet<GenPosition[] | { v: number; rows: GenPositionRow[] }>(IDB_POSITIONS_KEY).catch(() => undefined),
        ])
        if (savedInstruments?.length) {
          setInstrumentPool(savedInstruments)
          setInstrumentPoolStatus(`${savedInstruments.length} instrument(s) restored from a previous session — press Load for current data.`)
          setInstrumentsPoolCached(true)
        }
        const savedPool = Array.isArray(savedPositions) ? savedPositions : savedPositions?.rows ? rowsToPositions(savedPositions.rows) : []
        if (savedPool.length) {
          setPositionsPool(savedPool)
          setPositionsPoolCached(true)
        }
      } catch {
        /* a corrupt/missing snapshot just means starting fresh -- non-fatal */
      } finally {
        restoring.current = false
      }
    })()
  }, [])

  // ── Debounced save of the small live state to sessionStorage ──────────
  useEffect(() => {
    if (restoring.current) return
    const t = setTimeout(() => {
      try {
        sessionStorage.setItem(
          SS_STATE_KEY,
          JSON.stringify({
            instrumentSearch,
            selectedInstrument,
            orderSide,
            count,
            filename,
            namePrefix,
            positionsWhere,
            positionsMode,
            positionsFilter: toWire(positionsFilter),
            positionsLimit,
            dValiMode,
            priceState,
            qtyState,
            stopState,
            priceDecimals,
            priceQtick,
            stopDecimals,
            stopQtick,
            enumFields,
            qTitMinOM,
            qTitDvlOM,
            qRestModAtd,
            cIdOmNg,
            lSaiOM,
            cIdMbrDestGupOm,
            instrumentsFilters,
            positionsFilters,
            showInstrumentsTable,
            showPositionsTable,
          }),
        )
      } catch {
        /* sessionStorage quota/private-mode -- non-fatal, just means a hard refresh won't restore */
      }
    }, 400)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    instrumentSearch, selectedInstrument, orderSide, count, filename, namePrefix, positionsWhere, positionsMode, positionsFilter, positionsLimit,
    dValiMode, priceState, qtyState, stopState, priceDecimals, priceQtick, stopDecimals, stopQtick, enumFields,
    qTitMinOM, qTitDvlOM, qRestModAtd, cIdOmNg, lSaiOM, cIdMbrDestGupOm, instrumentsFilters, positionsFilters,
    showInstrumentsTable, showPositionsTable,
  ])

  // Pools persist to IndexedDB independently (only when they actually change)
  useEffect(() => {
    if (restoring.current || instrumentPool.length === 0) return
    idbSet(IDB_INSTRUMENTS_KEY, instrumentPool).catch(() => {
      toast.error('Could not cache the instrument pool locally (IndexedDB write failed) — it will need reloading after a refresh.')
    })
  }, [instrumentPool])
  useEffect(() => {
    if (restoring.current || positionsPool.length === 0) return
    // Written a moment after the load, in the compact row format: the structured clone of hundreds of thousands of objects used to
    // freeze the page right after "Load" finished.
    const t = setTimeout(() => {
      idbSet(IDB_POSITIONS_KEY, { v: 2, rows: positionsToRows(positionsPool) }).catch(() => {
        toast.error('Could not cache the positions pool locally (IndexedDB write failed) — it will need reloading after a refresh.')
      })
    }, 1200)
    return () => clearTimeout(t)
  }, [positionsPool])

  const getEnumValue = (key: string): string => {
    const f = enumFields[key]
    if (!f) return ''
    return f.select === '__custom__' ? f.custom.trim() : enumWire(f.select)
  }
  const setEnumSelect = (key: string, val: string) =>
    setEnumFields((prev) => ({ ...prev, [key]: { ...prev[key], select: val } }))
  const setEnumCustom = (key: string, val: string) =>
    setEnumFields((prev) => ({ ...prev, [key]: { ...prev[key], custom: val } }))

  useEffect(() => {
    if (restoring.current) return
    setEnumSelect('YValiOmNSC', orderSide === 'cross' ? 'E' : 'J')
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [orderSide])

  // ── Instrument search / pool ──────────────────────────────────────────
  useEffect(() => {
    if (instrumentSearch.trim().length < 2 || instrumentSearch.trim() === pickedIsin.current) {
      setShowInstrumentSuggestions(false)
      return
    }
    const t = setTimeout(async () => {
      try {
        const data = await apiFetch<InstrumentSearchResponse>(
          `/api/refdata/instruments?search=${encodeURIComponent(instrumentSearch.trim())}`,
        )
        const items = (data.instruments || []).slice(0, 15).map((i) => (typeof i === 'string' ? i : i.isin))
        setInstrumentSuggestions(items)
        setShowInstrumentSuggestions(items.length > 0)
      } catch {
        setShowInstrumentSuggestions(false)
      }
    }, 250)
    return () => clearTimeout(t)
  }, [instrumentSearch])

  const applyInstrumentBounds = (item: GenInstrument) => {
    const minP = item.min_price ?? 0
    const maxP = item.max_price ?? 100000
    const maxQB = Number(item.max_qty_buy ?? 100000)      // (display keeps the exact text; the slider only needs an approximate number)
    const maxQS = Number(item.max_qty_sell ?? 100000)
    const maxQ = Math.max(maxQB, maxQS)
    setPriceState((prev) => ({ ...freshFieldState(minP, maxP, prev.distribution), manual: prev.manual, manualValue: prev.manualValue }))
    setStopState((prev) => ({ ...freshFieldState(minP, maxP, prev.distribution), manual: prev.manual, manualValue: prev.manualValue }))
    setQtyState((prev) => ({ ...freshFieldState(0, maxQ, prev.distribution), manual: prev.manual, manualValue: prev.manualValue }))
  }

  const selectInstrument = (item: GenInstrument) => {
    setSelectedInstrument(item)
    pickedIsin.current = item.isin
    setInstrumentSearch(item.isin)
    setShowInstrumentSuggestions(false)
    setInstrumentPool((prev) => {
      const idx = prev.findIndex((p) => p.isin === item.isin)
      if (idx >= 0) {
        const next = [...prev]
        next[idx] = item
        return next
      }
      return [...prev, item]
    })
    applyInstrumentBounds(item)
  }

  const pickInstrumentByIsin = async (isin: string) => {
    setShowInstrumentSuggestions(false)
    pickedIsin.current = isin
    setInstrumentSearch(isin)
    const existing = instrumentPool.find((p) => p.isin === isin)
    if (existing) {
      selectInstrument(existing)
      return
    }
    selectInstrument({ isin, min_price: null, max_price: null, max_qty_buy: null, max_qty_sell: null })
    toast.info('Bounds unknown for this instrument until the full pool is loaded — press "Load from NSC_TVALREF" for exact min/max.')
  }

  const loadInstrumentPool = async () => {
    setInstrumentPoolLoading(true)
    setInstrumentPoolStatus('Querying NSC_TVALREF from Oracle…')
    try {
      const data = await apiFetch<GenInstrumentPoolResponse>('/api/refdata/instruments/full/all')
      const pool = data.instruments || []
      setInstrumentPool(pool)
      // An instrument picked from the search box BEFORE the pool was loaded has no bounds
      // (the sliders stayed on the 0..100000 defaults). Now that its real limits are known,
      // apply them -- but only in that case, so loading the pool never overwrites a range
      // the user already set on an instrument whose bounds were known.
      const sel = selectedInstrumentRef.current
      if (sel && sel.min_price == null && sel.max_price == null && sel.max_qty_buy == null && sel.max_qty_sell == null) {
        const full = pool.find((p) => p.isin === sel.isin)
        if (full) {
          setSelectedInstrument(full)
          applyInstrumentBounds(full)
        }
      }
      setInstrumentsFilters({})
      setInstrumentsPoolCached(false)
      setInstrumentPoolStatus(
        pool.length === 0
          ? 'Query returned 0 instruments — check the Database Configuration section (Configuration tab) is saved and reachable.'
          : `${pool.length} instrument(s) loaded${sel ? '.' : ' — pick the one to trade in the box above or from Browse.'}`,
      )
    } catch (err) {
      setInstrumentPoolStatus(`Load failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      setInstrumentPoolLoading(false)
    }
  }

  const filteredInstruments = useMemo(
    () => applyColumnFilters(instrumentPool, instrumentsFilters, ['isin', 'min_price', 'max_price', 'max_qty_buy', 'max_qty_sell']),
    [instrumentPool, instrumentsFilters],
  )

  // ── Positions / accounts ──────────────────────────────────────────────

  const positionsProblems = positionsMode === 'visual' ? filterProblems(positionsFilter, POSITION_FIELDS) : []
  const loadPositionsPool = async () => {
    if (positionsProblems.length) { toast.error(positionsProblems[0]); return }
    setPositionsLoading(true)
    try {
      const data = await apiFetch<GenPositionsQueryResponse>('/api/refdata/positions/query', {
        method: 'POST',
        body: positionsMode === 'visual'
          ? { filter: toWire(positionsFilter), limit: parseInt(positionsLimit, 10) || 0, format: 'rows' }
          : { where_clause: positionsWhere.trim(), limit: parseInt(positionsLimit, 10) || 0, format: 'rows' },
      })
      setPositionsPool(data.rows ? rowsToPositions(data.rows) : data.positions || [])
      setPositionsFilters({})
      setPositionsPoolCached(false)
      setPositionsTotalMatching(data.total_matching ?? null)
    } catch (err) {
      toast.error(`Positions query failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      setPositionsLoading(false)
    }
  }

  // Typing in a column filter must stay instant even with 500,000 rows: the input updates at once, the (heavy) filtering runs deferred.
  const deferredPositionsFilters = useDeferredValue(positionsFilters)
  const filteredPositions = useMemo(
    () => applyColumnFilters(positionsPool, deferredPositionsFilters, ['cisin', 'account', 'broker', 'short_sell_pos', 'ownership_pos']),
    [positionsPool, deferredPositionsFilters],
  )

  const accountsPool = useMemo(() => Array.from(new Set(positionsPool.map((p) => p.account))), [positionsPool])

  // ── Date/time helpers ──────────────────────────────────────────────────
  const getDateTimeValues = () => {
    const dateStr = genDate.replace(/-/g, '')
    let datetimeStr: string
    if (dhSame) {
      const [hh = '00', mm = '00', ss = '00'] = (dhTime || '00:00:00').split(':')
      datetimeStr = dateStr + hh.padStart(2, '0') + mm.padStart(2, '0') + ss.padStart(2, '0')
    } else {
      datetimeStr = (dhCustom || '').replace(/[-T:]/g, '')
      if (datetimeStr.length === 12) datetimeStr += '00'
    }
    return { dateStr, datetimeStr: datetimeStr.padEnd(14, '0').slice(0, 14) }
  }

  // ── Validation ───────────────────────────────────────────────────────
  const validate = (): string[] => {
    const issues: string[] = []
    if (!instrumentSearch.trim()) issues.push('Instrument (CValISIN) — select from search results, or type an ISIN directly.')
    const c = parseInt(count, 10)
    if (!c || c < 1) issues.push('Number of Orders (N) — enter a positive number.')
    if (positionsPool.length === 0) {
      issues.push(
        'Client / Account (NCptePosIptOm) — press Load in the Positions & Accounts panel to pull a client pool. Accounts are always picked at random from it.',
      )
    }
    if (orderSide === 'cross' && accountsPool.length < 2) {
      issues.push('Cross orders need at least two different accounts in the loaded pool sharing the same broker — load a broader positions query.')
    }
    return issues
  }

  // ── Submit ───────────────────────────────────────────────────────────
  const [lastGen, setLastGen] = useState<{ blob: Blob; name: string; count: number } | null>(null)
  const handleGenerate = async () => {
    const issues = validate()
    if (issues.length > 0) {
      setValidationIssues(issues)
      return
    }
    setGenerating(true)
    setWarnings([])

    // Very large files are written straight to disk as they arrive (Chrome / Edge: File System Access API) instead of being
    // collected into one multi-GB Blob in the tab first. Must be asked before the first await (it needs the click's user gesture).
    type SaveHandle = { createWritable: () => Promise<WritableStream<Uint8Array>> }
    type SavePicker = (o?: { suggestedName?: string; types?: { description: string; accept: Record<string, string[]> }[] }) => Promise<SaveHandle>
    const picker = (window as unknown as { showSaveFilePicker?: SavePicker }).showSaveFilePicker
    let saveHandle: SaveHandle | null = null
    if (picker && parseInt(count, 10) >= 500_000 && useScenarioCtx.getState().scenarioId === null) {
      try {
        saveHandle = await picker({ suggestedName: `${filename.trim() || 'generated_orders'}.txt`, types: [{ description: 'Order file', accept: { 'text/plain': ['.txt'] } }] })
      } catch (e) {
        if (e instanceof DOMException && e.name === 'AbortError') { setGenerating(false); return }   // the user closed the dialog
        saveHandle = null                                                                               // not allowed here: fall back to the download
      }
    }

    const genDT = getDateTimeValues()
    let dValiOverride: Record<string, string> = {}
    if (dValiMode === 'blank') dValiOverride = { DValiOM: ' '.repeat(8) }
    else if (dValiMode === 'custom' && dValiCustom) dValiOverride = { DValiOM: dValiCustom.replace(/-/g, '') }

    const overrides: Record<string, string> = {
      YPLimSaiOM: getEnumValue('YPLimSaiOM'),
      YValiOmNSC: getEnumValue('YValiOmNSC'),
      QTitMinOM: qTitMinOM || '0',
      QTitDvlOM: qTitDvlOM || '0',
      YOM: getEnumValue('YOM') || ' ',
      ICfmOM: getEnumValue('ICfmOM'),
      IOMTrtPov: getEnumValue('IOMTrtPov'),
      QRestModAtd: qRestModAtd || '0',
      AdonCompOmAplKL_YCpteOM: getEnumValue('AdonCompOmAplKL_YCpteOM'),
      AdonCompOmAplKL_CIdOmNg: cIdOmNg,
      AdonCompOmAplKL_CBIC_CVilMbr: getEnumValue('AdonCompOmAplKL_CBIC_CVilMbr'),
      AdonCompOmAplKL_CBIC_CSec: getEnumValue('CSec'),
      AdonCompOmAplKL_CBIC_CPyMbr: getEnumValue('CPyMbr') || 'IR',
      AdonCompOmAplKL_LSaiOM: lSaiOM,
      AdonCompOmAplKL_CIdMbrDestGupOm: cIdMbrDestGupOm,
      DSaiOM: genDT.dateStr,
      AdonCompOmAplKL_DHSaiOmAdf: genDT.datetimeStr,
      ...dValiOverride,
    }
    if (orderSide === 'cross') {
      overrides.YCpteOM_cross = getEnumValue('YCpteOM_cross')
      overrides.CIdOmNg_cross = cIdOmNgCross
      overrides.LSaiOM_cross = lSaiOMCross
      overrides.CIdMbrDestGupOm_cross = cIdMbrDestGupOmCross
    }

    const spec: GenerateOrdersSpec = {
      order_mode: orderSide,
      count: parseInt(count, 10),
      instrument: instrumentSearch.trim(),
      datetime: `${genDate}T00:00:00`,
      broker: null,
      name_prefix: namePrefix.trim() || 'GEN',
      price: buildValueSpec(priceState, distributions),
      quantity: buildValueSpec(qtyState, distributions),
      stop_price: buildValueSpec(stopState, distributions),
      price_decimals: priceDecimals === '' ? null : parseInt(priceDecimals, 10),
      price_qtick: parseFloat(priceQtick) || 1,
      stop_price_decimals: stopDecimals === '' ? null : parseInt(stopDecimals, 10),
      stop_price_qtick: parseFloat(stopQtick) || 1,
      filename: filename.trim() || 'generated_orders',
      // positions_pool is NOT sent: the generator only needs the account list, and a 500,000-row pool made every request tens of MB.
      accounts_pool: accountsPool,
      field_overrides: overrides,
    }

    try {
      const token = useAuthStore.getState().authToken
      const res = await fetch(`${BASE_URL}/api/order-generator/generate`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify(spec),
      })
      if (!res.ok) {
        const err = await res.json().catch(() => ({}))
        throw new Error(err.detail || `Generation failed (HTTP ${res.status})`)
      }
      const warningsHeader = res.headers.get('X-Generation-Warnings')
      const countHeader = res.headers.get('X-Generated-Count')
      const disposition = res.headers.get('Content-Disposition') || ''
      const filenameMatch = disposition.match(/filename="(.+)"/)
      const outFilename = filenameMatch ? filenameMatch[1] : 'generated_orders.txt'

      if (saveHandle && res.body) {
        const w = await saveHandle.createWritable()
        await res.body.pipeTo(w)
        if (warningsHeader) {
          try { const parsed = JSON.parse(warningsHeader); if (Array.isArray(parsed) && parsed.length > 0) setWarnings(parsed) } catch { /* ignore malformed warnings header */ }
        }
        toast.success(`Generated ${Number(countHeader || count).toLocaleString()} orders — saved straight to the file you chose`)
        return
      }
      const blob = await res.blob()
      const scn = useScenarioCtx.getState()
      if (scn.scenarioId !== null) {
        // Scenario mode: the generated orders become a cohort of the chosen scenario.
        // Stream the file in 4 MiB slices instead of blob.text(): no giant intermediate string (peaks at several x the file size).
        const orders = (await readLinesStreaming(new File([blob], outFilename))).filter((l) => l.length > 362 + 20).map((l) => l.slice(362))
        if (!orders.length) throw new Error('No orders were generated')
        const cur = await apiFetch<{ version?: { spec?: { cohorts?: { name?: string }[]; rules?: unknown[]; policy?: unknown } } }>(`/api/scenarios/${scn.scenarioId}`)
        const spec0 = cur.version?.spec ?? {}
        const { positions_pool: _pp, accounts_pool: _ap, ...recipe } = spec
        await apiFetch(`/api/scenarios/${scn.scenarioId}/versions`, {
          method: 'POST',
          body: {
            cohorts: [
              ...(spec0.cohorts ?? []).map((c, i) => ({ keep_index: i, name: c.name })),
              { name: spec.name_prefix || 'Generated', messages: orders, source: 'generated', recipe },
            ],
            rules: spec0.rules ?? [], policy: spec0.policy, note: `added cohort of ${orders.length} generated orders`,
          },
        })
        toast.success(`Added ${orders.length.toLocaleString()} orders to scenario “${scn.scenarioName}”`)
        return
      }
      setLastGen({ blob, name: outFilename, count: Number(countHeader || count) || 0 })
      const url = window.URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = outFilename
      a.click()
      window.URL.revokeObjectURL(url)

      if (warningsHeader) {
        try {
          const parsed = JSON.parse(warningsHeader)
          if (Array.isArray(parsed) && parsed.length > 0) setWarnings(parsed)
        } catch {
          /* ignore malformed warnings header */
        }
      }
      toast.success(`Generated ${countHeader || count} orders → ${outFilename}`)
    } catch (err) {
      toast.error(`Generation failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      setGenerating(false)
    }
  }

  const scnCtx = useScenarioCtx()
  const setActiveTab = useTabsStore((st) => st.setActiveTab)

  const sideDesc: Partial<Record<GenOrderSide, string>> = {
    mixed: 'Generates a random mix of independent Buy and Sell orders (no cross).',
  }
  const sideStyles: Record<GenOrderSide, string> = {
    buy: 'border-emerald-500 bg-gradient-to-br from-emerald-100 to-emerald-200 text-emerald-800 shadow-glow',
    sell: 'border-red-500 bg-gradient-to-br from-red-100 to-red-200 text-red-800 shadow-glow',
    cross: 'border-blue-500 bg-gradient-to-br from-blue-100 to-blue-200 text-blue-800 shadow-glow',
    mixed: 'border-cyan-500 bg-gradient-to-br from-cyan-100 to-cyan-200 text-cyan-800 shadow-glow',
  }

  const staggerContainer = {
    hidden: {},
    show: { transition: { staggerChildren: 0.03 } },
  }
  const fadeUpItem = {                                   // a short fade, no movement: switching sections must not jolt the page
    hidden: { opacity: 0 },
    show: { opacity: 1, transition: { duration: 0.18, ease: 'easeOut' as const } },
  }

  return (
    <div className="overflow-hidden rounded-xl shadow-soft">
      {scnCtx.scenarioId !== null && (
        <div className="flex flex-wrap items-center gap-3 bg-indigo-600 px-4 py-2 text-sm font-semibold text-white">
          Scenario mode: generated orders are added as a new cohort of “{scnCtx.scenarioName}” (nothing is downloaded).
          <button className="rounded bg-white/20 px-2 py-0.5 text-xs hover:bg-white/30" onClick={() => { scnCtx.set(null); setActiveTab('scenarios') }}>Return to scenario</button>
          <button className="rounded bg-white/20 px-2 py-0.5 text-xs hover:bg-white/30" onClick={() => scnCtx.set(null)}>Leave scenario mode</button>
        </div>
      )}

      <div className="space-y-4 bg-surface p-4">
        <SlidingTabs idPrefix="gen" ariaLabel="Order generation sections" value={genTab} onChange={setGenTab} tabs={GEN_TABS} />

        {genTab === 'targets' && <m.div variants={staggerContainer} initial="hidden" animate="show" className="grid grid-cols-1 items-stretch gap-4 lg:grid-cols-2">
          {/* Instrument */}
          <m.div variants={fadeUpItem} className="h-full" role="tabpanel" id="gen-panel-instrument" aria-labelledby="gen-tab-targets" hidden={genTab !== 'targets'}>
          <Card className="h-full border-t-4 border-t-emerald-400">
            <CardContent className="pt-5">
              <SectionPill icon={BadgeDollarSign} color="green">
                Instrument
              </SectionPill>
              <div className="relative">
                <FieldLabel tooltip={GEN_FIELD_DESC.CValISIN}>CValISIN (12) — search or type ISIN directly</FieldLabel>
                <Input
                  maxLength={12}
                  placeholder="Type ISIN to search Oracle…"
                  value={instrumentSearch}
                  onChange={(e) => setInstrumentSearch(e.target.value)}
                  onBlur={() => setTimeout(() => setShowInstrumentSuggestions(false), 200)}
                />
                {showInstrumentSuggestions && (
                  <div role="listbox" aria-label="Matching instruments" className="mt-1 max-h-48 overflow-y-auto rounded-lg border border-border bg-surface shadow-card-hover animate-scale-in">
                    {instrumentSuggestions.map((isin) => (
                      <div key={isin} role="option" aria-selected={isin === instrumentSearch} className="cursor-pointer px-3 py-2 text-sm hover:bg-muted" onMouseDown={(e) => { e.preventDefault(); pickInstrumentByIsin(isin) }}>
                        {isin}
                      </div>
                    ))}
                  </div>
                )}
              </div>
              <div className="mt-2 flex items-center gap-3">
                <Button size="sm" variant="success" onMouseDown={(e) => e.preventDefault()} onClick={loadInstrumentPool} disabled={instrumentPoolLoading}>
                  <Download className="h-3.5 w-3.5" /> {instrumentPoolLoading ? 'Loading…' : 'Load from NSC_TVALREF'}
                </Button>
              </div>
              <p className="mt-1.5 text-xs text-gray-500">{instrumentPoolStatus}</p>
              {selectedInstrument && (
                <p className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs">
                  <span className="rounded-full bg-blue-100 px-2 py-0.5 font-semibold text-blue-700">Price</span>
                  <span>Min <b>{selectedInstrument.min_price ?? '—'}</b> Max <b>{selectedInstrument.max_price ?? '—'}</b></span>
                  <span className="rounded-full bg-emerald-100 px-2 py-0.5 font-semibold text-emerald-700">Qty</span>
                  <span>Max Buy <b>{selectedInstrument.max_qty_buy ?? '—'}</b> Max Sell <b>{selectedInstrument.max_qty_sell ?? '—'}</b></span>
                </p>
              )}
              <button className="mt-2 text-xs font-medium text-primary hover:underline" onClick={() => setShowInstrumentsTable((v) => !v)}>
                {showInstrumentsTable ? 'Hide instruments table' : 'Browse all loaded instruments'}
              </button>
              {showInstrumentsTable && (
                <FilterableTable
                  columns={INSTRUMENTS_COLUMNS}
                  rows={filteredInstruments}
                  totalLoaded={instrumentPool.length}
                  filters={instrumentsFilters}
                  onFilterChange={(k, v) => setInstrumentsFilters((prev) => ({ ...prev, [k]: v }))}
                  rowKey={(r) => r.isin}
                  onRowClick={(r) => selectInstrument(r)}
                  emptyText="No instruments loaded yet — press Load above."
                />
              )}
            </CardContent>
          </Card>
          </m.div>

          {/* Accounts & Positions */}
          <m.div variants={fadeUpItem} className="h-full" role="tabpanel" id="gen-panel-accounts" aria-labelledby="gen-tab-targets" hidden={genTab !== 'targets'}>
          <Card className="h-full border-t-4 border-t-teal-400">
            <CardContent className="pt-5">
              <SectionPill icon={Wallet} color="teal">
                Accounts &amp; Positions
              </SectionPill>
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold text-gray-600">Which clients:</span>
                <div role="radiogroup" aria-label="How to choose clients" className="inline-flex overflow-hidden rounded-lg border border-border text-xs font-bold">
                  {(['visual', 'typed'] as const).map((md) => (
                    <button key={md} type="button" role="radio" aria-checked={positionsMode === md} onClick={() => setPositionsMode(md)}
                      className={positionsMode === md ? 'bg-teal-600 px-2.5 py-1 text-white' : 'px-2.5 py-1 text-gray-600 hover:bg-muted'}>{md === 'visual' ? 'Pick conditions' : 'Type it'}</button>
                  ))}
                </div>
                {positionsMode === 'visual' && <span className="truncate text-[11px] text-gray-500" data-no-i18n title={describeGroup(positionsFilter)}>{describeGroup(positionsFilter) || 'all rows of NSC_TCCPOSITIONS'}</span>}
              </div>
              {positionsMode === 'visual' ? (
                <FilterBuilder value={positionsFilter} onChange={setPositionsFilter} fields={POSITION_FIELDS} profile="positions" />
              ) : (<>
                <div className="mb-1 rounded-t-md border border-b-0 border-border bg-muted px-2 py-1.5 font-mono text-[11px] text-gray-600">
                  SELECT CISIN, NCPTEOMSB, CIDADC, SHORTSELLPOS, OWNERSHIPPOS FROM NSC_TCCPOSITIONS
                </div>
                <Input
                  placeholder="e.g. CIDADC IN ('A','B') AND OWNERSHIPPOS > 0   (columns: CISIN, NCPTEOMSB, CIDADC, SHORTSELLPOS, OWNERSHIPPOS)"
                  className="rounded-t-none"
                  maxLength={200}
                  value={positionsWhere}
                  onChange={(e) => setPositionsWhere(e.target.value)}
                />
              </>)}
              <div className="mt-2 flex flex-wrap items-center gap-2">
                <Button size="sm" variant="success" onClick={loadPositionsPool} disabled={positionsLoading || positionsProblems.length > 0} title={positionsProblems[0]}>
                  <Download className="h-3.5 w-3.5" /> {positionsLoading ? 'Querying…' : 'Load from NSC_TCCPOSITIONS'}
                </Button>
                <label className="flex items-center gap-1 text-xs text-gray-500">
                  Limit:
                  <Input type="number" min={0} className="w-20" value={positionsLimit} onChange={(e) => setPositionsLimit(e.target.value)} />
                </label>
              </div>
              {positionsPool.length > 0 && !positionsPoolCached && (
                <p className="mt-1.5 text-xs font-semibold text-gray-600"><b>{accountsPool.length.toLocaleString()}</b> account(s) loaded</p>
              )}

              <button className="mt-2 text-xs font-medium text-primary hover:underline" onClick={() => setShowPositionsTable((v) => !v)}>
                {showPositionsTable ? 'Hide positions table' : 'Browse all loaded positions'}
              </button>
              {showPositionsTable && (
                <FilterableTable
                  columns={POSITIONS_COLUMNS}
                  rows={filteredPositions}
                  totalLoaded={positionsPool.length}
                  filters={positionsFilters}
                  onFilterChange={(k, v) => setPositionsFilters((prev) => ({ ...prev, [k]: v }))}
                  rowKey={(r, i) => `${r.cisin}-${r.account}-${i}`}
                  emptyText="No rows loaded yet — press Load above."
                />
              )}
            </CardContent>
          </Card>
          </m.div>
          {/* Order side */}
          <m.div variants={fadeUpItem} className="lg:col-span-2" role="tabpanel" id="gen-panel-side" aria-labelledby="gen-tab-targets" hidden={genTab !== 'targets'}>
          <Card className="border-t-4 border-t-blue-400">
            <CardContent className="pt-5">
              <SectionPill icon={ArrowUpDown} color="blue">
                Order Side
              </SectionPill>
              <div className="grid grid-cols-4 gap-1.5">
                {(['buy', 'sell', 'cross', 'mixed'] as GenOrderSide[]).map((s) => (
                  <button
                    key={s}
                    onClick={() => setOrderSide(s)}
                    className={`rounded-xl border-2 px-1.5 py-2.5 text-[11px] font-bold transition-all duration-150 sm:text-xs ${
                      orderSide === s ? sideStyles[s] : 'border-transparent bg-muted text-gray-500 hover:bg-muted/70'
                    }`}
                  >
                    {{ buy: '🟢 Buy', sell: '🔴 Sell', cross: '🔵 Cross', mixed: '🔷 Mixed' }[s]}
                  </button>
                ))}
              </div>
              {sideDesc[orderSide] && <p className="mt-2 text-xs text-gray-500">{sideDesc[orderSide]}</p>}
              <div className="mt-3 flex flex-wrap items-end gap-x-6 gap-y-3">
                <div className="w-44 max-w-full">
                  <Label>Number of Orders (N)</Label>
                  <Input type="number" min={1} max={1000000000} value={count} onChange={(e) => setCount(e.target.value)} />

                </div>
                <div className="w-72 max-w-full">
                  <Label>Output Filename</Label>
                  <Input value={filename} onChange={(e) => setFilename(e.target.value)} />
                </div>
                <Button variant="cta" className="ms-auto" onClick={() => setGenTab('fields')} data-tour="gen-go-fields">Go to Fields &amp; Generate →</Button>
              </div>
                  {parseInt(count, 10) >= 500_000 && <p className="mt-2 text-[11px] text-gray-500">About {Math.round(parseInt(count, 10) * 0.55 / 1000).toLocaleString()} MB. Chrome / Edge ask where to save it and write it straight to disk; other browsers download it.</p>}
            </CardContent>
          </Card>
          </m.div>

        </m.div>}

        {genTab === 'fields' && (
          <div className="flex flex-wrap items-stretch gap-2.5 rounded-2xl border-2 border-primary/40 bg-gradient-to-r from-primary/10 via-primary/5 to-transparent p-2.5" data-tour="gen-summary">
            {([
              ['Instrument', selectedInstrument ? selectedInstrument.isin : 'not chosen yet', 'from-violet-500/20 to-violet-500/5 border-violet-400/60 text-violet-700'],
              ['Order side', orderSide.charAt(0).toUpperCase() + orderSide.slice(1), orderSide === 'buy' ? 'from-emerald-500/25 to-emerald-500/5 border-emerald-400/60 text-emerald-700' : orderSide === 'sell' ? 'from-rose-500/25 to-rose-500/5 border-rose-400/60 text-rose-700' : 'from-sky-500/25 to-sky-500/5 border-sky-400/60 text-sky-700'],
              ['Accounts loaded', accountsPool.length ? accountsPool.length.toLocaleString() : 'not loaded', 'from-teal-500/25 to-teal-500/5 border-teal-400/60 text-teal-700'],
              ['Orders to generate', (parseInt(count, 10) || 0).toLocaleString(), 'from-amber-500/25 to-amber-500/5 border-amber-400/60 text-amber-700'],
            ] as const).map(([k, v, tone]) => (
              <div key={k} className={`min-w-[8.5rem] rounded-xl border bg-gradient-to-br px-3.5 py-1.5 bg-surface/80 dark:shadow-[inset_0_0_0_1px_rgba(255,255,255,.04)] ${tone}`}>
                <div className="text-[10px] font-extrabold uppercase tracking-wider opacity-80 dark:opacity-100">{k}</div>
                <div className="num text-base font-extrabold leading-tight dark:text-white">{v}</div>
              </div>
            ))}
            <Button size="sm" variant="cta" className="ms-auto self-center" onClick={() => setGenTab('targets')}>Edit targets</Button>
          </div>
        )}

        {/* SLE-0001 Order Fields */}
        <Card className="border-t-4 border-t-sky-400" role="tabpanel" id="gen-panel-fields" aria-labelledby="gen-tab-fields" hidden={genTab !== 'fields'}>
          <CardContent className="space-y-5 pt-5">
            <SectionPill icon={TextCursorInput} color="teal">
              SLE-0001 Order Fields
            </SectionPill>

            <div className="grid grid-cols-2 gap-4 sm:grid-cols-5">
              <FieldBox>
                <FieldLabel tooltip={GEN_FIELD_DESC.LRfIntAdfMsg}>LRfIntAdfMsg (16)</FieldLabel>
                <Input maxLength={6} placeholder="Name prefix (max 6)" value={namePrefix} onChange={(e) => setNamePrefix(e.target.value)} />
              </FieldBox>
              <ReadOnlyField label="CFon (4)" value="0001" />
              <FieldBox>
                <FieldLabel tooltip={GEN_FIELD_DESC.DSaiOM}>DSaiOM (8)</FieldLabel>
                <DatePicker value={genDate} onChange={(v) => v && setGenDate(v)} />
              </FieldBox>
              <FieldBox wide>
                <FieldLabel tooltip={GEN_FIELD_DESC.DHSaiOmAdf}>DHSaiOmAdf (14)</FieldLabel>
                <label className="mb-1 flex items-center gap-2 text-xs">
                  <Checkbox checked={dhSame} onCheckedChange={(v) => setDhSame(Boolean(v))} /> Same as DSaiOM (pick time only)
                </label>
                {dhSame ? (
                  <TimePicker value={dhTime} onChange={setDhTime} />
                ) : (
                  <DateTimePicker value={dhCustom} onChange={setDhCustom} />
                )}
              </FieldBox>
            </div>

            <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 xl:grid-cols-5">
              <ReadOnlyField label="NSeqOM (6)" value="000000" />
              <ReadOnlyField label="ISensOM (1)" value={ISENSOM_MAP[orderSide]} />
              <FieldBox enum>
                <EnumSelect id="YPLimSaiOM" label="YPLimSaiOM (1)" meta={GEN_ENUM_FIELDS.YPLimSaiOM} state={enumFields.YPLimSaiOM} title={GEN_FIELD_DESC.YPLimSaiOM} onSelect={(v) => setEnumSelect('YPLimSaiOM', v)} onCustom={(v) => setEnumCustom('YPLimSaiOM', v)} />
              </FieldBox>
              <FieldBox enum>
                <EnumSelect id="YValiOmNSC" label="YValiOmNSC (1)" meta={GEN_ENUM_FIELDS.YValiOmNSC} state={enumFields.YValiOmNSC} title={GEN_FIELD_DESC.YValiOmNSC} onSelect={(v) => setEnumSelect('YValiOmNSC', v)} onCustom={(v) => setEnumCustom('YValiOmNSC', v)} />
              </FieldBox>
              <FieldBox>
                <FieldLabel tooltip={GEN_FIELD_DESC.DValiOM}>DValiOM (8)</FieldLabel>
                <div className="mb-1 flex flex-col gap-1 text-xs">
                  <label className="flex items-center gap-1.5">
                    <input type="radio" checked={dValiMode === 'blank'} onChange={() => setDValiMode('blank')} /> Blank (default — required for J/S/F/R/E)
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="radio" checked={dValiMode === 'same'} onChange={() => setDValiMode('same')} /> Same as DSaiOM
                  </label>
                  <label className="flex items-center gap-1.5">
                    <input type="radio" checked={dValiMode === 'custom'} onChange={() => setDValiMode('custom')} /> Custom date
                  </label>
                </div>
                <DatePicker disabled={dValiMode !== 'custom'} value={dValiCustom} onChange={setDValiCustom} />
              </FieldBox>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <ValueFieldEditor accent="emerald" label="QTitTotOM (12) — Quantity" state={qtyState} onChange={setQtyState} distributions={distributions} />
              <ValueFieldEditor
                accent="sky"
                label="PLimSaiOM (10) — Price"
                state={priceState}
                onChange={setPriceState}
                distributions={distributions}
                decimals={priceDecimals}
                onDecimalsChange={setPriceDecimals}
                qtick={priceQtick}
                onQtickChange={setPriceQtick}
              />
              <ValueFieldEditor
                accent="rose"
                label="PDchOmStop (10) — Stop Price"
                state={stopState}
                onChange={setStopState}
                distributions={distributions}
                decimals={stopDecimals}
                onDecimalsChange={setStopDecimals}
                qtick={stopQtick}
                onQtickChange={setStopQtick}
              />
            </div>

            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 xl:grid-cols-8">
              <FieldBox tone="emerald">
                <FieldLabel tooltip={GEN_FIELD_DESC.QTitMinOM}>QTitMinOM (12)</FieldLabel>
                <Input value={qTitMinOM} maxLength={12} onChange={(e) => setQTitMinOM(e.target.value.replace(/[^0-9]/g, ''))} />
              </FieldBox>
              <FieldBox tone="emerald">
                <FieldLabel tooltip={GEN_FIELD_DESC.QTitDvlOM}>QTitDvlOM (12)</FieldLabel>
                <Input value={qTitDvlOM} maxLength={12} onChange={(e) => setQTitDvlOM(e.target.value.replace(/[^0-9]/g, ''))} />
              </FieldBox>
              <ReadOnlyField label="CIdAdfEmet (8)" value="" placeholder="Auto-picked" title={GEN_FIELD_DESC.CIdAdfEmet} />
              <FieldBox enum>
                <EnumSelect id="YOM" label="YOM (1)" meta={GEN_ENUM_FIELDS.YOM} state={enumFields.YOM} title={GEN_FIELD_DESC.YOM} onSelect={(v) => setEnumSelect('YOM', v)} onCustom={(v) => setEnumCustom('YOM', v)} />
              </FieldBox>
              <FieldBox enum>
                <EnumSelect id="ICfmOM" label="ICfmOM (1)" meta={GEN_ENUM_FIELDS.ICfmOM} state={enumFields.ICfmOM} title={GEN_FIELD_DESC.ICfmOM} onSelect={(v) => setEnumSelect('ICfmOM', v)} onCustom={(v) => setEnumCustom('ICfmOM', v)} />
              </FieldBox>
              <FieldBox enum>
                <EnumSelect id="IOMTrtPov" label="IOMTrtPov (1)" meta={GEN_ENUM_FIELDS.IOMTrtPov} state={enumFields.IOMTrtPov} title={GEN_FIELD_DESC.IOMTrtPov} onSelect={(v) => setEnumSelect('IOMTrtPov', v)} onCustom={(v) => setEnumCustom('IOMTrtPov', v)} />
              </FieldBox>
              <FieldBox tone="emerald">
                <FieldLabel tooltip={GEN_FIELD_DESC.QRestModAtd}>QRestModAtd (12)</FieldLabel>
                <Input value={qRestModAtd} maxLength={12} onChange={(e) => setQRestModAtd(e.target.value.replace(/[^0-9]/g, ''))} />
              </FieldBox>
              <ReadOnlyField label="CIdNgSai (8) — derived" value="account[:3] + CVilMbr + CSec" title={GEN_FIELD_DESC.CIdNgSai} />
            </div>

            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 xl:grid-cols-7">
              <FieldBox enum>
                <EnumSelect id="AdonCompOmAplKL_YCpteOM" label="YCpteOM (1)" meta={GEN_ENUM_FIELDS.AdonCompOmAplKL_YCpteOM} state={enumFields.AdonCompOmAplKL_YCpteOM} title={GEN_FIELD_DESC.YCpteOM} onSelect={(v) => setEnumSelect('AdonCompOmAplKL_YCpteOM', v)} onCustom={(v) => setEnumCustom('AdonCompOmAplKL_YCpteOM', v)} />
              </FieldBox>
              <FieldBox>
                <FieldLabel tooltip={GEN_FIELD_DESC.NCptePosIptOm}>NCptePosIptOm (16)</FieldLabel>
                <Input value="" placeholder="Auto-picked" disabled readOnly className="bg-muted/60" />
                <div className={`mt-1.5 text-[11px] ${positionsPoolCached ? 'font-semibold text-amber-600' : 'text-gray-500'}`}>
                  {accountsPool.length > 0
                    ? `${accountsPool.length} account(s) ${positionsPoolCached ? 'cached — press Load to refresh' : 'available in pool for auto-assignment'}`
                    : 'No positions loaded yet.'}
                </div>
              </FieldBox>
              <FieldBox tone="emerald">
                <FieldLabel tooltip={GEN_FIELD_DESC.CIdOmNg}>CIdOmNg (8)</FieldLabel>
                <Input value={cIdOmNg} maxLength={8} placeholder="optional" onChange={(e) => setCIdOmNg(e.target.value)} />
              </FieldBox>
              <ReadOnlyField label="CBq (4) — derived" value="account[:3] + '-'" title={GEN_FIELD_DESC.CBq} />
              <FieldBox enum>
                <EnumSelect id="CPyMbr" label="CPyMbr (2)" meta={GEN_ENUM_FIELDS.CPyMbr} state={enumFields.CPyMbr} title={GEN_FIELD_DESC.CPyMbr} onSelect={(v) => setEnumSelect('CPyMbr', v)} onCustom={(v) => setEnumCustom('CPyMbr', v)} />
              </FieldBox>
              <FieldBox enum>
                <EnumSelect id="AdonCompOmAplKL_CBIC_CVilMbr" label="CVilMbr (2)" meta={GEN_ENUM_FIELDS.AdonCompOmAplKL_CBIC_CVilMbr} state={enumFields.AdonCompOmAplKL_CBIC_CVilMbr} title={GEN_FIELD_DESC.CVilMbr} onSelect={(v) => setEnumSelect('AdonCompOmAplKL_CBIC_CVilMbr', v)} onCustom={(v) => setEnumCustom('AdonCompOmAplKL_CBIC_CVilMbr', v)} />
              </FieldBox>
              <FieldBox enum>
                <EnumSelect id="CSec" label="CSec (3)" meta={GEN_ENUM_FIELDS.CSec} state={enumFields.CSec} title={GEN_FIELD_DESC.CSec} onSelect={(v) => setEnumSelect('CSec', v)} onCustom={(v) => setEnumCustom('CSec', v)} />
              </FieldBox>
            </div>
            <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <FieldBox wide tone="rose">
                <FieldLabel tooltip={GEN_FIELD_DESC.LSaiOM}>LSaiOM (18)</FieldLabel>
                <Input value={lSaiOM} maxLength={18} placeholder="optional" onChange={(e) => setLSaiOM(e.target.value)} />
              </FieldBox>
              <FieldBox wide tone="rose">
                <FieldLabel tooltip={GEN_FIELD_DESC.CIdMbrDestGupOm}>CIdMbrDestGupOm (8)</FieldLabel>
                <Input value={cIdMbrDestGupOm} maxLength={8} placeholder="optional" onChange={(e) => setCIdMbrDestGupOm(e.target.value)} />
              </FieldBox>
            </div>

            {orderSide === 'cross' && (
              <m.div
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.3, ease: [0.16, 1, 0.3, 1] }}
                className="border-t-2 border-dashed border-border pt-4"
              >
                <SectionPill icon={GitCompareArrows} color="green">
                  Cross Order — Sell-Side Leg
                </SectionPill>
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
                  <ReadOnlyField label="CIdNgSai_cross (8) — derived" value="same as buy leg" />
                  <FieldBox enum>
                    <EnumSelect id="YCpteOM_cross" label="YCpteOM_cross (1)" meta={GEN_ENUM_FIELDS.YCpteOM_cross} state={enumFields.YCpteOM_cross} onSelect={(v) => setEnumSelect('YCpteOM_cross', v)} onCustom={(v) => setEnumCustom('YCpteOM_cross', v)} />
                  </FieldBox>
                  <ReadOnlyField label="NCptePosIptOm_cross (16)" value="" placeholder="Auto-picked" />
                  <FieldBox>
                    <Label>CIdOmNg_cross (8)</Label>
                    <Input value={cIdOmNgCross} maxLength={8} placeholder="optional" onChange={(e) => setCIdOmNgCross(e.target.value)} />
                  </FieldBox>
                  <ReadOnlyField label="DHSaiOmAdf_cross (14) — derived" value="same as buy leg" />
                  <ReadOnlyField label="CBq_cross (4) — derived" value="same as buy leg" />
                </div>
                <div className="mt-2.5 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
                  <ReadOnlyField label="CPyMbr_cross (2)" value="same as buy leg" />
                  <ReadOnlyField label="CVilMbr_cross (2) — derived" value="same as buy leg" />
                  <ReadOnlyField label="CSec_cross (3) — derived" value="same as buy leg" />
                  <FieldBox>
                    <Label>LSaiOM_cross (18)</Label>
                    <Input value={lSaiOMCross} maxLength={18} placeholder="optional" onChange={(e) => setLSaiOMCross(e.target.value)} />
                  </FieldBox>
                  <FieldBox>
                    <Label>CIdMbrDestGupOm_cross (8)</Label>
                    <Input value={cIdMbrDestGupOmCross} maxLength={8} placeholder="optional" onChange={(e) => setCIdMbrDestGupOmCross(e.target.value)} />
                  </FieldBox>
                </div>
              </m.div>
            )}
          </CardContent>
        </Card>

        <div role="tabpanel" id="gen-panel-advanced" aria-labelledby="gen-tab-advanced" hidden={genTab !== 'advanced'}>{genTab === 'advanced' && <AdvancedGenerator />}</div>

        <Card className="bg-gradient-to-br from-violet-50 to-pink-50" hidden={genTab !== 'fields'}>
          <CardContent className="p-6 text-center">
            {warnings.length > 0 && (
              <div className="mb-3 rounded-lg bg-warning-light p-3 text-start text-sm text-amber-800">
                <strong>Note:</strong>
                <br />
                {warnings.map((w, i) => (
                  <span key={i}>
                    • {w}
                    <br />
                  </span>
                ))}
              </div>
            )}
            <Button size="lg" variant="cta" onClick={handleGenerate} disabled={generating}>
              <FileOutput className="h-4 w-4" /> {generating ? 'Generating…' : 'Generate Orders'}
            </Button>
            {lastGen && (
              <Button size="lg" variant="outline" className="ms-2 px-3" title={`Share the file you just generated (${lastGen.name}) with a team group`} aria-label="Share the generated file with team" onClick={() => shareToTeam({ kind: 'orders_file', title: lastGen.name.replace(/\.[^.]+$/, ''), filename: lastGen.name, description: `${lastGen.count.toLocaleString()} generated orders`, getBlob: async () => lastGen.blob })}>
                <Share2 className="h-4 w-4" />
              </Button>
            )}
          </CardContent>
        </Card>
      </div>

      <Dialog open={validationIssues.length > 0} onOpenChange={(o) => !o && setValidationIssues([])}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Missing Required Fields</DialogTitle>
          </DialogHeader>
          <p className="text-xs text-gray-500">These fields don't have a usable default and need to be set before generating:</p>
          <ul className="list-disc space-y-2 ps-5 text-sm">
            {validationIssues.map((issue, i) => (
              <li key={i}>{issue}</li>
            ))}
          </ul>
          <DialogFooter>
            <Button onClick={() => setValidationIssues([])}>OK, I'll fix it</Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

