import type { ReactNode } from 'react'
import { SlidingTabs } from '@/components/ui/SlidingTabs'
import { cn } from '@/lib/utils'

export interface VTab<T extends string> { id: T; label: string; icon: (p: { className?: string; 'aria-hidden'?: boolean }) => ReactNode; tone?: string; badge?: ReactNode; tip?: ReactNode; disabled?: boolean }
export interface VGroup<T extends string> { head?: string; tabs: VTab<T>[] }

/** Kept for its callers: section tabs given as `tabs` or headed `groups` now render as the application's ONE horizontal tab strip
 *  (same gliding highlight and hover-to-open as every other sub-tab row), so every page has the same kind of tabs. */
export function VerticalTabs<T extends string>({ tabs, groups, value, onChange, ariaLabel, className }: {
  tabs?: VTab<T>[]; groups?: VGroup<T>[]; value: T; onChange: (v: T) => void; ariaLabel: string; head?: string; sticky?: boolean; className?: string; horizontal?: boolean; wrap?: boolean
}) {
  const all = (groups ?? [{ tabs: tabs ?? [] }]).flatMap((g) => g.tabs)
  return (
    <div className={cn('min-w-0', className)}>
      <SlidingTabs<T> idPrefix={ariaLabel.replace(/\W+/g, '-').toLowerCase()} ariaLabel={ariaLabel} value={value} onChange={onChange}
        className="sub-tabs !w-fit max-w-full" tabClassName="!flex-none !px-4 !py-2.5"
        tabs={all.map((t) => ({ id: t.id, label: t.label, icon: t.icon as never, badge: t.badge, disabled: t.disabled, tip: typeof t.tip === 'string' ? t.tip : undefined }))} />
    </div>
  )
}
