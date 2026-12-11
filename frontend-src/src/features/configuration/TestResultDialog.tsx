import { m } from 'motion/react'
import { CheckCircle2, Database, Loader2, Network, Server, XCircle } from 'lucide-react'
import { Dialog, DialogContent, DialogTitle, DialogDescription } from '@/components/ui/dialog'
import { Button } from '@/components/ui/button'

export interface TestRow {
  label: string
  value?: string
  status: 'ok' | 'fail' | 'pending'
  detail?: string
}

/** One stylish popup for connection tests -- used for hub AND database tests. */
export function TestResultDialog({
  open, onOpenChange, kind, title, subtitle, testing, rows, error, onRetry,
}: {
  open: boolean
  onOpenChange: (o: boolean) => void
  kind: 'hub' | 'db'
  title: string
  subtitle?: string
  testing: boolean
  rows: TestRow[]
  error?: string | null
  onRetry?: () => void
}) {
  const allOk = !testing && !error && rows.length > 0 && rows.every((r) => r.status === 'ok')
  const theme = testing
    ? { bg: 'from-indigo-500 via-violet-500 to-sky-500', glow: 'shadow-violet-400/50', ring: 'bg-violet-100 text-violet-600' }
    : allOk
      ? { bg: 'from-emerald-500 via-teal-500 to-cyan-500', glow: 'shadow-emerald-400/50', ring: 'bg-emerald-100 text-emerald-600' }
      : { bg: 'from-rose-500 via-pink-500 to-orange-500', glow: 'shadow-rose-400/50', ring: 'bg-rose-100 text-rose-600' }
  const Icon = kind === 'db' ? Database : Network
  const headline = testing ? 'Testing connection…' : allOk ? 'Connection successful' : 'Connection failed'

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-md" hideClose>
        <DialogTitle className="sr-only">{title}</DialogTitle>
        <DialogDescription className="sr-only">{headline}</DialogDescription>
        <div className="-mx-6 -mt-6 mb-5 overflow-hidden">
          <div className={`relative bg-gradient-to-br ${theme.bg} px-6 pb-6 pt-7 text-white transition-colors duration-500`}>
            <div className="absolute -end-8 -top-10 h-36 w-36 rounded-full bg-white/15 blur-2xl" />
            <div className="absolute -bottom-12 start-6 h-28 w-28 rounded-full bg-white/10 blur-2xl" />
            <div className="relative flex items-center gap-4">
              <m.div
                key={testing ? 'p' : allOk ? 'ok' : 'bad'}
                initial={{ scale: 0.4, rotate: -25, opacity: 0 }}
                animate={{ scale: 1, rotate: 0, opacity: 1 }}
                transition={{ type: 'spring', stiffness: 320, damping: 18 }}
                className={`flex h-16 w-16 shrink-0 items-center justify-center rounded-2xl bg-surface shadow-xl ${theme.glow} ${theme.ring}`}
              >
                {testing ? <Loader2 className="h-8 w-8 animate-spin" /> : allOk ? <CheckCircle2 className="h-9 w-9" /> : <XCircle className="h-9 w-9" />}
              </m.div>
              <div className="min-w-0">
                <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-widest text-white/80">
                  <Icon className="h-3.5 w-3.5" /> {kind === 'db' ? 'Database test' : 'Hub test'}
                </div>
                <div className="truncate text-xl font-extrabold">{headline}</div>
                <div className="truncate text-sm text-white/85">{title}{subtitle ? ` · ${subtitle}` : ''}</div>
              </div>
            </div>
          </div>
        </div>

        <div className="space-y-2.5">
          {testing &&
            [0, 1].map((i) => <div key={i} className="h-14 animate-pulse rounded-xl bg-gradient-to-r from-slate-100 via-slate-50 to-slate-100" />)}

          {!testing && error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 p-3.5 text-sm text-rose-700">{error}</div>
          )}

          {!testing &&
            rows.map((r, i) => (
              <m.div
                key={r.label}
                initial={{ opacity: 0, x: -14 }}
                animate={{ opacity: 1, x: 0 }}
                transition={{ delay: 0.08 * i + 0.1 }}
                className={`rounded-xl border-2 p-3 ${r.status === 'ok' ? 'border-emerald-200 bg-gradient-to-r from-emerald-50 to-surface' : 'border-rose-200 bg-gradient-to-r from-rose-50 to-surface'}`}
              >
                <div className="flex items-center justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-2.5">
                    <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${r.status === 'ok' ? 'bg-emerald-500 text-white' : 'bg-rose-500 text-white'}`}>
                      <Server className="h-4 w-4" />
                    </span>
                    <div className="min-w-0">
                      <div className="text-sm font-bold text-slate-800">{r.label}</div>
                      {r.value && <div className="truncate font-mono text-xs text-slate-500">{r.value}</div>}
                    </div>
                  </div>
                  {r.status === 'ok' ? <CheckCircle2 className="h-6 w-6 shrink-0 text-emerald-500" /> : <XCircle className="h-6 w-6 shrink-0 text-rose-500" />}
                </div>
                {r.detail && <p className={`mt-2 text-xs ${r.status === 'ok' ? 'text-emerald-700' : 'text-rose-700'}`}>{r.detail}</p>}
              </m.div>
            ))}
        </div>

        <div className="mt-6 flex justify-end gap-2">
          {onRetry && !testing && (
            <Button variant="outline" onClick={onRetry}>
              Test again
            </Button>
          )}
          <Button onClick={() => onOpenChange(false)}>Close</Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
