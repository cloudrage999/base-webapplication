import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Info } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Tooltip } from '@/components/ui/tooltip'

/** The header every big tab opens with: an icon tile, the title, one line of purpose, the main actions, optional live stat chips
 *  and a free area (steps, tabs). Colours come from the active theme's accent pair, so it follows every skin. */
export function PageHero({ icon: Icon, title, subtitle, actions, stats, children, className, compact }: {
  icon: LucideIcon; title: string; subtitle?: ReactNode; actions?: ReactNode
  stats?: { label: string; value: ReactNode; tone?: 'default' | 'good' | 'warn' | 'bad' }[]; children?: ReactNode; className?: string; compact?: boolean
}) {
  const tone = { default: 'text-gray-900', good: 'text-success', warn: 'text-warning', bad: 'text-danger' }
  return (
    <section className={cn('hero-card relative overflow-hidden rounded-3xl border border-border bg-surface shadow-sm', compact ? 'p-3' : 'p-5', className)}>
      <div aria-hidden className="pointer-events-none absolute inset-0 opacity-[0.16]"
        style={{ background: 'radial-gradient(60% 120% at 0% 0%, var(--accent-from, #6d28d9), transparent 60%), radial-gradient(50% 110% at 100% 0%, var(--accent-to, #c026d3), transparent 62%)' }} />
      <div aria-hidden className="pointer-events-none absolute -end-10 -top-16 h-48 w-48 rounded-full opacity-25 blur-3xl" style={{ background: 'var(--accent-to, #c026d3)' }} />
      <div className="relative flex flex-wrap items-center gap-4">
        <span className={cn('flex shrink-0 items-center justify-center bg-gradient-primary text-white shadow-glow', compact ? 'h-9 w-9 rounded-xl' : 'h-14 w-14 rounded-2xl')}><Icon className={compact ? 'h-5 w-5' : 'h-7 w-7'} aria-hidden /></span>
        <div className="min-w-0 flex-1">
          <h2 className={cn('flex items-center gap-2 font-extrabold leading-tight tracking-tight', compact ? 'text-lg' : 'text-2xl')}>{title}
          </h2>
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
      {stats && stats.length > 0 && !compact && (
        <div className="relative mt-4 flex flex-wrap gap-2">
          {stats.map((s) => (
            <div key={s.label} className="rounded-2xl border border-border bg-surface/80 px-3.5 py-1.5 backdrop-blur-sm">
              <div className="text-[10px] font-bold uppercase tracking-wider text-gray-500">{s.label}</div>
              <div className={cn('num text-lg font-extrabold leading-tight', tone[s.tone ?? 'default'])}>{s.value}</div>
            </div>
          ))}
        </div>
      )}
      {children && <div className="relative mt-4">{children}</div>}
    </section>
  )
}
