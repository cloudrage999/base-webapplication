import { create } from 'zustand'

// Theme + density + motion preferences. Applied as classes on <html>:
//   .dark            -> dark tokens (index.css)
//   .density-compact -> tighter card padding
//   .reduce-motion   -> in-app "reduce motion" (the OS setting is honoured too)
// "system" follows prefers-color-scheme live. The first paint is handled by
// the inline script in index.html (no light flash on a dark machine).
export type ThemeChoice = 'system' | 'light' | 'dark'

import { skinById, skinUi, installSkinStyles } from '@/lib/skins'

const KEY = 'marketSimTheme_v1'

interface Prefs {
  theme: ThemeChoice
  skin: string                       // '' = none; otherwise an id from lib/skins.ts (forces its light/dark)
  compact: boolean
  reduceMotion: boolean
}

function load(): Prefs {
  try {
    const p = JSON.parse(localStorage.getItem(KEY) || '{}')
    const sk = skinById(p.skin)
    // Before themes had both modes a skin implied its own mode: keep exactly that look for people who already chose one.
    const legacy = sk && p.theme !== 'light' && p.theme !== 'dark' && !p.v2 ? (sk.dark ? 'dark' : 'light') : null
    return {
      theme: legacy ?? (p.theme === 'light' || p.theme === 'dark' ? p.theme : 'system'),
      skin: sk ? p.skin : '',
      compact: !!p.compact,
      reduceMotion: !!p.reduceMotion,
    }
  } catch {
    return { theme: 'system', skin: '', compact: false, reduceMotion: false }
  }
}

const mq = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia('(prefers-color-scheme: dark)') : null

export function resolvedIsDark(theme: ThemeChoice, _skin = ''): boolean {
  return theme === 'dark' || (theme === 'system' && !!mq?.matches)
}

let forced: boolean | null = null    // login screen: always the dark design, whatever the user chose for the app
export function forceMode(dark: boolean | null) { forced = dark; apply(useThemeStore.getState()) }

function apply(p: Prefs) {
  const el = document.documentElement
  installSkinStyles()
  const dark = forced ?? resolvedIsDark(p.theme, p.skin)
  if (p.skin && forced === null) { el.dataset.skin = p.skin; el.dataset.skinMode = dark ? 'dark' : 'light'; el.dataset.skinTex = skinById(p.skin)?.tex ?? 'dots'; const u = skinUi(p.skin); if (u) { el.dataset.sPill = u.pill; el.dataset.sCard = u.card; el.dataset.sNav = u.nav; el.dataset.sBtn = u.btn } }
  else { delete el.dataset.skin; delete el.dataset.skinMode; delete el.dataset.skinTex; delete el.dataset.sPill; delete el.dataset.sCard; delete el.dataset.sNav; delete el.dataset.sBtn }
  el.classList.toggle('dark', dark)
  el.classList.toggle('density-compact', p.compact)
  el.classList.toggle('reduce-motion', p.reduceMotion)
}

interface ThemeState extends Prefs {
  isDark: boolean
  setTheme: (t: ThemeChoice) => void
  setSkin: (id: string) => void
  cycleTheme: () => void
  setCompact: (v: boolean) => void
  setReduceMotion: (v: boolean) => void
}

const initial = load()

export const useThemeStore = create<ThemeState>((set, get) => {
  const persist = () => {
    const { theme, skin, compact, reduceMotion } = get()
    try {
      localStorage.setItem(KEY, JSON.stringify({ v2: 1, theme, skin, compact, reduceMotion, dark: resolvedIsDark(theme, skin) }))
    } catch {
      /* private mode -- the choice just won't survive a reload */
    }
  }
  const update = (patch: Partial<Prefs>) => {
    const next = { ...get(), ...patch }
    apply(next)
    set({ ...patch, isDark: resolvedIsDark(next.theme, next.skin) })
    persist()
  }
  return {
    ...initial,
    isDark: resolvedIsDark(initial.theme, initial.skin),
    setTheme: (theme) => update({ theme }),                 // Auto / Light / Dark applies to the default look and to every colour theme
    setSkin: (skin) => update({ skin }),
    cycleTheme: () => update({ theme: get().theme === 'system' ? 'light' : get().theme === 'light' ? 'dark' : 'system' }),
    setCompact: (compact) => update({ compact }),
    setReduceMotion: (reduceMotion) => update({ reduceMotion }),
  }
})

apply(initial)
mq?.addEventListener?.('change', () => {
  const { theme } = useThemeStore.getState()
  if (theme === 'system') {
    apply(useThemeStore.getState())
    useThemeStore.setState({ isDark: resolvedIsDark('system') })
  }
})
