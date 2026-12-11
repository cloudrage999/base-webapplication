import type { ReactNode } from 'react'
import { Info } from 'lucide-react'
import { NoTip as Tooltip } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'

/** Hand-drawn clapperboard: the hinged top bar claps open and shut now and then (still with "reduce motion"). */
export function Clapper({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 120 110" className={cn('overflow-visible', className)} aria-hidden>
      <defs>
        <linearGradient id="cl-body" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor="#2a1655" /><stop offset="1" stopColor="#0f0a24" /></linearGradient>
        <linearGradient id="cl-bar" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stopColor="var(--accent-from, #6d28d9)" /><stop offset="1" stopColor="var(--accent-to, #c026d3)" /></linearGradient>
        <filter id="cl-glow"><feGaussianBlur stdDeviation="5" /></filter>
      </defs>
      <ellipse cx="60" cy="98" rx="46" ry="7" fill="#7c3aed" opacity=".25" filter="url(#cl-glow)" />
      <rect x="10" y="38" width="100" height="58" rx="8" fill="url(#cl-body)" stroke="rgba(255,255,255,.25)" />
      <g stroke="rgba(255,255,255,.35)" strokeWidth="1.4" fill="none"><path d="M22 58h76M22 72h56M22 86h40" strokeLinecap="round" /></g>
      <circle cx="94" cy="80" r="9" fill="none" stroke="#fb7185" strokeWidth="2" /><circle cx="94" cy="80" r="3.5" fill="#fb7185" />
      <g className="scn-clapper-top">
        <rect x="10" y="22" width="100" height="17" rx="5" fill="url(#cl-bar)" />
        {[18, 38, 58, 78, 98].map((x) => <path key={x} d={`M${x} 22l-9 17h9l9-17z`} fill="rgba(255,255,255,.88)" opacity=".92" />)}
      </g>
      <rect x="10" y="38" width="100" height="5" fill="rgba(255,255,255,.18)" />
      <g fill="#fde68a"><path d="M104 8l2 6 6 2-6 2-2 6-2-6-6-2 6-2z" className="scn-float" /><circle cx="14" cy="14" r="2.2" opacity=".8" /></g>
    </svg>
  )
}

/** A film reel (decoration, and the picture of the empty scenario list). */
export function Reel({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" className={cn('scn-reel', className)} aria-hidden>
      <circle cx="50" cy="50" r="46" fill="none" stroke="currentColor" strokeWidth="3" />
      <circle cx="50" cy="50" r="9" fill="currentColor" />
      {[0, 60, 120, 180, 240, 300].map((a) => <circle key={a} cx={50 + 27 * Math.cos((a * Math.PI) / 180)} cy={50 + 27 * Math.sin((a * Math.PI) / 180)} r="9.5" fill="none" stroke="currentColor" strokeWidth="3" />)}
    </svg>
  )
}

/** A movie camera: the picture of the empty right-hand panel. */
export function Camera({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 120 110" className={cn('overflow-visible', className)} aria-hidden>
      <ellipse cx="60" cy="100" rx="42" ry="6" fill="#0ea5e9" opacity=".22" />
      <circle cx="38" cy="30" r="20" fill="#0c4a6e" stroke="rgba(255,255,255,.3)" /><circle cx="38" cy="30" r="8" fill="none" stroke="#7dd3fc" strokeWidth="2.5" />
      <circle cx="80" cy="30" r="16" fill="#0c4a6e" stroke="rgba(255,255,255,.3)" /><circle cx="80" cy="30" r="6" fill="none" stroke="#7dd3fc" strokeWidth="2.5" />
      <rect x="12" y="48" width="70" height="42" rx="9" fill="#0f172a" stroke="rgba(255,255,255,.28)" />
      <path d="M84 62l24-12v38L84 76z" fill="#0ea5e9" /><circle cx="28" cy="62" r="4" fill="#fb7185" />
      <path d="M22 78h46" stroke="rgba(255,255,255,.35)" strokeWidth="2" strokeLinecap="round" />
    </svg>
  )
}

/** A strip of film frames with a play button: the picture of a pane that waits for its first run. */
export function FilmStrip({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 120 110" className={cn('overflow-visible', className)} aria-hidden>
      <ellipse cx="60" cy="100" rx="46" ry="6" fill="#10b981" opacity=".22" />
      <g transform="rotate(-8 60 55)">
        <rect x="8" y="26" width="104" height="56" rx="6" fill="#0f172a" stroke="rgba(255,255,255,.28)" />
        {[16, 34, 52, 70, 88].map((x) => <g key={x}><rect x={x} y="30" width="9" height="6" rx="1.5" fill="#34d399" opacity=".8" /><rect x={x} y="72" width="9" height="6" rx="1.5" fill="#34d399" opacity=".8" /></g>)}
        <rect x="16" y="42" width="88" height="28" rx="3" fill="#065f46" />
        <path d="M54 48l18 8-18 8z" fill="#ecfdf5" />
      </g>
    </svg>
  )
}

export interface StudioStat { label: string; value: ReactNode; tone?: 'default' | 'good' | 'warn' | 'bad' }
const TONE = { default: 'text-gray-900', good: 'text-success', warn: 'text-warning', bad: 'text-danger' }

/** The cinematic header of the Scenarios tab: a film strip on top, aurora colours, the clapperboard, a serif title with an italic accent,
 *  ticket-shaped stats and the main actions.  Same inputs as PageHero, so every feature behind it stays where it was. */
export function StudioHero({ title, accent, subtitle, stats, actions, children }: { title: string; accent: string; subtitle: ReactNode; stats?: StudioStat[]; actions?: ReactNode; children?: ReactNode }) {
  return (
    <section className="scn-hero hero-card">
      <div className="scn-strip" aria-hidden />
      <span aria-hidden className="scn-grain" />
      <Reel className="pointer-events-none absolute -end-14 top-16 h-48 w-48 text-primary opacity-[0.09]" />
      <Reel className="pointer-events-none absolute start-[44%] -bottom-20 h-40 w-40 text-fuchsia-500 opacity-[0.08]" />
      <div className="relative px-6 pb-6 pt-5">
        <div className="flex flex-wrap items-center gap-5">
          <Clapper className="h-24 w-28 shrink-0 drop-shadow-[0_12px_22px_rgba(124,58,237,.45)]" />
          <div className="min-w-0 flex-1">
            <div className="text-[11px] font-bold uppercase tracking-[0.28em] text-primary/80">Record · Replay · Compare</div>
            <h2 className="scn-title mt-0.5 flex items-center gap-2 text-4xl font-bold leading-tight text-gray-900">
              {title} <em>{accent}</em>
            </h2>
            <p className="mt-1 max-w-2xl text-sm text-gray-600">{subtitle}</p>
          </div>
          {actions && <div className="flex flex-wrap items-center gap-2 self-start">{actions}</div>}
        </div>
        {stats && stats.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-3">
            {stats.map((s) => (
              <div key={s.label} className="scn-ticket">
                <div className="text-[10px] font-bold uppercase tracking-[0.18em] text-gray-500">{s.label}</div>
                <div className={cn('num text-lg font-extrabold leading-tight', TONE[s.tone ?? 'default'])}>{s.value}</div>
              </div>
            ))}
          </div>
        )}
        {children && <div className="mt-5">{children}</div>}
      </div>
      <div className="scn-strip thin" aria-hidden />
    </section>
  )
}

/** One storyboard frame (step) with viewfinder corners; the three are joined by a dashed, flowing arrow. */
export function Frame({ n, title, hue, icon, text, compact }: { n: number; title: string; hue: string; icon: ReactNode; text: string; compact?: boolean }) {
  if (compact) return (
    <Tooltip content={text}><div data-tour={`scn-step-${n}`} tabIndex={0} className="flex min-w-0 items-center gap-2 rounded-full border border-border bg-surface/70 py-0.5 pe-3 ps-0.5 text-xs font-bold" style={{ borderColor: `color-mix(in srgb, ${hue} 45%, var(--border))` }}>
      <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-white [&>svg]:h-3.5 [&>svg]:w-3.5" style={{ background: hue }}>{icon}</span><span style={{ color: hue }}>{n}</span><span className="truncate text-gray-800">{title}</span></div></Tooltip>)
  return (
    <Tooltip content={text}>
      <div data-tour={`scn-step-${n}`} tabIndex={0} className="scn-frame flex min-w-0 flex-1 items-center gap-3 px-4 py-3" style={{ ['--frame' as string]: hue }}>
        <i /><i /><i /><i />
        <span className="relative flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-white shadow-lg" style={{ background: `linear-gradient(135deg, ${hue}, color-mix(in srgb, ${hue} 55%, #fff))` }}>{icon}</span>
        <div className="min-w-0">
          <div className="text-[10px] font-bold uppercase tracking-[0.25em]" style={{ color: hue }}>Scene {n}</div>
          <div className="scn-title text-xl font-bold leading-tight text-gray-900">{title}</div>
        </div>
      </div>
    </Tooltip>
  )
}

export function FlowArrow() {
  return (
    <svg viewBox="0 0 48 16" className="scn-flow hidden h-4 w-10 shrink-0 text-primary/60 sm:block rtl:-scale-x-100" aria-hidden>
      <path d="M2 8h38" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" /><path d="M36 3l8 5-8 5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ strokeDasharray: 'none', animation: 'none' }} />
    </svg>
  )
}

/** A stable colour for a scenario poster, taken from its name. */
export const posterHue = (name: string) => {
  let h = 0
  for (const ch of name) h = (h * 31 + ch.charCodeAt(0)) % 360
  return `hsl(${h} 72% 52%)`
}

/** One slim row for the Scenarios page: clapper + title (explanation in a tooltip) and, in the same row, the three steps. */
export function StudioBar({ subtitle, children }: { subtitle: ReactNode; children?: ReactNode }) {
  return (
    <section className="scn-hero hero-card">
      <div className="scn-strip thin" aria-hidden />
      <span aria-hidden className="scn-grain" />
      <div className="relative px-3 py-1.5">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-1.5 lg:grid lg:grid-cols-[1fr_auto_1fr]">
          <div className="flex shrink-0 items-center gap-2">
            <Clapper className="h-8 w-9 shrink-0 drop-shadow-[0_6px_10px_rgba(124,58,237,.45)]" />
            <h2 className="scn-title flex items-center gap-1.5 whitespace-nowrap text-xl font-bold leading-tight text-gray-900">
              Design <em>Scenarios</em>
            </h2>
          </div>
          {children && <div className="flex min-w-0 flex-1 flex-wrap items-center justify-center gap-2 lg:col-start-2 lg:flex-none">{children}</div>}
        </div>
      </div>
    </section>
  )
}
