import { Color, SRGBColorSpace } from 'three'
import { cssVar } from '@/lib/palette'

/** Any CSS colour the app uses (#hex, "rgb(r g b / a)", "r g b" triples from --st-*) -> a three.js Color. */
export function c3(css: string): Color {
  const t = css.trim()
  const m = t.match(/^(\d+)\s+(\d+)\s+(\d+)$/) ?? t.match(/^rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)/)
  // setRGB(.., SRGBColorSpace): the app's colours are sRGB; a bare `new Color(r, g, b)` would treat them as LINEAR values and the 3D
  // chart came out visibly lighter / washed compared with the 2D one.
  if (m) return new Color().setRGB(+m[1] / 255, +m[2] / 255, +m[3] / 255, SRGBColorSpace)
  return new Color(t)
}
export const themeInk = (dark: boolean) => c3(cssVar('--muted-foreground', dark ? '#94a3b8' : '#475569'))
export const themeGrid = (dark: boolean) => c3(cssVar('--chart-grid', dark ? '#334155' : '#cbd5e1'))
