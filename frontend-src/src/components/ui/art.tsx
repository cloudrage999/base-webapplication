import { useEffect, useRef, useState } from 'react'
import { cn } from '@/lib/utils'

/** Shimmering placeholder for content that is loading (calmer than a spinner, keeps the layout from jumping). */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn('skeleton rounded-md', className)} />
}

/** A number whose digits roll like an odometer when the value changes. Respects reduced motion (CSS). */
export function Odometer({ value, className }: { value: string; className?: string }) {
  return (
    <span className={cn('odometer num', className)} aria-label={value} role="text">
      {value.split('').map((ch, i) =>
        /\d/.test(ch)
          ? <span key={i} aria-hidden className="odo-col"><span className="odo-strip" style={{ transform: `translateY(${-(+ch) * 10}%)` }}>{'0123456789'.split('').map((d) => <span key={d}>{d}</span>)}</span></span>
          : <span key={i} aria-hidden>{ch}</span>,
      )}
    </span>
  )
}

/** Last N latency samples as thin bars: colour AND height encode the value, so it still reads without colour. */
export function LatencyStrip({ ms, n = 30, label }: { ms: number | null | undefined; n?: number; label: string }) {
  const hist = useRef<number[]>([])
  const [, tick] = useState(0)
  useEffect(() => {
    if (ms == null) return
    hist.current = [...hist.current, ms].slice(-n)
    tick((x) => x + 1)
  }, [ms, n])
  const h = hist.current
  if (!h.length) return null
  const max = Math.max(100, ...h)
  return (
    <div role="img" aria-label={`${label}: last ${h.length} samples, newest ${h[h.length - 1]} ms, worst ${Math.max(...h)} ms`} className="flex h-4 items-end gap-px">
      {h.map((v, i) => (
        <span key={i} className={cn('w-[3px] rounded-sm', v < 50 ? 'bg-emerald-500' : v < 200 ? 'bg-amber-400' : 'bg-rose-500')} style={{ height: `${Math.max(12, (v / max) * 100)}%`, opacity: 0.45 + (i / h.length) * 0.55 }} />
      ))}
    </div>
  )
}

/** Status glyph: a SHAPE plus the colour, so state is never carried by colour alone. */
export function StatusGlyph({ level }: { level: 'ok' | 'warn' | 'down' | 'idle' }) {
  const p = { width: 12, height: 12, viewBox: '0 0 12 12', 'aria-hidden': true, className: 'shrink-0' } as const
  if (level === 'ok') return <svg {...p}><path d="M2 6.5 L5 9 L10 3" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></svg>
  if (level === 'warn') return <svg {...p}><path d="M6 1.5 L11 10.5 H1 Z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /><path d="M6 5v2.5" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" /></svg>
  if (level === 'down') return <svg {...p}><path d="M2.5 2.5 L9.5 9.5 M9.5 2.5 L2.5 9.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
  return <svg {...p}><circle cx="6" cy="6" r="3.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeDasharray="2 2" /></svg>
}

/** Friendly empty state: a small drawing + one sentence + (optionally) the next action. */
export function EmptyState({ title, children, action }: { title: string; children?: React.ReactNode; action?: React.ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 px-4 py-8 text-center">
      <svg width="64" height="48" viewBox="0 0 64 48" aria-hidden className="text-primary">
        <rect x="6" y="10" width="40" height="30" rx="5" fill="currentColor" opacity=".12" />
        <rect x="14" y="4" width="40" height="30" rx="5" fill="none" stroke="currentColor" strokeWidth="2" />
        <path d="M22 16h24M22 23h16" stroke="currentColor" strokeWidth="2" strokeLinecap="round" opacity=".6" />
        <circle cx="52" cy="38" r="7" fill="currentColor" opacity=".9" /><path d="M49 38h6M52 35v6" stroke="white" strokeWidth="1.8" strokeLinecap="round" />
      </svg>
      <div className="text-sm font-semibold text-gray-800">{title}</div>
      {children && <p className="max-w-sm text-xs text-gray-500">{children}</p>}
      {action}
    </div>
  )
}
