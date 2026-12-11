import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { apiFetch } from '@/lib/api'
import type { OrderRowDetail, OrderRowColumn } from '@/types/api'

function tip(c: OrderRowColumn): string {
  const t = c.type || '?'
  let dt = t
  if (c.precision != null) dt += `(${c.precision}${c.scale ? `,${c.scale}` : ''})`
  else if (c.size != null && /CHAR|RAW/.test(t)) dt += `(${c.size})`
  return [
    c.name,
    c.comment ? c.comment : 'No description in the data dictionary',
    `Type: ${dt}`,
    c.size != null ? `Size: ${c.size} bytes` : '',
    c.nullable == null ? '' : c.nullable ? 'Nullable' : 'Required (NOT NULL)',
  ].filter(Boolean).join('\n')
}

const fmt = (v: unknown) => (v === null || v === undefined ? '∅' : String(v))

/** The full DB row behind one order-book line: table header, one value under each field, a tooltip per field
 *  (description / type / size / nullability) and a horizontal slider synced with the scroll position. */
export function OrderRowInspector({ table, rid }: { table: string; rid: string }) {
  const q = useQuery({
    queryKey: ['order-row', table, rid],
    queryFn: () => apiFetch<OrderRowDetail>(`/api/market/orderrow?table=${table}&rid=${encodeURIComponent(rid)}`),
    refetchInterval: 5000,
    staleTime: 2000,
  })
  const box = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState(0)
  const [max, setMax] = useState(0)
  const d = q.data
  useEffect(() => {
    const el = box.current
    if (!el) return
    const upd = () => setMax(Math.max(0, el.scrollWidth - el.clientWidth))
    upd()
    const ro = new ResizeObserver(upd)
    ro.observe(el)
    return () => ro.disconnect()
  }, [d])

  if (q.isLoading) return <div className="px-3.5 py-2 text-[11px] text-gray-500">Loading {table} row…</div>
  if (q.isError) return <div className="px-3.5 py-2 text-[11px] text-danger">Could not load the row: {(q.error as Error).message}</div>
  if (!d || !d.found) return <div className="px-3.5 py-2 text-[11px] text-gray-500">This order is no longer in {table}.</div>

  return (
    <div className="w-full min-w-0 max-w-full border-y border-border bg-muted/40 px-2 py-1.5 text-start" style={{ contain: 'inline-size' }} onClick={(e) => e.stopPropagation()}>
      <div className="mb-1 flex items-center justify-between text-[10.5px] font-bold uppercase tracking-wide text-gray-500">
        <span>{d.table} · {d.columns.length} fields</span>
        {d.meta_source === 'cursor' && <span className="font-normal normal-case">descriptions unavailable (no dictionary access)</span>}
      </div>
      <div
        ref={box}
        className="w-full max-w-full overflow-x-auto pb-1"
        onScroll={(e) => setPos((e.target as HTMLDivElement).scrollLeft)}
        style={{ scrollbarWidth: 'thin' }}
      >
        <table className="w-max border-collapse text-[11.5px]">
          <thead>
            <tr>
              {d.columns.map((c) => (
                <th key={c.name} title={tip(c)} className="min-w-[112px] cursor-help border-b border-border px-2 py-1 text-start font-bold text-gray-600">
                  {c.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              {d.values.map((v, i) => (
                <td key={i} title={tip(d.columns[i])} className="whitespace-nowrap px-2 py-1 font-mono text-gray-900">
                  {fmt(v)}
                </td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
      {max > 0 && (
        <input
          type="range"
          aria-label="Scroll fields horizontally"
          min={0}
          max={max}
          value={Math.min(pos, max)}
          onChange={(e) => {
            const v = Number(e.target.value)
            setPos(v)
            if (box.current) box.current.scrollLeft = v
          }}
          className="mt-1 h-1 w-full cursor-pointer"
        />
      )}
    </div>
  )
}
