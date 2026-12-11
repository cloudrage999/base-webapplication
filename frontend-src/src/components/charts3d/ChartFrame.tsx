import { Component, lazy, Suspense, type ReactNode } from 'react'
import { Box, Square } from 'lucide-react'
import { useChartMode } from '@/lib/chartMode'
import { chartInfo } from '@/lib/chartInfo'
import { Hint } from '@/components/ui/hint'

class Boundary extends Component<{ onFail: () => void; children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  componentDidCatch() { this.props.onFail() }
  render() { return this.state.failed ? <p className="p-3 text-xs text-gray-500">3D view unavailable here, showing 2D.</p> : this.props.children }
}

/** The 2D / 3D switch that sits next to a chart. `two` is the existing 2D chart; `three` lazily renders the 3D twin
 *  (three.js is only downloaded the first time someone switches to 3D). */
export function ChartFrame({ id, two, three, label = 'chart', className = '' }: { id: string; two: ReactNode; three: () => ReactNode; label?: string; className?: string }) {
  const [is3d, setMode, blocked] = useChartMode(id)
  return (
    <div className={`min-w-0 ${className}`}>
      <div className="mb-1 flex items-center justify-between gap-2">
      {chartInfo(id) ? <Hint className="[&_svg]:h-4 [&_svg]:w-4">{chartInfo(id)}</Hint> : <span />}
      <div role="group" aria-label={`${label}: 2D or 3D`} className="inline-flex overflow-hidden rounded-lg border border-border bg-surface/90 text-[11px] font-bold shadow-sm">
        <button type="button" aria-pressed={!is3d} onClick={() => setMode('2d')} className={`flex items-center gap-1 px-2 py-1 ${!is3d ? 'bg-fill-primary text-white' : 'text-gray-600 hover:bg-muted'}`}>
          <Square className="h-3 w-3" aria-hidden /> 2D
        </button>
        <button type="button" aria-pressed={is3d} disabled={!!blocked} onClick={() => setMode('3d')} className={`flex items-center gap-1 px-2 py-1 ${is3d ? 'bg-fill-primary text-white' : 'text-gray-600 hover:bg-muted'} disabled:cursor-not-allowed disabled:opacity-40`} title={blocked ?? 'Navigable 3D view: drag to rotate, scroll to zoom'}>
          <Box className="h-3 w-3" aria-hidden /> 3D
        </button>
      </div>
      </div>
      {is3d ? (
        <Boundary onFail={() => setMode('2d')}>
          <Suspense fallback={<div className="grid h-48 place-items-center text-xs text-gray-500">Loading 3D…</div>}>{three()}</Suspense>
        </Boundary>
      ) : two}
    </div>
  )
}

export const TimeSeries3D = lazy(() => import('./TimeSeries3D'))
export const Donut3D = lazy(() => import('./Donut3D'))
export const Depth3D = lazy(() => import('./Depth3D'))
export const Bars3D = lazy(() => import('./Bars3D'))
export const BookSurface3D = lazy(() => import('./BookSurface3D'))
export const PriceRibbon3D = lazy(() => import('./PriceRibbon3D'))
export const Candles3D = lazy(() => import('./Candles3D'))
