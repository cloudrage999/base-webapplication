import { useCallback, useState, type ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { SlidingTabs, type SlidingTab } from '@/components/ui/SlidingTabs'
import { cn } from '@/lib/utils'

/** The remembered sub-tab of a page (per browser; storage failures are ignored). `valid` guards against stale values. */
export function useSub<T extends string>(key: string, valid: readonly T[], def: T): [T, (v: T) => void] {
  const [v, setV] = useState<T>(() => {
    try { const s = localStorage.getItem(`appbase.sub.${key}`); if (s && (valid as readonly string[]).includes(s)) return s as T } catch { /* private mode */ }
    return def
  })
  const set = useCallback((n: T) => { setV(n); try { localStorage.setItem(`appbase.sub.${key}`, n) } catch { /* ignore */ } }, [key])
  return [(valid as readonly string[]).includes(v) ? v : def, set]
}

export interface SubTab<T extends string> { id: T; label: ReactNode; icon?: LucideIcon; badge?: ReactNode }

/** The ONE sub-tab strip of the application: same gliding highlight and theme shape as the main navigation. */
export function SubTabs<T extends string>({ tabs, value, onChange, label, id, className, right, vertical, children }: {
  tabs: SubTab<T>[]; value: T; onChange: (v: T) => void; label: string; id: string; className?: string; right?: ReactNode
  /** a rail on the left with `children` (the selected view) beside it; on narrow screens the rail becomes a row on top.
   *  Without `vertical`, `children` go under the strip. */
  vertical?: boolean; children?: ReactNode
}) {
  if (vertical) {
    return (
      <div className={cn('flex flex-col gap-4 md:flex-row md:items-start', className)}>
        <div className="w-full shrink-0 space-y-2 md:sticky md:top-0 md:w-48">
          <SlidingTabs<T> idPrefix={id} ariaLabel={label} value={value} onChange={onChange} tabs={tabs as SlidingTab<T>[]} vertical
            className="sub-tabs w-full" tabClassName="!px-3.5 !py-2.5" />
          {right}
        </div>
        <div className="min-w-0 flex-1">{children}</div>
      </div>
    )
  }
  const bar = (
    <div className={cn('flex flex-wrap items-center gap-3', !children && className)}>
      <SlidingTabs<T> idPrefix={id} ariaLabel={label} value={value} onChange={onChange} tabs={tabs as SlidingTab<T>[]}
        className="sub-tabs !w-fit max-w-full" tabClassName="!flex-none !px-5 !py-2.5" />
      {right && <div className="ms-auto flex items-center gap-2">{right}</div>}
    </div>
  )
  // with `children`: the selected view under the strip
  return children ? <div className={cn('space-y-4', className)}>{bar}<div className="min-w-0">{children}</div></div> : bar
}

/** Small round count / warning badge for a tab. */
export function TabBadge({ n, tone = 'danger' }: { n: number; tone?: 'danger' | 'warn' | 'info' }) {
  if (!n) return null
  const c = { danger: 'bg-danger', warn: 'bg-warning', info: 'bg-primary' }[tone]
  return <span className={cn('rounded-full px-1.5 text-[10px] font-bold leading-4 text-white', c)}>{n > 99 ? '99+' : n}</span>
}
