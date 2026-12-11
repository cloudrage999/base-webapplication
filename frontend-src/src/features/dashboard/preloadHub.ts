import { usePersonalize } from '@/store/personalize'
import { isArtId } from './HubArt'
import type { VisualId } from '@/lib/hubLooks'
import { tierNow } from '@/lib/useTier'

const loaders = (id: VisualId) => id === 'cosmos' ? () => import('./HubCosmos3D') : id === 'systems' ? () => import('./HubSystems3D') : isArtId(id) ? () => import('./HubWorld3D') : null
const done = new Set<string>()

/** Starts downloading a 3D look while the browser is idle (login page, app start, hovering a choice in Personalise), so it appears at once. */
export function preloadHub(id: VisualId = usePersonalize.getState().hubLook) {
  const load = loaders(id), k = load ? String(load).slice(0, 60) : ''
  if (!load || tierNow() === 'flat') return
  if (done.has(k)) { if (isArtId(id)) void load().then((m) => (m as { prefetchLook?: (w: never) => void }).prefetchLook?.(id as never)); return }
  void import('./HubLinkVisual').catch(() => undefined)
  done.add(k); void load().then((m) => { if (isArtId(id) && 'prefetchLook' in m) (m as { prefetchLook: (w: never) => void }).prefetchLook(id as never) }).catch(() => { done.delete(k) })
}

/** All looks (three chunks; the seven worlds share one). Called when the Personalise dialog opens. */
export function preloadAllHubs() { (['systems', 'cosmos'] as VisualId[]).forEach((i) => preloadHub(i)) }
