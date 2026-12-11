import type { ReactNode } from 'react'
import { AlertTriangle, CheckCircle2, Info, XCircle, X } from 'lucide-react'
import { cn } from '@/lib/utils'

export type NoticeKind = 'success' | 'info' | 'warning' | 'error'
export interface NoticeAction { label: string; onClick: () => void }

const KIND: Record<NoticeKind, { chip: string; bar: string; ring: string; Icon: typeof Info; label: string }> = {
  success: { chip: 'from-emerald-500 to-teal-400', bar: 'bg-emerald-500', ring: 'ring-emerald-500/20', Icon: CheckCircle2, label: 'Success' },
  info: { chip: 'from-violet-500 to-sky-500', bar: 'bg-violet-500', ring: 'ring-violet-500/20', Icon: Info, label: 'Notice' },
  warning: { chip: 'from-amber-500 to-orange-400', bar: 'bg-amber-500', ring: 'ring-amber-500/25', Icon: AlertTriangle, label: 'Warning' },
  error: { chip: 'from-rose-500 to-red-500', bar: 'bg-rose-500', ring: 'ring-rose-500/25', Icon: XCircle, label: 'Error' },
}

/** The one look of every pop-up of the application: a coloured icon chip, a bold title with the detail under it, an optional action button,
 *  a close button and a thin bar that runs down with the time the notice stays. It lives at the bottom corner, never over the top bar. */
export function Notice({ kind, title, description, action, duration, onClose }: { kind: NoticeKind; title: ReactNode; description?: ReactNode; action?: NoticeAction; duration: number; onClose: () => void }) {
  const k = KIND[kind]
  return (
    <div role={kind === 'error' ? 'alert' : 'status'} className={cn('notice-pop group relative w-[min(23rem,calc(100vw-2rem))] overflow-hidden rounded-2xl border border-border bg-surface text-start shadow-2xl ring-4', k.ring)}>
      <div className="flex items-start gap-3 p-3 pe-9">
        <span className={cn('mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-gradient-to-br text-white shadow-md', k.chip)}><k.Icon className="h-[18px] w-[18px]" aria-hidden /></span>
        <div className="min-w-0 flex-1">
          <div className="text-sm font-extrabold leading-snug text-gray-900">{title}</div>
          {description && <div className="mt-0.5 line-clamp-4 break-words text-xs leading-snug text-gray-600">{description}</div>}
          {action && <button type="button" onClick={() => { action.onClick(); onClose() }} className={cn('mt-2 inline-flex items-center rounded-lg bg-gradient-to-br px-3 py-1.5 text-xs font-bold text-white shadow transition-transform hover:scale-[1.03] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary', k.chip)}>{action.label}</button>}
        </div>
      </div>
      <button type="button" aria-label="Close" onClick={onClose} className="absolute end-2 top-2 rounded-md p-1 text-gray-400 hover:bg-muted hover:text-gray-800"><X className="h-3.5 w-3.5" /></button>
      <div className="h-1 w-full bg-muted/60"><div className={cn('notice-timer h-full', k.bar)} style={{ animationDuration: `${duration}ms` }} /></div>
    </div>
  )
}
