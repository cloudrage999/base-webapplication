import type { ReactNode } from 'react'
import type { LucideIcon } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Tooltip } from '@/components/ui/tooltip'
import { fmtDateTime } from '@/lib/time'
import { Layers, Clock, Repeat2 } from 'lucide-react'
import { posterHue } from './studio'
import type { Any } from './shared'

/** One small icon button with the name of what it does as its tooltip (the scenario list and the run groups use the same row). */
export function IconAction({ label, icon: Icon, variant, onClick, disabled }: { label: string; icon: LucideIcon; variant: 'vivid' | 'aqua' | 'info' | 'success' | 'danger' | 'outline'; onClick: () => void; disabled?: boolean }) {
  return (
    <Tooltip content={label} side="bottom">
      <Button size="icon" variant={variant} className="h-8 w-8" aria-label={label} disabled={disabled} onClick={onClick}><Icon className="h-3.5 w-3.5" /></Button>
    </Tooltip>
  )
}
export const IconRow = ({ label, children }: { label: string; children: ReactNode }) => <div className="flex items-center justify-between gap-1" role="toolbar" aria-label={label}>{children}</div>

/** The strip next to the three sub-tabs, the same for all of them: scenario name, how many runs it has (the capture is its first run),
 *  how many orders, and when it was captured. Nothing else. */
export function ScenarioInfoBar({ cur }: { cur: Any | null }) {
  const cell = (icon: ReactNode, label: string, value: ReactNode) => (
    <div className="flex min-w-0 items-center justify-center gap-2 px-3 text-center">
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">{icon}</span>
      <div className="min-w-0"><div className="text-[9px] font-bold uppercase leading-tight tracking-wide text-gray-500">{label}</div><div className="num whitespace-nowrap text-sm font-extrabold leading-tight" data-no-i18n>{value}</div></div>
    </div>
  )
  return (
    <div className="grid min-w-0 flex-1 grid-cols-2 items-center gap-y-2 divide-border self-stretch rounded-2xl border-2 border-border bg-surface px-2 py-2 shadow-card md:grid-cols-[1.35fr_.6fr_.6fr_1.45fr] md:divide-x" style={{ ['--poster' as string]: posterHue(cur?.name || '?') }}>
      <div className="flex min-w-0 items-center justify-center gap-2 px-3 text-center">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl text-base font-bold italic text-white shadow-md" style={{ background: 'linear-gradient(135deg, var(--poster), color-mix(in srgb, var(--poster) 50%, #1e1b4b))' }}>{(cur?.name || '?').slice(0, 1).toUpperCase()}</span>
        <div className="min-w-0"><div className="text-[9px] font-bold uppercase leading-tight tracking-wide text-gray-500">Scenario</div><div data-no-i18n title={cur?.name} className="truncate text-sm font-extrabold leading-tight">{cur?.name ?? '—'}</div></div>
      </div>
      {cell(<Repeat2 className="h-3.5 w-3.5" />, 'Runs', cur ? Number(cur.runs ?? 0).toLocaleString() : '—')}
      {cell(<Layers className="h-3.5 w-3.5" />, 'Orders', cur ? Number(cur.order_count ?? 0).toLocaleString() : '—')}
      {cell(<Clock className="h-3.5 w-3.5" />, 'Captured', cur?.created_at ? fmtDateTime(cur.created_at) : '—')}
    </div>
  )
}
