import * as React from 'react'
import * as TooltipPrimitive from '@radix-ui/react-tooltip'
import { cn } from '@/lib/utils'

// @radix-ui/react-tooltip has been a dependency since the project was
// scaffolded but was never actually used anywhere -- every "tooltip" in
// the app has been a plain native `title` attribute (an unstyled browser
// popup with a fixed OS delay and no animation, which is why field
// descriptions have felt flat/lifeless). This wraps it into a real,
// styled, animated tooltip: a dark gradient pill that fades and scales
// in near the cursor, replacing that native behavior everywhere it's
// used via the FieldLabel/Tooltip helpers below.
export const TooltipProvider = TooltipPrimitive.Provider

export function Tooltip({ content, children, side = 'top' }: { content?: React.ReactNode; children: React.ReactNode; side?: 'top' | 'bottom' | 'left' | 'right' }) {
  if (!content) return <>{children}</>
  return (
    <TooltipPrimitive.Root delayDuration={150}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={9}
          collisionPadding={12}
          className={cn(
            // a bigger, livelier card: dark glass with a violet-to-pink edge, an accent bar, comfortable reading size and a soft pop-in
            'tip-card z-[90] max-w-[22rem] rounded-2xl px-4 py-3 text-[13px] font-medium leading-relaxed text-white',
            'data-[state=delayed-open]:animate-in data-[state=instant-open]:animate-in data-[state=delayed-open]:fade-in data-[state=delayed-open]:zoom-in-90 data-[state=closed]:animate-out data-[state=closed]:fade-out data-[state=closed]:zoom-out-95',
            'data-[side=top]:slide-in-from-bottom-2 data-[side=bottom]:slide-in-from-top-2 data-[side=left]:slide-in-from-right-2 data-[side=right]:slide-in-from-left-2',
          )}
        >
          <span aria-hidden className="tip-spark" />
          {content}
          <TooltipPrimitive.Arrow className="tip-arrow" width={14} height={7} />
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  )
}

// Drop-in replacement for `<Label title={x}>text</Label>` -- same call
// shape, but the description now renders as the animated Tooltip above
// instead of a native browser popup. A small colored info dot signals
// there's more to see, since a plain label gives no visual hint that
// hovering does anything.
export function FieldLabel({ tooltip, children, className }: { tooltip?: string; children: React.ReactNode; className?: string }) {
  if (!tooltip) {
    return <label className={cn('text-sm font-medium text-gray-700', className)}>{children}</label>
  }
  return (
    <Tooltip content={tooltip}>
      <label className={cn('inline-flex cursor-help items-center gap-1 text-sm font-medium text-gray-700', className)}>
        {children}
        <span className="inline-block h-1.5 w-1.5 rounded-full bg-gradient-to-br from-violet-400 to-pink-400" />
      </label>
    </Tooltip>
  )
}

/** Stands where a Tooltip used to be: shows nothing extra and just renders what it wraps (same props, so call sites stay as they are). */
export function NoTip({ children }: { content?: React.ReactNode; children: React.ReactNode; side?: 'top' | 'bottom' | 'left' | 'right' }) {
  return <>{children}</>
}
