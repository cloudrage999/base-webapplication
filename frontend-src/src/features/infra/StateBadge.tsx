import { AlertTriangle, CheckCircle2, KeyRound, Loader2, MonitorSmartphone, PauseCircle, XCircle } from 'lucide-react'
import { cn } from '@/lib/utils'
import { STATE_INFO, type ServerState } from './api'

const ICON = { ok: CheckCircle2, error: XCircle, hostkey: AlertTriangle, hostkey_new: KeyRound, connecting: Loader2, disabled: PauseCircle, remote_only: MonitorSmartphone }
const CLS = { ok: 'bg-emerald-100 text-emerald-800', crit: 'bg-red-100 text-red-800', warn: 'bg-amber-100 text-amber-900', none: 'bg-slate-100 text-slate-600' }

/** A server's state: always an icon AND a word (never colour alone). */
export function StateBadge({ state, className }: { state: ServerState; className?: string }) {
  const info = STATE_INFO[state] ?? STATE_INFO.connecting
  const I = ICON[state] ?? Loader2
  return (
    <span className={cn('inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-[11px] font-bold', CLS[info.tone], className)}>
      <I className={cn('h-3 w-3', state === 'connecting' && 'animate-spin motion-reduce:animate-none')} aria-hidden />{info.label}
    </span>
  )
}
