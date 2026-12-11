import { useLang } from '@/lib/i18n'
import { Fragment, useEffect, useState } from 'react'
import { Check, Compass, Languages, MousePointer2, Monitor, Moon, Palette, RotateCcw, Sparkles, Sun, Wand2, type LucideIcon } from 'lucide-react'
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { SlidingTabs } from '@/components/ui/SlidingTabs'
import { usePersonalize, CURSORS, ACCENTS, DELAY_MAX, TAB_DELAY_DEFAULT, SUBTAB_DELAY_DEFAULT, type AccentName, type MotionLevel, type FxLevel } from '@/store/personalize'
import { useThemeStore, type ThemeChoice } from '@/store/theme'
import { useTourStore } from '@/store/tour'
import { SKINS, skinVariant } from '@/lib/skins'
import { UI_FONTS, NUM_FONTS, TEXT_SIZES, loadAllFonts } from '@/lib/fonts'
import { TRAILS } from '@/lib/trails'
import { IMAGE_CURSORS, cursorPreviewUrl } from '@/lib/cursorArt'
import { VISUALS } from '@/lib/hubLooks'
import { preloadAllHubs, preloadHub } from '@/features/dashboard/preloadHub'
import { QUALITIES, gpuInfo, resolveTier } from '@/lib/quality'
import { cn } from '@/lib/utils'

/** A titled card inside a page of the panel. */
function Block({ title, children }: { title: string; desc?: string; children: React.ReactNode }) {
  return (
    <section className="rounded-2xl border-2 border-gray-300 bg-surface p-5 shadow-md">
      <h3 className="flex items-center gap-2 border-s-4 border-primary ps-3 text-base font-extrabold text-gray-900">{title}</h3>
      <div className="mt-3">{children}</div>
    </section>
  )
}
const Label = ({ children }: { children: React.ReactNode }) => <div className="mb-2 mt-4 inline-block rounded-md bg-primary/15 px-2.5 py-1 text-xs font-extrabold uppercase tracking-wider text-primary first:mt-0">{children}</div>

const MODES: { id: ThemeChoice; label: string; Icon: typeof Sun; tip: string }[] = [
  { id: 'system', label: 'Auto', Icon: Monitor, tip: 'Follow your operating system (light by day, dark by night)' },
  { id: 'light', label: 'Light', Icon: Sun, tip: 'Bright vibrant palette' },
  { id: 'dark', label: 'Dark', Icon: Moon, tip: 'Dark palette, easy on the eyes' },
]
type PageId = 'look' | 'pointer' | 'general'
const PAGES: { id: PageId; label: string; Icon: LucideIcon }[] = [
  { id: 'look', label: 'Look', Icon: Palette },
  { id: 'pointer', label: 'Pointer', Icon: MousePointer2 },
  { id: 'general', label: 'General', Icon: Wand2 },
]
const LOOK_DOT: Record<string, string> = { systems: '#38bdf8', cosmos: '#7c6cff', frozen: '#7dd3fc', lava: '#f97316', magic: '#a78bfa', poison: '#84cc16', forest: '#22c55e', desert: '#f59e0b', sea: '#06b6d4' }

export function PersonalizePanel() {
  const p = usePersonalize()
  const theme = useThemeStore()
  const lang = useLang((st) => st.lang)
  const setLang = useLang((st) => st.setLang)
  const [page, setPage] = useState<PageId>(() => { try { const v = sessionStorage.getItem('pzPage'); return v === 'look' || v === 'pointer' || v === 'general' ? v : 'look' } catch { return 'look' } })
  const go = (id: PageId) => { setPage(id); try { sessionStorage.setItem('pzPage', id) } catch { /* private mode */ } }
  const fxs: { id: FxLevel; label: string; hint: string }[] = [{ id: 'rich', label: 'Rich', hint: 'Aurora background, glow, glass, card spotlight' }, { id: 'subtle', label: 'Subtle', hint: 'Static glow only' }, { id: 'off', label: 'Flat', hint: 'No glow or glass: the lightest and most readable' }]
  const motions: { id: MotionLevel; label: string; hint: string }[] = [{ id: 'full', label: 'Full', hint: 'All animations' }, { id: 'calm', label: 'Calm', hint: 'Shorter, gentler animations' }, { id: 'off', label: 'Off', hint: 'No animations at all' }]
  const pick = (active: boolean) => cn('inline-flex grow items-center justify-center gap-1.5 rounded-lg border-2 px-3.5 py-2 text-sm font-semibold transition-colors', active ? 'border-primary bg-fill-primary font-bold text-white shadow-md' : 'border-gray-300 bg-surface text-gray-800 hover:border-primary hover:bg-primary/10')
  const accentColour = theme.isDark ? ACCENTS[p.accent].dark : ACCENTS[p.accent].light
  const cur = PAGES.find((x) => x.id === page) ?? PAGES[0]
  useEffect(() => { if (p.panelOpen) preloadAllHubs() }, [p.panelOpen])
  useEffect(() => { if (p.panelOpen) void loadAllFonts() }, [p.panelOpen])          // font previews: only when the panel is open
  return (
    <Dialog open={p.panelOpen} onOpenChange={p.setPanelOpen}>
      <DialogContent className="max-w-4xl" aria-describedby={undefined}>
        <DialogHeader>
          <Sparkles className="h-5 w-5 text-primary" aria-hidden />
          <DialogTitle>Personalise</DialogTitle>
        </DialogHeader>
        <div className="flex flex-col gap-4 sm:flex-row">
          <div className="shrink-0 sm:w-48">
            <SlidingTabs<PageId> idPrefix="pz" ariaLabel="Personalise sections" value={page} onChange={go} vertical className="w-full"
              tabs={PAGES.map(({ id, label, Icon }) => ({ id, label, icon: Icon }))} />
          </div>
          <div className="min-w-0 flex-1">
            <div className="mb-3 flex items-center gap-2"><cur.Icon className="h-5 w-5 text-primary" aria-hidden /><h2 className="text-base font-extrabold text-gray-900">{cur.label}</h2></div>
            <div className="max-h-[62vh] space-y-4 overflow-y-auto pe-1">

              {page === 'look' && (<>
                <Block title="Colour mode" desc="Auto follows your operating system. Status colours (green, amber, red) never change.">
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Colour mode">
                    {MODES.map(({ id, label, Icon, tip }) => {
                      const on = theme.theme === id
                      return <Fragment key={id}><button type="button" role="radio" aria-checked={on} onClick={() => theme.setTheme(id)} className={pick(on)}><Icon className="h-3.5 w-3.5" aria-hidden />{label}</button></Fragment>
                    })}
                  </div>
                </Block>
                <Block title="Colour theme" desc="The first tile, Default, is the original look.">
                  <div className="grid grid-cols-3 gap-2.5 sm:grid-cols-4" role="radiogroup" aria-label="Colour theme">
                    <button type="button" role="radio" aria-checked={!theme.skin} onClick={() => theme.setSkin('')}
                      className={cn('overflow-hidden rounded-xl border-2 text-start text-xs font-bold transition-transform', !theme.skin ? 'border-primary ring-4 ring-primary/40' : 'border-gray-300')}>
                      <span className="block h-10" style={{ background: 'linear-gradient(135deg, #0f0a24 0 38%, #7c3aed 38% 70%, #db2777 70%)' }} aria-hidden />
                      <span className="flex items-center gap-1 px-2 py-1.5"><span aria-hidden>⭐</span><span className="truncate">Default</span>{!theme.skin && <Check className="ms-auto h-3 w-3 text-primary" aria-hidden />}</span>
                    </button>
                    {SKINS.map((s0) => {
                      const s = skinVariant(s0, theme.isDark)
                      return (
                        <Fragment key={s0.id}>
                          <button type="button" role="radio" aria-checked={theme.skin === s0.id} onClick={() => theme.setSkin(s0.id)}
                            className={cn('overflow-hidden rounded-xl border-2 text-start text-xs font-bold transition-transform', theme.skin === s0.id ? 'border-primary ring-4 ring-primary/40' : 'border-gray-300')}>
                            <span className="block h-10" style={{ background: `linear-gradient(135deg, ${s.bg} 0 38%, ${s.from} 38% 70%, ${s.to} 70%)` }} aria-hidden />
                            <span className="flex items-center gap-1 px-2 py-1.5"><span aria-hidden>{s0.emoji}</span><span className="truncate">{s0.label}</span>{theme.skin === s0.id && <Check className="ms-auto h-3 w-3 text-primary" aria-hidden />}</span>
                          </button>
                        </Fragment>
                      )
                    })}
                  </div>
                </Block>
                <Block title="Accent colour" desc="The highlight colour of buttons, links and pointers in the Default look (a colour theme brings its own).">
                  <div className="flex flex-wrap justify-between gap-2.5" role="radiogroup" aria-label="Accent colour">
                    {(Object.keys(ACCENTS) as AccentName[]).map((a) => (
                      <Fragment key={a}><button type="button" role="radio" aria-checked={p.accent === a} aria-label={ACCENTS[a].label} onClick={() => p.set({ accent: a })}
                        className={cn('h-11 w-11 rounded-full border-2 transition-transform hover:scale-110', p.accent === a ? 'border-gray-900 ring-4 ring-offset-2 ring-primary/50' : 'border-gray-300')}
                        style={{ background: `linear-gradient(135deg, ${ACCENTS[a].from}, ${ACCENTS[a].to})` }} /></Fragment>
                    ))}
                  </div>
                </Block>
                <Block title="Fonts" desc="Typeface for the interface, headings and numbers (prices, counts, tables), plus the overall text size. All fonts are bundled, so they also work offline.">
                  {([['Interface', 'fontUi', UI_FONTS], ['Headings', 'fontHead', UI_FONTS], ['Numbers', 'fontNum', NUM_FONTS]] as const).map(([label, key, list]) => (
                    <div key={key} className="mt-3 rounded-xl border-2 border-gray-300 bg-muted/40 p-3.5 first:mt-0">
                      <Label>{label}</Label>
                      <div role="radiogroup" aria-label={`${label} font`}>
                        {Array.from(new Set(list.map((f) => f.group ?? ''))).map((g) => (
                          <div key={g} className="mb-2.5 flex flex-wrap items-center gap-2 last:mb-0">
                            {g && <span className="w-28 shrink-0 text-[11px] font-bold uppercase tracking-wide text-gray-600">{g}</span>}
                            {list.filter((f) => (f.group ?? '') === g).map((f) => (
                              <Fragment key={f.id}>
                                <button type="button" role="radio" aria-checked={p[key] === f.id} onClick={() => p.set({ [key]: f.id })} className={pick(p[key] === f.id)} style={f.stack ? { fontFamily: f.stack } : undefined}>{f.label}</button>
                              </Fragment>
                            ))}
                          </div>
                        ))}
                      </div>
                    </div>
                  ))}
                  <Label>Text size</Label>
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Text size">
                    {TEXT_SIZES.map((z) => <button key={z} type="button" role="radio" aria-checked={p.textSize === z} onClick={() => p.set({ textSize: z })} className={pick(p.textSize === z)}>{z}%</button>)}
                  </div>
                  <div className="num mt-4 rounded-xl border-2 border-dashed border-primary bg-primary/5 px-4 py-3 text-base text-gray-900"><span className="font-semibold">Preview</span> &nbsp;Order 0001 · BUY 12,500 @ 1,234.56 · 1,000,000 orders</div>
                </Block>
              </>)}

              {page === 'pointer' && (<>
                <Block title="Pointer style" desc="Ring styles follow the mouse and morph over buttons; picture pointers are real cursor images (no lag). Text fields always keep the normal I-beam. Hold Alt to make lagging pointers instant. Off on touch screens and in high-contrast mode.">
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Pointer style">
                    {CURSORS.map((c) => (
                      <Fragment key={c.id}><button type="button" role="radio" aria-checked={p.cursor === c.id} onClick={() => p.set({ cursor: c.id })} className={pick(p.cursor === c.id)}>{c.label}</button></Fragment>
                    ))}
                  </div>
                  <Label>Picture pointers</Label>
                  <div className="grid grid-cols-4 gap-3 sm:grid-cols-6" role="radiogroup" aria-label="Picture pointers">
                    {IMAGE_CURSORS.map((c) => (
                      <Fragment key={c.id}>
                        <button type="button" role="radio" aria-checked={p.cursor === c.id} aria-label={c.label} onClick={() => p.set({ cursor: c.id })}
                          className={cn('ms-plain flex h-16 items-center justify-center rounded-xl border-2 bg-muted/60 transition hover:border-primary hover:bg-primary/10 hover:shadow-md', p.cursor === c.id ? 'border-primary bg-primary/20 ring-4 ring-primary/40' : 'border-gray-300')}>
                          <img src={cursorPreviewUrl(c, accentColour)} alt="" width={40} height={40} draggable={false} />
                        </button>
                      </Fragment>
                    ))}
                  </div>
                </Block>
                <Block title="Click animations" desc="Each picture pointer reacts when you click: the wand throws sparkles, the rabbit smiles, the duck quacks, the lighter makes a flame, the cigarette keeps smoking. Off on touch screens and when animations are off.">
                  <label className="flex w-fit cursor-pointer items-center gap-3 rounded-lg border-2 border-gray-300 bg-muted/40 px-3.5 py-2.5 text-sm font-semibold text-gray-800 hover:border-primary"><input type="checkbox" className="h-5 w-5 shrink-0 cursor-pointer accent-[rgb(var(--fill-primary))]" checked={p.clickFx === 'on'} onChange={(e) => p.set({ clickFx: e.target.checked ? 'on' : 'off' })} /> Animate picture pointers</label>
                </Block>
                <Block title="Pointer size" desc="Ring styles use the full range; picture pointers are limited to 24-64 px by browsers.">
                  <label className="flex items-center gap-4 rounded-xl border-2 border-gray-300 bg-muted/40 px-4 py-3 text-sm font-semibold text-gray-800">Size
                    <input type="range" min={14} max={96} value={p.cursorSize} onChange={(e) => p.set({ cursorSize: +e.target.value })} className="h-3 flex-1 cursor-pointer accent-[rgb(var(--fill-primary))]" aria-label="Pointer size" />
                    <input type="number" min={14} max={96} value={p.cursorSize} onChange={(e) => p.set({ cursorSize: Math.min(96, Math.max(14, +e.target.value || 14)) })} className="num w-20 rounded-lg border-2 border-primary bg-surface px-2 py-1.5 text-end text-base font-bold" aria-label="Pointer size in pixels" />
                  </label>
                </Block>
                <Block title="Pointer effects" desc="Lines, glows, fire, lightning, confetti, hearts and more that follow the mouse and fade out. Off on touch screens and when animations are off.">
                  <div role="radiogroup" aria-label="Pointer effect">
                    <div className="flex flex-wrap gap-2">{TRAILS.map((t) => <Fragment key={t.id}><button type="button" role="radio" aria-checked={p.trail === t.id} onClick={() => p.set({ trail: t.id })} className={pick(p.trail === t.id)}>{t.label}</button></Fragment>)}</div>
                  </div>
                </Block>
              </>)}

              {page === 'general' && (<>
              <Block title="Hub link scene" desc="How the sender, hub and receiver picture on the Dashboard is drawn. Every scene shows the same real status and the same live message rate; only the scenery differs. Without WebGL, or on a weak device, a flat 2D version is used.">
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2" role="radiogroup" aria-label="Hub link look">
                    {VISUALS.map((v) => {
                      const on = p.hubLook === v.id
                      return (
                        <Fragment key={v.id}><button type="button" role="radio" aria-checked={on} onClick={() => p.set({ hubLook: v.id })} onPointerEnter={() => preloadHub(v.id)} onFocus={() => preloadHub(v.id)}
                          className={cn('flex w-full items-center gap-3 rounded-xl border-2 p-3.5 text-start transition-colors', on ? 'border-primary bg-primary/10 ring-4 ring-primary/30' : 'border-gray-300 bg-surface hover:border-primary hover:bg-muted')}>
                          <span aria-hidden className="mt-0.5 h-9 w-9 shrink-0 rounded-lg shadow-inner" style={{ background: `radial-gradient(circle at 30% 30%, #fff8, ${LOOK_DOT[v.id] ?? '#888'} 55%, #0008)` }} />
                          <span className="min-w-0"><span className="flex items-center gap-1.5 text-sm font-bold text-gray-900">{v.label}{v.id === 'systems' && <span className="rounded bg-primary/15 px-1.5 text-[10px] font-semibold text-primary">default</span>}{on && <Check className="h-3.5 w-3.5 text-primary" aria-hidden />}</span>
                          </span>
                        </button></Fragment>
                      )
                    })}
                  </div>
                </Block>

              {(() => {
                const g = gpuInfo(), eff = resolveTier(p.quality)
                const KIND: Record<string, string> = { none: 'no WebGL', software: 'software rendering (no graphics card)', integrated: 'integrated graphics', dedicated: 'dedicated graphics card', unknown: 'graphics hardware not identified' }
                const TIER: Record<string, string> = { flat: '2D picture', low: 'Low 3D', mid: 'Medium 3D', high: 'High 3D' }
                return (
                  <Block title="Graphics quality" desc="The 3D scenes are drawn by the graphics hardware of THIS computer, not by the server. Auto picks the richest scene this computer can run smoothly; a computer without a graphics card gets the flat 2D picture. You can override it.">
                    <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Graphics quality">
                      {QUALITIES.map((q) => (
                        <Fragment key={q.id}><button type="button" role="radio" aria-checked={p.quality === q.id} onClick={() => p.set({ quality: q.id })} className={pick(p.quality === q.id)}>{q.label}</button></Fragment>
                      ))}
                    </div>
                    <div className="mt-3 rounded-xl border border-border bg-muted/40 px-3 py-2 text-xs leading-relaxed text-gray-700">
                      <div><span className="font-semibold">This computer:</span> {KIND[g.kind]}{g.renderer ? ` · ${g.renderer.replace(/^ANGLE \((.*)\)$/, '$1')}` : ''} · {g.cores} CPU threads</div>
                      <div><span className="font-semibold">Using now:</span> {TIER[eff]}{p.quality === 'auto' ? ' (chosen automatically)' : ' (your choice)'}</div>
                    </div>
                  </Block>
                )
              })()}

                <Block title="Visual effects" desc="Aurora background, glow and glass. Choose Flat on an old machine.">
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Visual effects">
                    {fxs.map((m) => <Fragment key={m.id}><button type="button" role="radio" aria-checked={p.fx === m.id} onClick={() => p.set({ fx: m.id })} className={pick(p.fx === m.id)}>{m.label}</button></Fragment>)}
                  </div>
                  <label className="mt-3 flex w-fit cursor-pointer items-center gap-3 rounded-lg border-2 border-gray-300 bg-muted/40 px-3.5 py-2.5 text-sm font-semibold text-gray-800 hover:border-primary"><input type="checkbox" className="h-5 w-5 shrink-0 cursor-pointer accent-[rgb(var(--fill-primary))]" checked={p.ambient === 'on'} onChange={(e) => p.set({ ambient: e.target.checked ? 'on' : 'off' })} /> Living background <span className="font-normal text-gray-600">a slow drift of colour behind every tab</span></label>
                </Block>
                <Block title="Tab switching">
                  {([['tabDelay', 'Main tabs', TAB_DELAY_DEFAULT], ['subTabDelay', 'Sub-tabs', SUBTAB_DELAY_DEFAULT]] as const).map(([key, label, def]) => (
                    <label key={key} className="mb-2 flex items-center gap-4 rounded-xl border-2 border-gray-300 bg-muted/40 px-4 py-3 text-sm font-semibold text-gray-800 last:mb-0">
                      <span className="w-24 shrink-0">{label}</span>
                      <input type="range" min={0} max={1000} step={10} value={p[key]} onChange={(e) => p.set({ [key]: +e.target.value })} className="h-3 flex-1 cursor-pointer accent-[rgb(var(--fill-primary))]" aria-label={`${label}: hover delay`} />
                      <input type="number" min={0} max={DELAY_MAX} step={10} value={p[key]} onChange={(e) => p.set({ [key]: Math.min(DELAY_MAX, Math.max(0, +e.target.value || 0)) })} className="num w-20 rounded-lg border-2 border-primary bg-surface px-2 py-1.5 text-end text-base font-bold" aria-label={`${label}: hover delay in milliseconds`} />
                      <span className="w-6 text-xs text-gray-500">ms</span>
                      {p[key] !== def && <button type="button" onClick={() => p.set({ [key]: def })} className="rounded-md px-2 py-1 text-xs font-semibold text-primary hover:bg-primary/10">Default</button>}
                    </label>
                  ))}
                </Block>
                <Block title="Motion" desc="How much things animate. Off removes every animation, including the 3D hub scene's idle motion.">
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Motion">
                    {motions.map((m) => <Fragment key={m.id}><button type="button" role="radio" aria-checked={p.motion === m.id} onClick={() => p.set({ motion: m.id })} className={pick(p.motion === m.id)}>{m.label}</button></Fragment>)}
                  </div>
                </Block>
                <Block title="Density" desc="Tighter cards and controls, for dense monitoring.">
                  <label className="flex w-fit cursor-pointer items-center gap-3 rounded-lg border-2 border-gray-300 bg-muted/40 px-3.5 py-2.5 text-sm font-semibold text-gray-800 hover:border-primary"><input type="checkbox" className="h-5 w-5 shrink-0 cursor-pointer accent-[rgb(var(--fill-primary))]" checked={theme.compact} onChange={(e) => theme.setCompact(e.target.checked)} /> Compact density</label>
                </Block>
                <Block title="Language" desc="Persian switches the whole app to right-to-left; English restores the original.">
                  <div className="flex flex-wrap gap-2" role="radiogroup" aria-label="Language">
                    {([['en', 'English', 'LTR'], ['fa', 'فارسی', 'RTL']] as const).map(([id, label, dir]) => (
                      <button key={id} type="button" role="radio" aria-checked={lang === id} onClick={() => setLang(id)} data-no-i18n className={cn(pick(lang === id), 'gap-2 px-5 py-2.5 text-sm')}>
                        <span className="font-semibold">{label}</span><span className="text-[10px] opacity-60">{dir}</span>
                      </button>
                    ))}
                  </div>
                </Block>
                <Block title="Quick tour" desc="A short guided tour of the tab you are in. It starts when this panel closes.">
                  <button type="button" onClick={() => { usePersonalize.getState().setPanelOpen(false); window.setTimeout(() => useTourStore.getState().start(), 250) }}
                    className="flex w-fit items-center gap-2 rounded-lg border-2 border-gray-300 bg-muted/40 px-3.5 py-2.5 text-sm font-semibold text-gray-800 hover:border-primary">
                    <Compass className="h-4 w-4" aria-hidden />Start the quick tour
                  </button>
                </Block>
                <Block title="Layout" desc="Drag tabs and dashboard blocks to reorder them (or focus one and press Alt + arrow keys). Click a card title's arrow to fold it.">
                  <div className="flex flex-wrap gap-2">
                    <><button type="button" onClick={() => p.resetLayout()} className="flex items-center gap-1.5 rounded-lg border-2 border-gray-300 px-3.5 py-2 text-sm font-semibold hover:border-primary hover:bg-muted"><RotateCcw className="h-3.5 w-3.5" aria-hidden /> Reset layout</button></>
                    <><button type="button" onClick={() => { p.resetAll(); theme.setSkin(''); theme.setTheme('system') }} className="flex items-center gap-1.5 rounded-lg border-2 border-gray-300 px-3.5 py-2 text-sm font-semibold hover:border-primary hover:bg-muted"><RotateCcw className="h-3.5 w-3.5" aria-hidden /> Reset everything</button></>
                  </div>
                </Block>
              </>)}

            </div>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  )
}
