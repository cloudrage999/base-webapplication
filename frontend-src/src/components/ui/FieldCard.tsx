import type { ReactNode } from 'react'

/** One protocol field as a card with an instant hover / keyboard-focus tooltip (description, name, position, length, type).
 *  Used by Parse messages, Build a message and the admin-data editor so every field looks and explains itself the same way. */
export interface FieldMeta {
  name: string
  group?: string
  offset: number
  length: number
  type: string          // 'numeric' | 'alphanumeric' | 'ascii' | 'i32' ...
  description?: string
}

const TYPE_LABEL: Record<string, string> = {
  numeric: 'Numeric (digits)', alphanumeric: 'Alphanumeric (text)', a: 'ASCII text', ascii: 'ASCII text', nested: 'Embedded admin block',
  i32: 'Signed 32-bit, big-endian', u32: 'Unsigned 32-bit, big-endian', i64: 'Signed 64-bit, big-endian', u16: 'Unsigned 16-bit, big-endian',
}
const TYPE_SHORT: Record<string, string> = { numeric: '9', alphanumeric: 'X', a: 'X', ascii: 'X', nested: 'G0', i32: 'i32', u32: 'u32', i64: 'i64', u16: 'u16' }

export function typeShort(t: string, len: number) {
  const s = TYPE_SHORT[t] ?? t
  return /^[9X]$|^G0$/.test(s) ? `${s}(${len})` : s
}

export function FieldTip({ meta }: { meta: FieldMeta }) {
  return (
    <span role="tooltip" className="pointer-events-none invisible absolute bottom-[calc(100%+6px)] start-0 z-30 w-64 rounded-lg bg-slate-900 p-2.5 text-start text-[11px] leading-snug text-slate-100 opacity-0 shadow-xl ring-1 ring-white/10 group-focus-within/fc:visible group-focus-within/fc:opacity-100 group-hover/fc:visible group-hover/fc:opacity-100">
      <span className="block text-xs font-semibold text-white">{meta.name}</span>
      {meta.description && <span className="mt-0.5 block text-slate-300">{meta.description}</span>}
      <span className="mt-1.5 grid grid-cols-[auto_1fr] gap-x-2 gap-y-0.5 font-mono text-[10px] text-sky-200">
        {meta.group && <><span className="text-slate-400">section</span><span>{meta.group.replace(/_/g, ' › ')}</span></>}
        <span className="text-slate-400">position</span><span>{meta.offset} (byte {meta.offset + 1})</span>
        <span className="text-slate-400">length</span><span>{meta.length} byte{meta.length === 1 ? '' : 's'}</span>
        <span className="text-slate-400">type</span><span>{TYPE_LABEL[meta.type] ?? meta.type}</span>
      </span>
    </span>
  )
}

/** Card shell: title row (name + type/position badge), body (value or input), tooltip on hover/focus. */
export function FieldCard({ meta, tone = 'violet', children, title }: { meta: FieldMeta; tone?: 'violet' | 'sky' | 'emerald' | 'amber'; children: ReactNode; title?: string }) {
  const bar = { violet: 'bg-violet-500', sky: 'bg-sky-500', emerald: 'bg-emerald-500', amber: 'bg-amber-500' }[tone]
  return (
    <div className="group/fc relative flex rounded-xl border border-gray-200 bg-card shadow-sm transition-shadow hover:shadow-md focus-within:ring-2 focus-within:ring-violet-300" title={title}>
      <span className={`w-1 shrink-0 rounded-s-xl ${bar}`} />
      <div className="min-w-0 flex-1 p-2.5">
        <div className="flex items-baseline justify-between gap-2">
          <span className="truncate text-xs font-semibold text-gray-800">{meta.name}</span>
          <span className="shrink-0 rounded bg-gray-100 px-1.5 py-0.5 font-mono text-[10px] text-gray-500">{typeShort(meta.type, meta.length)} @{meta.offset}</span>
        </div>
        <div className="mt-1.5">{children}</div>
      </div>
      <FieldTip meta={meta} />
    </div>
  )
}
