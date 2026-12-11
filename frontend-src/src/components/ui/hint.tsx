import type { ReactNode } from 'react'
import { Info } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Tooltip } from './tooltip'

/** Info tooltips were removed app-wide (they only repeated what the screen already says).
 *  Kept as a component so existing call sites compile: it renders nothing, or just the visible `label` text if one is given. */
export function Hint({ label, className }: { children?: ReactNode; label?: string; className?: string }) {
  if (!label) return null
  return <span className={cn('inline-flex w-fit items-center gap-1 text-[11px] font-semibold text-gray-500', className)}>{label}</span>
}

/** The one kind of help kept: a small (i) beside a title, for a fact that is easy to miss and matters (read-only accounts, which
 *  versions may run). Short text only: one sentence. */
export function InfoTip({ text, className }: { text: string; className?: string }) {
  return (
    <Tooltip content={text}>
      <button type="button" aria-label={text} className={cn('inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-gray-400 hover:bg-muted hover:text-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/40', className)}>
        <Info className="h-3.5 w-3.5" aria-hidden />
      </button>
    </Tooltip>
  )
}
