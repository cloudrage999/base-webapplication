import { useEffect, useLayoutEffect, useMemo, useState } from 'react'
import { X, ChevronLeft, ChevronRight, Compass } from 'lucide-react'
import { useTabsStore, type TabId } from '@/store/tabs'
import { englishText } from '@/lib/i18n'
import { useTourStore } from '@/store/tour'

interface Step { title: string; text: string; sel?: string; find?: RegExp }

// Each tab's tour: where to look (a CSS selector, or a regex over the headings / buttons / labels inside the tab) and ONE short sentence
// on what it is for. Detail lives in tooltips, not here. A step whose target is not on screen (admin-only, collapsed) is shown centred.
const COMMON: Step[] = [
  { sel: '[data-tour="nav"]', title: 'Sections', text: 'Switch between the parts of the app here. Drag a tab, or press Alt+↑/↓, to reorder it.' },
  { sel: '[data-tour="personalise"]', title: 'Personalise and tour', text: 'Colours, pointer, language and the Quick tour of the section you are in all live here. Press ? for the keyboard shortcuts.' },
  { sel: '[data-tour="personalise"]', title: 'Personalise', text: 'Theme, light or dark, effects and density. Choose Flat effects on slow computers.' },
  { sel: '[data-tour="profile"]', title: 'Your profile', text: 'Your name, picture and groups. Same page as Team workspace → Me & settings.' },
]
const TOURS: Partial<Record<TabId, Step[]>> = {
  dashboard: [
    { find: /systems operational|connecting|degraded|outage|healthy/i, title: 'Platform health', text: 'One verdict for everything: green is fine, amber is connecting, red needs you.' },
    { find: /live traffic/i, title: 'Live traffic', text: 'Orders flow left to right, responses come back. A still river means nothing is moving.' },
    { find: /hub link|sender/i, title: 'Link status', text: 'The same health as a list, with the reason when something is down.' },
  ],
  orders: [
    { sel: '[data-tour="status"]', title: 'Connect first', text: 'Orders go through a hub session. Pick your hub and connect; both lights must turn green.' },
    { find: /load file/i, title: 'Load orders', text: 'Choose a text file with one order message per line.' },
    { find: /send/i, title: 'Send', text: 'Send everything or a range. You can stop at any moment.' },
    { find: /order history/i, title: 'History', text: 'Every order and its state. Click a row to inspect the request and responses.' },
  ],
  marketView: [
    { find: /isin|instrument/i, title: 'Pick an instrument', text: 'Type an ISIN and press Load to see its order book.' },
    { find: /order book/i, title: 'Order book', text: 'Sells above, buys below, best prices meet in the middle. Click a row for its database record.' },
    { find: /charts/i, title: 'Charts', text: 'Second tab: liquidity, depth, price history and candles, each in 2D or 3D. History is kept in your browser while the page is open.' },
  ],
  generateOrders: [
    { find: /targets/i, title: 'Build an order set', text: 'Step 1 picks instrument, side and accounts; step 2 sets the fields and generates.' },
    { find: /generate/i, title: 'Generate', text: 'Set how many, press Generate, then download, open in Orders or share the file.' },
    { find: /advanced/i, title: 'Advanced', text: 'Build or read single messages by hand, then send them to the hub.' },
  ],
  scenarios: [
    { sel: '[data-tour="scn-step-1"]', title: 'Record', text: 'Connect a hub, press Record, send orders as usual, then finish: the recording becomes a scenario.' },
    { sel: '[data-tour="scn-step-2"]', title: 'Run again', text: 'Repeat the same orders on the simulator or the real hub.' },
    { sel: '[data-tour="scn-step-3"]', title: 'Compare', text: 'Put two runs side by side to spot a regression.' },
  ],
  team: [
    { find: /overview/i, title: 'Team workspace', text: 'Everything you do with colleagues, in a few sections.' },
    { find: /chat/i, title: 'Chat', text: 'Messages and files for your groups and people.' },
    { find: /group/i, title: 'Groups', text: 'What you share goes to a group; your role decides what you may do.' },
    { find: /library/i, title: 'Library', text: 'Shared files, scenarios and configs. Import them into your own session.' },
    { find: /tasks|discussions/i, title: 'Tasks and discussions', text: 'Hand out work and talk about a scenario or run.' },
    { find: /me & settings|profile/i, title: 'Me & settings', text: 'Your profile, storage use, and backup and restore.' },
  ],
  monitoring: [
    { find: /at a glance|telemetry/i, title: 'At a glance', text: 'The few numbers that matter: delay, rejects and CPU, RAM, disk, Redis. Red means act.' },
    { find: /your hub session/i, title: 'Your session', text: 'Delay and throughput of your own hub session over the last minutes.' },
    { find: /deep dive/i, title: 'Deep dive', text: 'Hub metrics, container table and per-user figures for troubleshooting. Live is enough for daily checks.' },
    { find: /data stores|queues/i, title: 'Services', text: 'Redis, Postgres, Redpanda and the response queue. A growing queue means the app is behind the hub.' },
  ],
  configuration: [
    { find: /hub/i, title: 'Hub', text: 'Address, ports and user names of the sender and receiver sessions.' },
    { find: /system/i, title: 'System settings', text: 'Admin only: limits, polling and captcha. Infrastructure secrets, the next tab, hold the keys and passwords.' },
    { find: /oracle|database/i, title: 'Oracle database', text: 'Used by Market View and the instrument search. Test before you save.' },
  ],
  admin: [{ find: /user/i, title: 'Administration', text: 'Create users, reset passwords, end sessions and tune system limits.' }],
  logs: [{ find: /all severities|auto-refresh/i, title: 'Operation log', text: 'What the app did on your behalf, newest first. Filter by level.' }],
}

function locate(panel: HTMLElement | null, s: Step): HTMLElement | null {
  if (s.sel) return document.querySelector<HTMLElement>(s.sel)
  if (!panel || !s.find) return panel
  const cands = panel.querySelectorAll<HTMLElement>('h1,h2,h3,h4,button,label,legend,[role=tab]')
  for (const el of cands) {
    if (el.offsetParent !== null && s.find.test(englishText(el))) return (el.closest('.card-neo, [class*="rounded-2xl"], [class*="rounded-xl"]') as HTMLElement) ?? el
  }
  // Some screens (the dashboard) label their cards with plain divs/spans rather than headings: look at short text leaves too.
  for (const el of panel.querySelectorAll<HTMLElement>('div,span,p')) {
    if (Array.from(el.children).every((c) => c.tagName.toLowerCase() === 'svg') && el.offsetParent !== null && el.textContent && el.textContent.length < 60 && s.find.test(englishText(el)))
      return (el.closest('.card-neo, [class*="rounded-2xl"], [class*="rounded-xl"]') as HTMLElement) ?? el
  }
  return null
}

export function Tour() {
  const open = useTourStore((s) => s.open)
  const stop = useTourStore((s) => s.stop)
  const tab = useTabsStore((s) => s.activeTab)
  const steps = useMemo(() => [...COMMON, ...(TOURS[tab] ?? [])], [tab])
  const [i, setI] = useState(0)
  const [rect, setRect] = useState<DOMRect | null>(null)
  useEffect(() => { if (open) setI(0) }, [open, tab])
  const step = steps[Math.min(i, steps.length - 1)]

  useLayoutEffect(() => {
    if (!open) return
    const place = () => {
      const el = locate(document.getElementById(`panel-${tab}`), step)
      if (!el) return setRect(null)
      el.scrollIntoView({ block: 'center', behavior: 'smooth' })
      setRect(el.getBoundingClientRect())
    }
    place()
    const t = window.setTimeout(place, 350)   // after the smooth scroll settles
    window.addEventListener('resize', place)
    return () => { window.clearTimeout(t); window.removeEventListener('resize', place) }
  }, [open, step, tab])

  useEffect(() => {
    if (!open) return
    const k = (e: KeyboardEvent) => {
      if (e.key === 'Escape') stop()
      else if (e.key === 'ArrowRight' || e.key === 'Enter') setI((v) => Math.min(steps.length - 1, v + 1))
      else if (e.key === 'ArrowLeft') setI((v) => Math.max(0, v - 1))
    }
    window.addEventListener('keydown', k)
    return () => window.removeEventListener('keydown', k)
  }, [open, steps.length, stop])

  if (!open) return null
  const last = i >= steps.length - 1
  const pad = 6
  const vw = window.innerWidth, vh = window.innerHeight
  const cardW = Math.min(340, vw - 24)
  let left = vw / 2 - cardW / 2, top = vh / 2 - 90
  if (rect) {
    left = Math.max(12, Math.min(vw - cardW - 12, rect.left))
    top = rect.bottom + 14 + 170 < vh ? rect.bottom + 14 : Math.max(12, Math.min(rect.top - 14 - 170, vh - 200))
    // a tall target (the section bar) or a wide one that fills the screen: put the card beside / inside it instead of over it
    if (rect.height > vh * 0.6 && rect.width < vw * 0.3) {
      top = 90
      left = rect.left > vw / 2 ? Math.max(12, rect.left - cardW - 16) : Math.min(vw - cardW - 12, rect.right + 16)
    } else if (rect.height > vh * 0.5) { top = Math.min(vh - 200, rect.top + 90); left = vw / 2 - cardW / 2 }
  }
  return (
    <div className="fixed inset-0 z-[100]" role="dialog" aria-modal="true" aria-label="Quick tour">
      {rect ? (
        <div aria-hidden className="pointer-events-none fixed rounded-xl ring-2 ring-primary transition-all duration-300" style={{ left: rect.left - pad, top: rect.top - pad, width: rect.width + pad * 2, height: rect.height + pad * 2, boxShadow: '0 0 0 9999px rgba(6,4,18,.62)' }} />
      ) : <div aria-hidden className="fixed inset-0 bg-[rgba(6,4,18,.62)]" />}
      <div className="fixed rounded-2xl border border-border bg-surface p-4 shadow-glow-lg" style={{ left, top, width: cardW }}>
        <div className="mb-1 flex items-center gap-2">
          <Compass className="h-4 w-4 text-primary" aria-hidden />
          <h2 className="text-sm font-extrabold text-gray-900">{step.title}</h2>
          <button type="button" onClick={stop} className="ms-auto rounded-md p-1 text-gray-500 hover:bg-muted hover:text-gray-900" aria-label="End the tour"><X className="h-4 w-4" /></button>
        </div>
        <div className="max-h-[48vh] space-y-2 overflow-y-auto pe-1">
          <p className="text-sm text-gray-700">{step.text}</p>
        </div>
        <div className="mt-3 flex items-center gap-2">
          <span dir="ltr" className="text-[11px] tabular-nums text-gray-500">{i + 1} / {steps.length}</span>
          <button type="button" disabled={i === 0} onClick={() => setI(i - 1)} className="ms-auto flex items-center gap-1 rounded-lg border border-border px-2.5 py-1 text-xs font-semibold text-gray-700 hover:bg-muted disabled:opacity-40"><ChevronLeft className="h-3 w-3" />Back</button>
          <button type="button" onClick={() => (last ? stop() : setI(i + 1))} className="flex items-center gap-1 rounded-lg bg-fill-primary px-3 py-1 text-xs font-bold text-white hover:opacity-90">{last ? 'Done' : 'Next'}{!last && <ChevronRight className="h-3 w-3" />}</button>
        </div>
      </div>
    </div>
  )
}
