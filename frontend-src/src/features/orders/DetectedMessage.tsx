import { useEffect, useState } from 'react'
import { apiFetch } from '@/lib/api'

export interface DetField { key: string; name: string; offset: number; length: number; value: string; description: string }
export interface Detected {
  line: number; family: 'SLE' | 'RLC' | null; message_type: string | null; title: string
  admin_data: number; length: number; fields: DetField[]; error?: string
}

/** Ask the server what a pasted / loaded message is (SLE or RLC, with or without the 362-byte admin area). Debounced; null while unknown. */
export function useDetected(text: string, delay = 300): Detected | null {
  const [det, setDet] = useState<Detected | null>(null)
  useEffect(() => {
    const t = text.replace(/[\r\n]+$/, '')
    if (t.trim().length < 20) { setDet(null); return }
    let live = true
    const h = setTimeout(() => {
      apiFetch<{ messages: Detected[] }>('/api/msggen/parse', { method: 'POST', body: { text: t.split('\n')[0] } })
        .then((r) => { if (live) setDet(r.messages[0] ?? null) })
        .catch(() => { if (live) setDet(null) })
    }, delay)
    return () => { live = false; clearTimeout(h) }
  }, [text, delay])
  return det
}

export function DetectBadge({ det }: { det: Detected | null }) {
  if (!det) return null
  if (!det.family) return <span className="inline-block rounded-full bg-amber-100 px-2 py-0.5 text-[10.5px] font-semibold text-amber-800">Type not recognised</span>
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${det.family === 'RLC' ? 'bg-sky-100 text-sky-800' : 'bg-violet-100 text-violet-800'}`}
      title={`${det.length} bytes${det.admin_data ? ` after ${det.admin_data} bytes of admin data` : ''}`}>
      {det.family}-{det.message_type} · {det.title}
    </span>
  )
}

export function ParsedTable({ det }: { det: Detected }) {
  const [q, setQ] = useState('')
  const rows = det.fields.filter((f) => !q || f.key.toLowerCase().includes(q.toLowerCase()) || f.description.toLowerCase().includes(q.toLowerCase()))
  return (
    <div className="mt-3 rounded-lg border border-border bg-surface/80">
      <div className="flex items-center justify-between gap-2 border-b border-border px-3 py-2 text-xs">
        <span className="font-semibold">{det.family}-{det.message_type} · {det.title} <span className="font-normal text-gray-500">({det.fields.length} fields, read-only)</span></span>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter fields…" className="w-40 rounded border border-border bg-surface px-2 py-1 text-[11px]" />
      </div>
      <div className="max-h-96 overflow-auto">
        <table className="w-full text-start text-[11px]">
          <tbody>
            {rows.map((f) => (
              <tr key={f.key} className="border-t border-border hover:bg-muted">
                <td className="px-2 py-1.5 font-semibold text-violet-800">{f.key.replace(/_/g, ' › ')}</td>
                <td className="whitespace-pre px-2 py-1.5 font-mono"><span className="rounded border border-border bg-muted/50 px-1.5 py-0.5">{f.value.trim() === '' ? '␣'.repeat(Math.min(f.value.length, 12)) : f.value}</span></td>
                <td className="px-2 py-1 text-gray-400">@{f.offset} · {f.length}</td>
                <td className="px-2 py-1 text-gray-500">{f.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
