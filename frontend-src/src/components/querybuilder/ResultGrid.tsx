import { useMemo, useState } from 'react'
import { toast } from 'sonner'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ClipboardCopy, Copy, Download, Loader2, SearchX, Table2, Timer } from 'lucide-react'
import { cn } from '@/lib/utils'
import type { QbResult } from './types'
import { copyWithToast } from '@/lib/clipboard'

const cell = (v: unknown) => (v === null || v === undefined ? '' : String(v))
const csvCell = (v: unknown) => { const s = cell(v); return /[",\r\n;]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s }

async function copy(text: string, what: string) {
  await copyWithToast(text, `${what} copied`)
}

export function downloadCsv(r: QbResult, name = 'query-result') {
  const head = r.columns.map((c) => csvCell(c.key)).join(',')
  const body = r.rows.map((row) => row.map(csvCell).join(',')).join('\r\n')
  // UTF-8 BOM: Excel opens it with Persian/Arabic text intact
  const blob = new Blob(['﻿' + head + '\r\n' + body], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `${name}-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.csv`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 2000)
}

/** The result of a query as a grid: sort, copy a cell (click) or a row, copy everything for Excel, CSV export, paging, row count and time.
 *  Reusable on its own: anything that has a QbResult can show it. */
export function ResultGrid({ result, loading, error, onPage, className, maxHeight = 420 }: {
  result?: QbResult | null; loading?: boolean; error?: string | null; onPage?: (offset: number) => void; className?: string; maxHeight?: number
}) {
  const [sort, setSort] = useState<{ i: number; dir: 1 | -1 } | null>(null)
  const rows = useMemo(() => {
    if (!result) return []
    if (!sort) return result.rows
    const { i, dir } = sort
    const num = result.columns[i]?.kind === 'number'
    return [...result.rows].sort((a, b) => {
      const x = a[i], y = b[i]
      if (x == null) return 1
      if (y == null) return -1
      return (num ? Number(x) - Number(y) : String(x).localeCompare(String(y))) * dir
    })
  }, [result, sort])

  if (error) return <div role="alert" className={cn('rounded-xl border border-danger/40 bg-danger-light px-3 py-2 text-sm font-semibold text-danger', className)}>{error}</div>
  if (!result) return loading ? <div className={cn('flex items-center gap-2 px-3 py-6 text-sm text-gray-500', className)}><Loader2 className="h-4 w-4 animate-spin" />Running the query…</div> : null

  const from = result.offset + 1, to = result.offset + result.row_count
  const tsv = () => [result.columns.map((c) => c.column).join('\t'), ...rows.map((r) => r.map(cell).join('\t'))].join('\n')
  return (
    <div className={cn('rounded-xl border border-border bg-surface', className)}>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-1.5 text-xs">
        <span className="inline-flex items-center gap-1 font-bold text-gray-800"><Table2 className="h-3.5 w-3.5" />
          {result.row_count === 0 ? 'No rows' : `${from.toLocaleString()}–${to.toLocaleString()}`}{result.total != null ? ` of ${result.total.toLocaleString()}` : result.has_more ? ' (more available)' : ''}</span>
        <span className="inline-flex items-center gap-1 text-gray-500"><Timer className="h-3.5 w-3.5" />{result.duration_ms.toLocaleString()} ms</span>
        {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />}
        <span className="ms-auto flex items-center gap-1">
          <button type="button" disabled={!rows.length} onClick={() => copy(tsv(), 'Table')} className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-semibold text-gray-600 hover:bg-muted disabled:opacity-40" title="Copy all shown rows (paste into Excel)"><ClipboardCopy className="h-3.5 w-3.5" />Copy</button>
          <button type="button" disabled={!rows.length} onClick={() => downloadCsv({ ...result, rows })} className="inline-flex items-center gap-1 rounded-md px-2 py-1 font-semibold text-gray-600 hover:bg-muted disabled:opacity-40" title="Download as CSV (opens in Excel)"><Download className="h-3.5 w-3.5" />CSV</button>
          {onPage && <>
            <button type="button" aria-label="Previous page" disabled={loading || result.offset === 0} onClick={() => onPage(Math.max(0, result.offset - result.limit))} className="rounded-md p-1 text-gray-600 hover:bg-muted disabled:opacity-30"><ChevronLeft className="h-4 w-4" /></button>
            <button type="button" aria-label="Next page" disabled={loading || !result.has_more} onClick={() => onPage(result.offset + result.limit)} className="rounded-md p-1 text-gray-600 hover:bg-muted disabled:opacity-30"><ChevronRight className="h-4 w-4" /></button>
          </>}
        </span>
      </div>
      {result.row_count === 0 ? (
        <div className="flex flex-col items-center gap-1 px-3 py-8 text-sm text-gray-500"><SearchX className="h-6 w-6 text-gray-400" />No rows match these conditions.</div>
      ) : (
        <div className="overflow-auto" style={{ maxHeight }}>
          <table className="w-full border-collapse text-xs">
            <thead className="sticky top-0 z-10 bg-surface shadow-[0_1px_0_rgb(var(--border-rgb,229_231_235))]">
              <tr>
                <th className="w-8 px-1" aria-label="Row actions" />
                {result.columns.map((c, i) => (
                  <th key={c.key} scope="col" className="whitespace-nowrap px-2 py-1.5 text-start font-bold text-gray-700">
                    <button type="button" className="inline-flex items-center gap-1 hover:text-primary" title={`${c.owner}.${c.table}.${c.column} · ${c.type} · click to sort`}
                      onClick={() => setSort((s) => (s?.i === i ? (s.dir === 1 ? { i, dir: -1 } : null) : { i, dir: 1 }))} data-no-i18n>
                      {c.column}{sort?.i === i && (sort.dir === 1 ? <ArrowUp className="h-3 w-3" /> : <ArrowDown className="h-3 w-3" />)}
                    </button>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r, ri) => (
                <tr key={ri} className="group border-t border-border/60 hover:bg-primary/5">
                  <td className="px-1"><button type="button" aria-label="Copy row" title="Copy row" className="rounded p-0.5 text-gray-400 opacity-0 hover:text-primary group-hover:opacity-100" onClick={() => copy(r.map(cell).join('\t'), 'Row')}><Copy className="h-3 w-3" /></button></td>
                  {r.map((v, ci) => (
                    <td key={ci} className={cn('max-w-[22rem] cursor-copy truncate whitespace-nowrap px-2 py-1', result.columns[ci]?.kind === 'number' && 'num text-end', v == null && 'text-gray-400')}
                      title={`${cell(v)} (click to copy)`} onClick={() => copy(cell(v), 'Value')} data-no-i18n>{v == null ? 'null' : cell(v)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
