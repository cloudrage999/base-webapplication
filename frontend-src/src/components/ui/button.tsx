import * as React from 'react'
import { Slot } from '@radix-ui/react-slot'
import { cva, type VariantProps } from 'class-variance-authority'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-lg text-sm font-semibold transition-all duration-150 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 active:scale-[0.98]',
  {
    variants: {
      variant: {
        default: 'btn-neo bg-gradient-primary text-white shadow-card hover:shadow-glow',
        danger: 'bg-fill-danger text-white shadow-card hover:bg-fill-danger/90 hover:shadow-card-hover',
        outline: 'border border-border bg-transparent hover:bg-muted hover:shadow-card',
        ghost: 'hover:bg-muted',
        info: 'bg-fill-info text-white shadow-card hover:bg-fill-info/90 hover:shadow-card-hover',
        success: 'bg-fill-success text-white shadow-card hover:bg-fill-success/90 hover:shadow-card-hover',
        warning: 'bg-[#b45309] text-white shadow-card hover:bg-[#92400e] hover:shadow-card-hover',
        // The legacy "Generate Orders" call-to-action's own indigo/
        // magenta/pink sweep -- reserved for the one primary action on a
        // page, not everyday buttons.
        // Blue "Parse" buttons in Order History (stand out on the grey order card AND on the green/pink/cyan response rows).
        parse: 'bg-blue-600 text-white shadow-card hover:bg-blue-700 hover:shadow-card-hover',
        // Vivid gradient pairs for secondary actions (Import / Export / Advanced ...): coloured, never plain outlines.
        aqua: 'btn-neo bg-gradient-to-r from-sky-500 to-cyan-500 text-white shadow-card hover:shadow-glow',
        vivid: 'btn-neo bg-gradient-to-r from-violet-500 to-fuchsia-500 text-white shadow-card hover:shadow-glow',
        cta: 'btn-neo bg-gradient-cta text-white shadow-glow hover:shadow-glow-lg font-bold',
      },
      size: {
        default: 'h-10 px-4 py-2',
        sm: 'h-8 px-3 text-xs',
        lg: 'h-12 px-9 text-base',
        icon: 'h-9 w-9',
      },
    },
    defaultVariants: { variant: 'default', size: 'default' },
  },
)

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    const Comp = asChild ? Slot : 'button'
    return <Comp className={cn(buttonVariants({ variant, size, className }))} ref={ref} {...props} />
  },
)
Button.displayName = 'Button'
