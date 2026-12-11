import * as React from 'react'
import { ChevronDown } from 'lucide-react'
import { cn } from '@/lib/utils'
import { usePersonalize } from '@/store/personalize'
import { TabIdContext } from '@/lib/tabActive'
import { Hint } from '@/components/ui/hint'

// Foldable cards: the fold id is "<tab>:<header text>", so every existing card becomes foldable with no per-card edits
// and the state persists per user (personalize store). Cards without a text header simply aren't foldable.
interface FoldCtx { folded: boolean; foldable: boolean; toggle: () => void; setHeader: (t: string) => void }
const FoldContext = React.createContext<FoldCtx | null>(null)
function textOf(n: React.ReactNode): string {
  if (n == null || typeof n === 'boolean') return ''
  if (typeof n === 'string' || typeof n === 'number') return String(n)
  if (Array.isArray(n)) return n.map(textOf).join('')
  if (React.isValidElement(n) && n.type === Hint) return ''          // an (i) must not become part of the fold id or the aria-label
  if (React.isValidElement(n)) return textOf((n.props as { children?: React.ReactNode }).children)
  return ''
}

// Flat, dense surface. The old card had a backdrop blur and a hover lift on
// EVERY card (heavy to composite, and a moving target on a monitoring
// screen); depth now comes from a hairline border + soft shadow. `animate`
// still opts a card into a one-shot slide-up on first paint.
export function Card({ className, animate, defaultFolded, noFold, ...props }: React.HTMLAttributes<HTMLDivElement> & { animate?: boolean; defaultFolded?: boolean; noFold?: boolean }) {
  const tab = React.useContext(TabIdContext) ?? ''
  const [header, setHeader] = React.useState('')
  const id = header && !noFold ? `${tab}:${header}` : ''
  const folded = usePersonalize((s) => (id ? (s.folds[id] ?? !!defaultFolded) : false))
  const ctx = React.useMemo<FoldCtx>(() => ({
    folded, foldable: !!id, setHeader,
    toggle: () => { if (id) usePersonalize.getState().setFold(id, !folded) },
  }), [folded, id])
  return (
    <FoldContext.Provider value={ctx}>
      <div
        className={cn(
          'card-neo rounded-2xl border border-border bg-surface text-card-foreground shadow-card',
          animate && 'animate-slide-up',
          className,
        )}
        {...props}
      />
    </FoldContext.Provider>
  )
}
export function CardHeader({ className, children, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  const f = React.useContext(FoldContext)
  const text = textOf(children).replace(/\s+/g, ' ').trim().slice(0, 60)
  const setHeader = f?.setHeader
  React.useEffect(() => { if (setHeader && text) setHeader(text) }, [setHeader, text])
  return (
    <div className={cn('ui-title flex items-center gap-2 border-b border-border px-5 py-4 font-semibold text-gray-800', f?.folded && 'border-b-transparent', className)} {...props}>
      {children}
      {f?.foldable && (
        <button type="button" data-no-drag onClick={f.toggle} aria-expanded={!f.folded} aria-label={f.folded ? `Expand ${text}` : `Fold ${text}`}
          title={f.folded ? 'Expand' : 'Fold'} className="ms-auto shrink-0 rounded-md p-1 text-gray-500 hover:bg-muted hover:text-gray-900">
          <ChevronDown className={cn('h-4 w-4 transition-transform duration-300', f.folded && '-rotate-90')} aria-hidden />
        </button>
      )}
    </div>
  )
}
export function CardContent({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  // --card-pad is tightened by the "compact density" preference (index.css).
  const f = React.useContext(FoldContext)
  const inner = <div className={cn('p-[var(--card-pad,1.25rem)]', className)} {...props} />
  if (!f?.foldable) return inner
  return <div className="fold" data-folded={f.folded} aria-hidden={f.folded}><div className="fold-inner">{inner}</div></div>
}

const PILL_GRADIENTS = {
  blue: 'bg-gradient-blue',
  green: 'bg-gradient-green',
  teal: 'bg-gradient-teal',
  indigo: 'bg-gradient-indigo',
  pink: 'bg-gradient-pink',
  amber: 'bg-gradient-amber',
} as const

// Small colorful gradient pill used as a section header inside a panel --
// ported from the legacy app's .gen-section-header/.gen-header-* combo,
// which the previous pass dropped in favor of plain text. Reused
// everywhere a section needs a label with some visual weight.
export function SectionPill({
  icon: Icon,
  children,
  color = 'indigo',
  className,
}: {
  icon?: React.ComponentType<{ className?: string }>
  children: React.ReactNode
  color?: keyof typeof PILL_GRADIENTS
  className?: string
}) {
  return (
    <div
      className={cn(
        'ui-title pill-sec mb-3.5 inline-flex w-fit items-center gap-2 rounded-lg px-3.5 py-2 text-[13px] font-bold text-white shadow-card',
        PILL_GRADIENTS[color],
        className,
      )}
    >
      {Icon && <Icon className="h-3.5 w-3.5" />}
      {children}
    </div>
  )
}
