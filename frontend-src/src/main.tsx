import React from 'react'
import ReactDOM from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import { Toaster, toast } from 'sonner'
import type { ReactNode } from 'react'
import { Notice } from '@/components/ui/notice'
import { LazyMotion } from 'motion/react'
import App from './App'
import { initTableFx } from '@/lib/tableFx'
import { initFrameGuard } from '@/lib/frameGuard'
import { queryClient } from '@/lib/queryClient'
import { TooltipProvider } from '@/components/ui/tooltip'
// Fonts at start-up: only what the default look uses (Manrope text, Sora headings, JetBrains Mono numbers, Vazirmatn for Persian).
// The other Personalise fonts are loaded on demand by lib/fonts.ts (ensureFont), so their @font-face rules are not in the first CSS.
import '@fontsource-variable/manrope'
import '@fontsource-variable/sora'
import '@fontsource-variable/jetbrains-mono'
import '@fontsource-variable/vazirmatn'
import { initLang, useLang } from '@/lib/i18n'
import './index.css'

// Port of main.js's global error handler (log-only, same as before).
window.addEventListener('error', (event) => {
  console.error('❌ Global error:', event.error)
})

initLang()

// Pop-ups: every toast.success/.info/.warning/.error is drawn by <Notice> (a coloured icon chip, title, detail, optional action, a bar that
// runs down with the time left). The same message never stacks (it refreshes in place), at most three are visible, success/info leave by
// themselves after ~4 s (warnings 6 s, errors 8 s) and the stack sits in the bottom corner, above the chat button, so it never covers the
// top bar (the Record / Stop button, the profile and sign-out buttons). "Title: detail" messages are split into a bold title and a detail line.
const NOTICE_MS = { success: 4000, info: 4500, warning: 6000, error: 8000 } as const
const splitMsg = (m: string): [string, string | undefined] => {
  if (m.length < 48) return [m, undefined]
  const i = m.search(/(: | — | - )/)
  return i > 3 && i < 60 ? [m.slice(0, i), m.slice(i).replace(/^(: | — | - )/, '')] : [m, undefined]
}
type NoticeOpts = { description?: unknown; action?: { label: string; onClick: () => void }; duration?: number; id?: string | number }
for (const k of ['success', 'info', 'warning', 'error'] as const) {
  ;(toast as unknown as Record<string, unknown>)[k] = (m: unknown, o: NoticeOpts = {}) => {
    const [title, detail] = typeof m === 'string' && o.description === undefined ? splitMsg(m) : [m as ReactNode, o.description as ReactNode]
    const duration = o.duration ?? NOTICE_MS[k]
    const id = o.id ?? (typeof m === 'string' ? `${k}:${m}` : undefined)
    return toast.custom((tid) => <Notice kind={k} title={title as ReactNode} description={detail as ReactNode} action={o.action} duration={duration} onClose={() => toast.dismiss(tid)} />, { id, duration })
  }
}

function LocalToaster() {
  const fa = useLang((s) => s.lang === 'fa')
  return <Toaster visibleToasts={3} gap={10} offset={{ bottom: 92, right: 16, left: 16 }} position={fa ? 'bottom-left' : 'bottom-right'} />
}

initTableFx()
initFrameGuard()
ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <TooltipProvider delayDuration={200}>
        {/* domAnimation (no drag/layout) instead of the full motion bundle */}
        <LazyMotion features={() => import('./motionFeatures').then((mod) => mod.default)} strict>
          <App />
        </LazyMotion>
        {/* Replaces window.alert(...) from the old ui-modals.js override --
            same "fire and forget" call shape (toast.success/.error/.info)
            used from anywhere in the app. */}
        <LocalToaster />
      </TooltipProvider>
    </QueryClientProvider>
  </React.StrictMode>,
)

// Download the chosen 3D dashboard look while idle (the login page is still showing), so the gadget does not wait for it after sign-in.
{
  const idle: (f: () => void) => void = (window as unknown as { requestIdleCallback?: (f: () => void, o?: { timeout: number }) => void }).requestIdleCallback
    ? (f) => (window as unknown as { requestIdleCallback: (f: () => void, o?: { timeout: number }) => void }).requestIdleCallback(f, { timeout: 300 }) : (f) => { window.setTimeout(f, 100) }
  idle(() => { void import('@/features/dashboard/preloadHub').then((m) => m.preloadHub()).catch(() => undefined) })
}
