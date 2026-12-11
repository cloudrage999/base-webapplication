import { createContext, useContext } from 'react'

/** The size (CSS pixels) a chart may use when it is shown full window; null in the normal, small cards. */
export const ChartBoxContext = createContext<{ w: number; h: number } | null>(null)

/** The drawing size of a chart: its own default size normally, the whole available area in full window. The SVG's viewBox is then the real
 *  pixel size, so the chart fills the window in both directions and its text stays crisp and the same size. */
export function useChartBox(w0: number, h0: number): { W: number; H: number; full: boolean } {
  const b = useContext(ChartBoxContext)
  return b && b.w > 200 && b.h > 150 ? { W: Math.round(b.w), H: Math.round(b.h), full: true } : { W: w0, H: h0, full: false }
}
