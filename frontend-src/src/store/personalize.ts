import { create } from 'zustand'
import { useThemeStore } from './theme'
import { IMAGE_CURSOR_IDS } from '@/lib/cursorArt'
import { applyFonts, UI_FONTS, NUM_FONTS } from '@/lib/fonts'
import { isVisualId, type VisualId } from '@/lib/hubLooks'
import { isQuality, type Quality } from '@/lib/quality'

// Per-user look & feel: pointer, accent colour, motion level, tab order, folded sections, dashboard block order.
// Stored in localStorage under the user's id (so two people sharing a browser keep their own choices);
// every control has a Reset in the Personalise panel. Nothing here changes data -- layout and looks only.
export type CursorStyle = string   // 'system' | ring styles below | an image-cursor id from lib/cursorArt.ts
export type AccentName = 'violet' | 'saffron' | 'teal' | 'rose' | 'azure'
export type MotionLevel = 'full' | 'calm' | 'off'
export type FxLevel = 'rich' | 'subtle' | 'off'

export const CURSORS: { id: CursorStyle; label: string; hint: string }[] = [
  { id: 'system', label: 'System arrow', hint: 'Default; always safe' },
  { id: 'halo', label: 'Soft ring', hint: 'Soft glowing ring around the arrow; fills over clickable items' },
  { id: 'brush', label: 'Target outline', hint: 'Dashed circle with a centre dot: shows the size of the area you are about to hit' },
  { id: 'morph', label: 'Adaptive outline', hint: 'The ring reshapes to the button, tab or row under it' },
  { id: 'trail', label: 'Smoothed ring', hint: 'Ring follows with a slight delay; hold Alt for instant' },
  { id: 'precision', label: 'Full-page crosshair', hint: 'Hairlines across the whole page with a live x,y readout' },
]

// light/dark = text-safe accent; fill = background behind white text; glow = page glow rgb
export const ACCENTS: Record<AccentName, { label: string; light: string; lightDark: string; dark: string; darkDark: string; fillL: string; fillD: string; from: string; to: string; glow: string }> = {
  violet:  { label: 'Violet',  light: '#7c3aed', lightDark: '#6d28d9', dark: '#a78bfa', darkDark: '#8b5cf6', fillL: '124 58 237', fillD: '109 40 217', from: '#6d28d9', to: '#be185d', glow: '124, 58, 237' },
  saffron: { label: 'Saffron', light: '#9a5b00', lightDark: '#7c4a00', dark: '#f0a93b', darkDark: '#d98e1f', fillL: '154 91 0', fillD: '154 91 0', from: '#9a5b00', to: '#b45309', glow: '240, 169, 59' },
  teal:    { label: 'Teal',    light: '#0b7a65', lightDark: '#09604f', dark: '#3fc1a5', darkDark: '#2aa68b', fillL: '11 122 101', fillD: '11 122 101', from: '#0f766e', to: '#0e7490', glow: '63, 193, 165' },
  rose:    { label: 'Rose',    light: '#be123c', lightDark: '#9f1239', dark: '#ff7a8f', darkDark: '#f43f5e', fillL: '190 18 60', fillD: '190 18 60', from: '#be123c', to: '#a21caf', glow: '244, 63, 94' },
  azure:   { label: 'Azure',   light: '#1d5fc4', lightDark: '#174ea3', dark: '#6fb1ff', darkDark: '#4d9bf5', fillL: '29 95 196', fillD: '29 95 196', from: '#1d4ed8', to: '#0369a1', glow: '59, 130, 246' },
}

interface Prefs {
  cursor: CursorStyle
  cursorSize: number                 // 14..96 px, ring styles
  accent: AccentName
  motion: MotionLevel
  fx: FxLevel                        // visual effects: aurora background, glass, glow, card spotlight
  fontUi: string                     // lib/fonts.ts ids ('default' = none)
  fontHead: string
  fontNum: string
  textSize: number                   // percent of the normal size: 90..120
  trail: string                      // pointer-trail effect id (lib/trails.ts): 'off' | ...
  hubLook: VisualId                  // dashboard hub-link element look (lib/hubLooks.ts)
  clickFx: 'on' | 'off'              // little animations when you click with a picture pointer (wand sparkles, rabbit smile, lighter flame ...)
  quality: Quality                   // graphics quality of the 3D scenes: auto (from the GPU) | high | medium | low | flat (2D)
  ambient: 'on' | 'off'              // slowly drifting colour field behind every tab
  tabDelay: number                   // ms the pointer rests on a MAIN tab before it opens (hover to switch)
  subTabDelay: number                // ms for sub-tabs
  tabOrder: string[]
  blockOrder: Record<string, string[]>   // e.g. dashboard -> ['banner','tiles','traffic']
  folds: Record<string, boolean>        // 'tab:Header text' -> folded
}

/** hover-to-switch rest times (30 % longer than the first versions: 220 / 140 ms), and the range the settings allow */
export const TAB_DELAY_DEFAULT = 286
export const SUBTAB_DELAY_DEFAULT = 182
export const DELAY_MIN = 0
export const DELAY_MAX = 1500
const delay = (v: unknown, d: number) => { const n = Number(v); return Number.isFinite(n) && v !== null && v !== '' ? Math.min(DELAY_MAX, Math.max(DELAY_MIN, Math.round(n))) : d }

const DEFAULTS: Prefs = { cursor: 'system', cursorSize: 44, accent: 'violet', motion: 'full', fx: 'rich', fontUi: 'default', fontHead: 'default', fontNum: 'default', textSize: 100, trail: 'off', hubLook: 'systems', quality: 'auto', clickFx: 'on', ambient: 'on', tabDelay: TAB_DELAY_DEFAULT, subTabDelay: SUBTAB_DELAY_DEFAULT, tabOrder: [], blockOrder: {}, folds: {} }

let uid = 'anon'
const keyOf = () => `marketSimPersonalize_v1:${uid}`

function load(): Prefs {
  try {
    const p = JSON.parse(localStorage.getItem(keyOf()) || '{}')
    return {
      cursor: CURSORS.some((c) => c.id === p.cursor) || IMAGE_CURSOR_IDS.has(p.cursor) ? p.cursor : DEFAULTS.cursor,
      cursorSize: Math.min(96, Math.max(14, Number(p.cursorSize) || DEFAULTS.cursorSize)),
      accent: p.accent in ACCENTS ? p.accent : DEFAULTS.accent,
      motion: p.motion === 'calm' || p.motion === 'off' ? p.motion : 'full',
      fx: p.fx === 'subtle' || p.fx === 'off' ? p.fx : 'rich',
      fontUi: UI_FONTS.some((f) => f.id === p.fontUi) ? p.fontUi : 'default',
      fontHead: UI_FONTS.some((f) => f.id === p.fontHead) ? p.fontHead : 'default',
      fontNum: NUM_FONTS.some((f) => f.id === p.fontNum) ? p.fontNum : 'default',
      textSize: [90, 100, 110, 120].includes(p.textSize) ? p.textSize : 100,
      trail: typeof p.trail === 'string' ? p.trail : 'off',
      hubLook: isVisualId(p.hubLook) ? p.hubLook : (() => { try { const o = localStorage.getItem('ms.hubVisual'); return isVisualId(o) ? o : 'systems' } catch { return 'systems' } })(),
      clickFx: p.clickFx === 'off' ? 'off' : 'on',
      quality: isQuality(p.quality) ? p.quality : 'auto',
      ambient: p.ambient === 'off' ? 'off' : 'on',
      tabDelay: delay(p.tabDelay, TAB_DELAY_DEFAULT),
      subTabDelay: delay(p.subTabDelay, SUBTAB_DELAY_DEFAULT),
      tabOrder: Array.isArray(p.tabOrder) ? p.tabOrder.filter((x: unknown) => typeof x === 'string') : [],
      blockOrder: p.blockOrder && typeof p.blockOrder === 'object' ? p.blockOrder : {},
      folds: p.folds && typeof p.folds === 'object' ? p.folds : {},
    }
  } catch {
    return { ...DEFAULTS }
  }
}

function applyAccent(name: AccentName) {
  const a = ACCENTS[name]
  let el = document.getElementById('accent-style') as HTMLStyleElement | null
  if (!el) {
    el = document.createElement('style')
    el.id = 'accent-style'
    document.head.appendChild(el)
  }
  // Same specificity as index.css; injected later, so it wins. Violet = the shipped palette, so it needs no override.
  el.textContent = name === 'violet' ? '' : `
:root{--primary:${a.light};--primary-dark:${a.lightDark};--ring:${a.light};--fill-primary:${a.fillL};--accent-from:${a.from};--accent-to:${a.to};--page-glow-1:rgba(${a.glow},.14)}
.dark{--primary:${a.dark};--primary-dark:${a.darkDark};--ring:${a.dark};--fill-primary:${a.fillD};--page-glow-1:rgba(${a.glow},.20)}`
  document.documentElement.dataset.accent = name
}

function applyFx(f: FxLevel) { document.documentElement.dataset.fx = f }
function applyAmbient(a: 'on' | 'off') { document.documentElement.dataset.ambient = a }
function applyAllFonts(p: Prefs) { applyFonts(p.fontUi, p.fontHead, p.fontNum, p.textSize) }

function applyMotion(m: MotionLevel) {
  const el = document.documentElement
  el.classList.toggle('motion-calm', m === 'calm')
  // "off" reuses the app's existing reduce-motion switch (and therefore every place that already honours it)
  const t = useThemeStore.getState()
  if (m === 'off' && !t.reduceMotion) t.setReduceMotion(true)
  if (m !== 'off' && t.reduceMotion && el.dataset.motionOffByPersonalise === '1') t.setReduceMotion(false)
  el.dataset.motionOffByPersonalise = m === 'off' ? '1' : '0'
}

interface PState extends Prefs {
  panelOpen: boolean
  setPanelOpen: (v: boolean) => void
  set: (p: Partial<Prefs>) => void
  setFold: (id: string, folded: boolean) => void
  setBlockOrder: (group: string, order: string[]) => void
  resetLayout: () => void
  resetAll: () => void
  bindUser: (userId: number | string | null) => void
}

export const usePersonalize = create<PState>((set, get) => {
  const save = () => {
    const { cursor, cursorSize, accent, motion, fx, fontUi, fontHead, fontNum, textSize, trail, hubLook, quality, clickFx, ambient, tabDelay, subTabDelay, tabOrder, blockOrder, folds } = get()
    try { localStorage.setItem(keyOf(), JSON.stringify({ cursor, cursorSize, accent, motion, fx, fontUi, fontHead, fontNum, textSize, trail, hubLook, quality, clickFx, ambient, tabDelay, subTabDelay, tabOrder, blockOrder, folds })) } catch { /* private mode */ }
  }
  return {
    ...load(),
    panelOpen: false,
    setPanelOpen: (panelOpen) => set({ panelOpen }),
    set: (p) => {
      set(p)
      if (p.accent) applyAccent(p.accent)
      if (p.motion) applyMotion(p.motion)
      if (p.fx) applyFx(p.fx)
      if (p.ambient) applyAmbient(p.ambient)
      if (p.fontUi || p.fontHead || p.fontNum || p.textSize) applyAllFonts(get())
      save()
    },
    setFold: (id, folded) => { set((s) => ({ folds: { ...s.folds, [id]: folded } })); save() },
    setBlockOrder: (group, order) => { set((s) => ({ blockOrder: { ...s.blockOrder, [group]: order } })); save() },
    resetLayout: () => { set({ tabOrder: [], blockOrder: {}, folds: {} }); save() },
    resetAll: () => { set({ ...DEFAULTS }); applyAccent('violet'); applyMotion('full'); applyFx('rich'); applyAmbient('on'); applyAllFonts({ ...DEFAULTS }); save() },
    bindUser: (userId) => {
      uid = userId == null ? 'anon' : String(userId)
      const p = load()
      set(p)
      applyAccent(p.accent)
      applyMotion(p.motion)
      applyFx(p.fx)
      applyAmbient(p.ambient)
      applyAllFonts(p)
    },
  }
})

applyAccent(usePersonalize.getState().accent)
applyFx(usePersonalize.getState().fx)
applyAmbient(usePersonalize.getState().ambient)
applyAllFonts(usePersonalize.getState())

/** Order `items` by a saved id order; unknown/new ids keep their natural position after the known ones. */
export function sortByOrder<T extends { id: string }>(items: T[], order: string[]): T[] {
  if (!order.length) return items
  const rank = new Map(order.map((id, i) => [id, i]))
  return [...items].sort((a, b) => (rank.get(a.id) ?? 1e6 + items.indexOf(a)) - (rank.get(b.id) ?? 1e6 + items.indexOf(b)))
}
